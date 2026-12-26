"""The HTTP API and the web app (R-32).

A thin front on `plenum.ops`, like the CLI and the MCP server: every route
calls one operation and returns its `to_dict()`. The React app in `ui/`
is built to `plenum/ui_dist/` and served from the same process, so an
operator runs `plenum web` and opens a browser.

Each request opens its own connection, as the MCP server does, so nothing
is shared between requests and a failed request cannot leave a transaction
open. Dry run stays the default for every load and build; the app passes
`commit: true` only when the operator clicks the button that says so.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from importlib import resources
from pathlib import Path
from typing import Any

import psycopg
from fastapi import FastAPI, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from plenum import __version__, ops
from plenum import settings as app_settings
from plenum.agent import (
    Agent,
    AskAgent,
    Conversations,
    agent_config,
    provider_choices,
    recommend_roles,
    test_connection,
)
from plenum.agent import _error_text as agent_error_text
from plenum.db import acting, connect
from plenum.keystore import MasterKeyError
from plenum.mcp_server import LITE_PATH, MCP_PATH
from plenum.mcp_server import http_app as mcp_http_app
from plenum.mcp_server import lite_http_app as mcp_lite_http_app
from plenum.mcp_server import recent_refusals as mcp_refusals
from plenum.ops import activity as activity_ops
from plenum.ops import alerts as alerts_ops
from plenum.ops import ask as ask_ops
from plenum.ops import broker as broker_ops
from plenum.ops import credentials as credential_ops
from plenum.ops import diagnostics as diagnostics_ops
from plenum.ops import haystack as haystack_ops
from plenum.ops import mqtt as mqtt_ops
from plenum.ops import node_sync
from plenum.ops import past as past_ops
from plenum.ops import publish as publish_ops
from plenum.ops import quality as quality_ops
from plenum.ops import quality_auto as quality_auto_ops
from plenum.ops import quality_checks as quality_checks_ops
from plenum.ops import quality_fix as quality_fix_ops
from plenum.ops import quality_rules as quality_rules_ops
from plenum.ops import sampling as sampling_ops
from plenum.ops import stream as stream_ops
from plenum.ops import sync as sync_ops
from plenum.ops import users as user_ops
from plenum.ops.quick import summary as quick_summary
from plenum.uploads import free_target, safe_name, upload_dir

_ANTICIPATED = (OSError, ValueError, RuntimeError, psycopg.Error)


class BrickUpgradeLoadIn(BaseModel):
    sha256: str  # of the release that was checked: what is loaded is what was read


class LoadLocationsIn(BaseModel):
    file: str
    mapping: str | None = None
    source: str = "csv"
    commit: bool = False
    under: str | None = None  # load into this one location (id, external id or name)
    hidden: bool = False  # hide the buildings this load makes
    partial: bool = False  # the file is an addition: nothing it leaves out is flagged


class QuickLoadIn(BaseModel):
    file: str
    under: str | None = None  # the location the file loads into (id, external id or name)
    source: str = "csv"
    scope: str | None = None
    commit: bool = False
    kind: str | None = None  # overrule what Plenum thinks the file is
    answers: dict[str, dict[str, str]] | None = None  # column -> {role, key?}
    hidden: bool = False  # hide the buildings this load makes
    partial: bool = False  # the file is an addition: nothing it leaves out is flagged


class LoadAttributesIn(BaseModel):
    file: str
    mapping: str
    commit: bool = False


class ProposeMappingIn(BaseModel):
    file: str
    scope: str
    source_system: str = "csv"


class ProposeIn(BaseModel):
    scope: str
    kind: str
    subject: dict[str, Any]
    proposed: dict[str, Any]
    evidence: dict[str, Any] | None = None
    confidence: float = 0.75


class DecideIn(BaseModel):
    decision: str
    group_key: str | None = None
    ids: list[int] | None = None
    value: dict[str, Any] | None = None
    scope: str | None = None
    by: str | None = None
    note: str | None = None


class ChatIn(BaseModel):
    conversation_id: str | None = None
    message: str
    allow_commit: bool = False  # the operator's go, for this turn
    files: list[str] | None = None  # host paths of files dropped into the panel
    context: dict[str, Any] | None = (
        None  # what the operator is looking at: page, file, scope, group
    )


class AskIn(BaseModel):
    conversation_id: str | None = None
    message: str


class RecommendIn(BaseModel):
    file: str
    columns: list[dict[str, Any]]


class EditIn(BaseModel):
    """One operator edit. `target` is an id, a source external id or an exact name."""

    action: str  # rename | move | create | remove | restore | link | unlink | hide | show | ...
    target: str | None = None
    name: str | None = None
    parent: str | None = None
    brick_class: str = "rec:Site"
    space_type: str | None = None
    source: str | None = None  # link / unlink
    external_id: str | None = None  # link
    key: str | None = None  # set_attribute / clear_attribute / define_attribute
    value: Any = None  # set_attribute
    unit: str | None = None
    alias: str | None = None  # add_alias / remove_alias
    label: str | None = None  # define_attribute
    datatype: str | None = None
    applies_to: list[str] | None = None
    haystack_tag: str | None = None
    location: str | None = None  # create_equipment: where it is
    connection: str | None = None  # create_equipment / bind_connection
    point: str | None = None  # bind (a learned point id) / unbind (a model point)
    note: str | None = None
    commit: bool = False


class NodeIn(BaseModel):
    code: str
    label: str | None = None
    host: str | None = None


class SyncSourceIn(BaseModel):
    code: str
    label: str | None = None
    commit: bool = False


class SyncSourceSetIn(BaseModel):
    scope: str | None = None
    commit: bool = False


class PastDataIn(BaseModel):
    """Ask a sync source for its past data (ops.past)."""

    site: str | None = None  # a site's name or id; none: every site with points ready
    since: str | None = None  # the first month wanted, 2024-01; none: two years
    again: bool = False
    commit: bool = False


class MqttSourceIn(BaseModel):
    code: str
    host: str
    label: str | None = None
    port: int | None = None
    tls: bool = True
    topics: list[str] | None = None
    layout: str | dict = "lorawan-uplink"  # a preset's name, or a layout's fields
    credential: str | None = None
    ca_file: str | None = None
    client_id: str | None = None
    commit: bool = False


class MqttSourceSetIn(BaseModel):
    label: str | None = None
    host: str | None = None
    port: int | None = None
    tls: bool | None = None
    topics: list[str] | None = None
    layout: str | dict | None = None
    credential: str | None = None
    ca_file: str | None = None
    client_id: str | None = None
    discover: bool | None = None
    enabled: bool | None = None
    commit: bool = False


class HaystackSourceIn(BaseModel):
    code: str
    uri: str
    label: str | None = None
    credential: str | None = None
    sign_in: str = "auto"
    ca_file: str | None = None
    learn_filter: str | None = None
    group_tag: str | None = None
    every_s: int | None = None
    pause_ms: int | None = None
    commit: bool = False


class HaystackSourceSetIn(BaseModel):
    label: str | None = None
    uri: str | None = None
    credential: str | None = None
    sign_in: str | None = None
    ca_file: str | None = None
    learn_filter: str | None = None
    group_tag: str | None = None
    every_s: int | None = None
    pause_ms: int | None = None
    enabled: bool | None = None
    commit: bool = False


class BrokerIn(BaseModel):
    enabled: bool | None = None
    port: int | None = None
    local_port: int | None = None
    cert_file: str | None = None
    key_file: str | None = None
    commit: bool = False


class BrokerLoginIn(BaseModel):
    name: str
    topics: list[str] | None = None
    note: str | None = None
    commit: bool = False


class BrokerLoginSetIn(BaseModel):
    topics: list[str] | None = None
    enabled: bool | None = None
    note: str | None = None
    new_password: bool = False
    remove: bool = False
    commit: bool = False


class BrokerSourceIn(BaseModel):
    code: str
    label: str | None = None
    topics: list[str] | None = None
    layout: str | dict = "json"
    commit: bool = False


class ConnectionIn(BaseModel):
    node: str
    kind: str = "bacnet"
    label: str
    address: str
    device_path: str
    device_instance: int | None = None
    group: str | None = None
    tuning: str | None = None
    vendor: str | None = None
    model: str | None = None


class LoginIn(BaseModel):
    username: str
    password: str


class PasswordIn(BaseModel):
    current_password: str
    new_password: str


class UserIn(BaseModel):
    username: str
    password: str
    role: str = "viewer"
    display_name: str | None = None


class UserPatch(BaseModel):
    role: str | None = None
    disabled: bool | None = None
    display_name: str | None = None
    password: str | None = None  # an admin's reset; the user's sessions end


class EquipmentIn(BaseModel):
    """A new equipment: under another as a part, downstream of one, or top-level."""

    name: str
    brick_class: str = "brick:Equipment"
    part_of: str | None = None
    fed_by: str | None = None
    located_in: str | None = None
    on: list[str] | None = None  # the loops it is on
    # what only a meter measures (an MRI, a transformer): made in Utilities
    metered_only: bool = False
    commit: bool = True


class PointsSuggestIn(BaseModel):
    target: str
    points: list[str]


class PointNameIn(BaseModel):
    point: str  # the learned point's id
    brick_class: str
    qualifier: str | None = None


class PointsBindIn(BaseModel):
    """Learned points onto an equipment or a space, each named for what it is."""

    target: str
    points: list[PointNameIn]
    commit: bool = True


class PointMoveIn(BaseModel):
    moves: list[dict[str, Any]]  # {point, to} or {point, new_part: {name, brick_class}}
    note: str | None = None
    commit: bool = False


class SetpointLinksIn(BaseModel):
    pairs: list[dict[str, str]]  # {setpoint, sensor}
    note: str | None = None
    commit: bool = False


class SetpointUnlinkIn(BaseModel):
    setpoint: str
    commit: bool = False


class SetpointsUnlinkIn(BaseModel):
    setpoints: list[str]
    commit: bool = False


class LeaveIn(BaseModel):
    """Leave points as they are for a check, or ask again (0.45.4)."""

    points: list[str]
    leave: bool = True
    kind: str = "type"
    commit: bool = False


class PointLocationIn(BaseModel):
    located_in: str | None = None  # None clears it
    commit: bool = False


class MeterLinkIn(BaseModel):
    meter: str
    predicate: str  # hasSubMeter | meters
    object: str
    remove: bool = False


class MeterIdentifiersIn(BaseModel):
    """A meter's own numbers; only what is given changes, "" takes one off."""

    meter_id: str | None = None
    account: str | None = None


class HistorianIdIn(BaseModel):
    value: str  # "" takes it off


class MeterVirtualIn(BaseModel):
    virtual: bool


class MeterGenerationIn(BaseModel):
    generation: bool


class PublishIn(BaseModel):
    area: str  # buildings | spatial | mechanical | utilities | wiki
    building: str | None = None
    commit: bool = False  # false: say what would be written


class WikiIn(BaseModel):
    text: str  # Markdown: the whole page; empty takes it down
    note: str | None = None
    commit: bool = True  # false: say what would change


class PublishChangedIn(BaseModel):
    commit: bool = False  # false: name the areas that would be published
    first: bool = False  # also the areas that hold something and were never published


class HistoryLoadIn(BaseModel):
    """A file of past samples for the landing table (ops.history)."""

    file: str  # a path /api/upload returned
    commit: bool = False


class HistoryCopyIn(BaseModel):
    month: str | None = None  # 2025-03; None: every month that is waiting
    again: bool = False
    commit: bool = False


class HistoryStartIn(BaseModel):
    since: dt.datetime | None = None  # None: from its first sample
    commit: bool = False


class StreamIn(BaseModel):
    building: str
    on: bool  # true: Start streaming; false: Stop streaming
    commit: bool = False  # false: say what would be published


class PublishStoreIn(BaseModel):
    host: str
    username: str
    port: int = publish_ops.DEFAULT_PORT
    database: str = publish_ops.DEFAULT_DATABASE
    secure: bool = False
    password: str | None = None  # left out: the one already stored is kept
    sample_days: int | None = None  # how long Postgres keeps a sent sample; left out: unchanged


class EquipmentClassIn(BaseModel):
    label: str
    parent: str


class DiagramPositionsIn(BaseModel):
    """Where the boxes of one picture were put. Empty `positions` clears it."""

    view: str
    positions: dict[str, list[float]] = {}


class VirtualPointIn(BaseModel):
    """A virtual point made (owner, brick_class and formula given) or changed
    (only what is given changes); see ops.virtual."""

    owner: str | None = None
    brick_class: str | None = None
    name: str | None = None
    unit: str | None = None
    formula: str | None = None
    step_s: int | None = None
    missing: str | None = None  # carry | gap: when an input has no reading (0.45.2)
    commit: bool = False


class VirtualTemplateIn(BaseModel):
    """A virtual point template made or changed (only what is given
    changes); see ops.virtual_template."""

    name: str | None = None
    for_class: str | None = None
    brick_class: str | None = None
    point_name: str | None = None
    unit: str | None = None
    formula: str | None = None
    step_s: int | None = None  # 0: each point takes its inputs' longest interval
    missing: str | None = None  # carry | gap (0.45.2)
    commit: bool = False


class VirtualTemplateCheckIn(BaseModel):
    for_class: str
    formula: str
    point_name: str | None = None
    template: str | None = None


class VirtualTemplateApplyIn(BaseModel):
    building: str | None = None
    only: list[str] | None = None
    commit: bool = False


class VirtualTemplateRemoveIn(BaseModel):
    remove_points: bool = False
    commit: bool = False


class VirtualFormulaIn(BaseModel):
    """A formula to check or to draw, saved or not."""

    owner: str
    formula: str
    step_s: int | None = None
    point: str | None = None  # the virtual point itself, when it exists
    missing: str | None = None  # carry | gap; none: the point's own, or its class's
    brick_class: str | None = None  # for a new point: what its class suggests
    start: dt.datetime | None = None
    end: dt.datetime | None = None


class PointHistoryIn(BaseModel):
    """Correct a point's samples already in the store (ops.adjust_history)."""

    since: dt.datetime | None = None  # None: from the first sample
    commit: bool = False


class CommitIn(BaseModel):
    commit: bool = False


class PointAdjustIn(BaseModel):
    """How a point's number is made from what its device sends; only what is
    given changes (ops.adjust)."""

    multiply: float | None = None
    divide: float | None = None
    add: float | None = None
    convert_from: str | None = None  # "" stops converting
    convert_to: str | None = None
    commit: bool = False


class PointsSetIn(BaseModel):
    """The same class, unit or mark for several points (ops.point_list.set_points)."""

    points: list[str]
    brick_class: str | None = None
    unit: str | None = None
    no_unit: bool | None = None  # 0.45.4: True, it rightly has none; False, ask again
    # 0.49.1: a running total or not; "default": its class and source decide
    totalized: bool | str | None = None
    commit: bool = False


class PointIn(BaseModel):
    """What a model point already has; only what is given changes."""

    brick_class: str | None = None
    qualifier: str | None = None  # "" removes it
    unit: str | None = None  # "" gives the unit back to the device
    no_unit: bool | None = None  # 0.45.4: True, it rightly has none; False, ask again
    # 0.49.1: a running total or not; "default": its class and source decide
    totalized: bool | str | None = None
    commit: bool = False


class PointClassIn(BaseModel):
    """A point name Brick lacks, under the Brick class it is a kind of."""

    label: str
    parent: str
    no_unit: bool = False  # 0.45.4: the class has no unit by nature (a count)
    commit: bool = True


class CollectionIn(BaseModel):
    """A new loop or system; `part_of` puts a loop under its system."""

    name: str
    brick_class: str
    part_of: str | None = None
    located_in: str | None = None
    commit: bool = True


class EquipmentPatch(BaseModel):
    brick_class: str | None = None
    located_in: str | None = None
    clear_location: bool = False
    commit: bool = True


class LinkIn(BaseModel):
    """`subject feeds object` or `subject hasPart object`; `remove` takes it away."""

    subject: str
    object: str
    predicate: str = "feeds"
    remove: bool = False
    commit: bool = True
    medium: str | None = None  # on a new feeds link: what flows along it (0.36.0)


class ConnectLoopsIn(BaseModel):
    """Join `loop` to the loop that supplies it, across `via` (0.43.0)."""

    loop: str
    supplied_by: str
    via: list[str]
    direction: str | None = None  # 0.45.0: supplied_by | supplies | both; None: worked out
    commit: bool = True


class ServiceIn(BaseModel):
    """An equipment out of service, or back in (0.45.0), from `date` (today)."""

    target: str
    status: str  # in_service | out_of_service
    date: str | None = None
    note: str | None = None
    include_parts: bool = True
    commit: bool = False


class LoopDirectionIn(BaseModel):
    """Which way the water goes between two joined loops (0.45.0): supplied_by,
    supplies, both, or worked_out (None) to let Plenum work it out."""

    loop: str
    other: str
    direction: str | None = None
    commit: bool = True


class MediumIn(BaseModel):
    """What flows along `subject feeds object`; `medium` None takes it away."""

    subject: str
    object: str
    medium: str | None = None
    commit: bool = True


class S223ClassIn(BaseModel):
    brick_class: str
    s223_class: str | None = None  # None: this class has no 223 class here
    clear: bool = False  # back to what Plenum ships
    note: str | None = None
    commit: bool = True


class S223CheckIn(BaseModel):
    building: str


class ZoneIn(BaseModel):
    """An HVAC zone from a supply box and its exhaust partner. With no
    `rooms`, it takes the rooms the boxes are linked to."""

    name: str | None = None
    supply: list[str] = []
    exhaust: list[str] = []
    rooms: list[str] | None = None
    on: str | None = None


# --- who may call what ----------------------------------------------------------

SESSION_COOKIE = "plenum_session"
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
# Admin: setting up — users, nodes and their tokens, the model connection.
# Credentials are a data source's (0.6.2): an operator building out a source
# adds its logins; their activity is an operator's to read, not a viewer's.
# Diagnostics names hosts, versions and disks: an admin's to read (0.24.0).
ADMIN_ANY = ("/api/users", "/api/auth/events", "/api/diagnostics")
ADMIN_WRITE = (
    "/api/settings",
    "/api/nodes",
    "/api/brick/upgrade",
    "/api/s223/release",
    "/api/sync-sources",
    "/api/mqtt-sources",
    "/api/mqtt-broker",
    "/api/haystack-sources",
)
OPERATOR_ANY = ("/api/credentials/events",)
# Sent with POST and still a reader's: Ask only reads the store (0.46.0).
VIEWER_WRITES = ("/api/ask/chat",)
# Routes whose work is an agent's, kept in Activity as made through it.
AGENT_ROUTES = ("/api/agent/", "/api/ask/")


# Where Caddy keeps the authority behind `tls internal` (runbook, section 5).
CADDY_LOCAL_CA = Path("/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt")


def _ca_file() -> Path | None:
    """The certificate authority file to hand to client machines, or None:
    PLENUM_CA_FILE, else Caddy's local authority where this user can read
    it. Only a file that is certificates and nothing else: a key, or a file
    with a key beside the certificate, is refused."""
    named = os.environ.get("PLENUM_CA_FILE", "").strip()
    for path in ([Path(named)] if named else []) + [CADDY_LOCAL_CA]:
        try:
            text = path.read_text()
        except (OSError, UnicodeDecodeError):
            continue
        if len(text) > 100_000 or "PRIVATE KEY" in text:
            continue
        blocks = re.findall(r"-----BEGIN ([A-Z ]+)-----", text)
        if blocks and all(b == "CERTIFICATE" for b in blocks):
            return path
    return None


def _me(who) -> dict:
    """Who is signed in, and how long the session lasts without activity:
    the app says so when it finds the session has ended."""
    return {
        "username": who.username,
        "role": who.role,
        "idle_hours": int(user_ops.IDLE.total_seconds() // 3600),
    }


# What a sync source's sender calls, with its own token (0.30.0, ops/sync.py).
SYNC_ROUTES = ("/api/sync/wanted", "/api/sync/points", "/api/sync/samples", "/api/sync/past")
SYNC_SCOPE_HEADER = "X-Plenum-Sync-Scope"
SYNC_BODY_MAX = 8 * 1024 * 1024  # one call of points or samples
PAST_EVERY_S = 20  # how often the web app looks for a month of past data to copy


def required_role(method: str, path: str) -> str | None:
    """None: no session needed. Otherwise the least role that may call it:
    reading is for every signed-in user, changing the model and data sources
    is an operator's, setting up is an admin's."""
    if not path.startswith("/api/"):
        return None  # the app's files; they hold no data
    if (
        path == "/api/auth/login"
        or path.startswith("/api/node/credentials/")
        or path in ("/api/node/config", "/api/node/status")
        or path in SYNC_ROUTES
    ):
        return None  # sign-in itself; the node and sync routes check their own token
    if path == "/api/ping":
        return None  # "is Plenum reachable?": says nothing, touches no session
    if path.startswith("/api/auth/") and path != "/api/auth/events":
        return "viewer"  # me, logout, my own password
    if path.startswith(ADMIN_ANY):
        return "admin"
    if path in VIEWER_WRITES:
        return "viewer"
    if path.startswith(OPERATOR_ANY):
        return "operator"
    if method in SAFE_METHODS:
        return "viewer"
    if path.startswith(ADMIN_WRITE):
        return "admin"
    return "operator"


def _https(request: Request) -> bool:
    return (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
        or os.environ.get("PLENUM_COOKIE_SECURE") == "1"
    )


def _same_origin(request: Request) -> bool:
    """A browser sends Origin on every cross-site write; refuse one that is
    not this host (defence in depth beside the SameSite=Strict cookie).
    No Origin (curl, a script on the host) is allowed: it still needs the
    session cookie."""
    origin = request.headers.get("origin")
    if not origin or origin == "null":
        return origin is None
    from urllib.parse import urlsplit

    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or ""
    return urlsplit(origin).netloc.lower() == host.split(",")[0].strip().lower()


def _who(request: Request) -> str:
    who = getattr(request.state, "user", None)
    return who.username if who else "screen"


class QualityDecideIn(BaseModel):
    ids: list[str]
    outcome: str | None = None  # source | exclude | dismiss; open or null: take it back
    note: str | None = None
    again: bool = False
    commit: bool = False


class QualityFillIn(BaseModel):
    finding: str
    method: str  # manual | hold | line | spread | typical | similar | file
    value: float | None = None  # manual's
    other: str | None = None  # similar's: the other point's id
    series: list[tuple[str, float]] | None = None  # file's: [time, value] each
    source: str | None = None  # file's: its name
    time_zone: str | None = None  # for a file's times that have no zone
    note: str | None = None
    commit: bool = False


class QualityPreviewIn(BaseModel):
    """What each way to fill would put in a finding's range (0.35.0: the
    ways that need more than a value are asked for by POST)."""

    finding: str
    value: float | None = None
    other: str | None = None
    similar: bool = False  # look at the other points of the same equipment
    series: list[tuple[str, float]] | None = None
    time_zone: str | None = None


class QualityFillManyIn(BaseModel):
    """Many findings, each filled by Plenum's suggestion (0.34.1): an
    outage's or a line's `ids`, or a building and a stretch of time."""

    ids: list[str] | None = None
    building: str | None = None
    since: str | None = None
    until: str | None = None
    kind: str | None = None
    note: str | None = None
    include_critical: bool = False  # the person said to fill critical points too
    commit: bool = False


class QualityUndoIn(BaseModel):
    correction: str | None = None
    finding: str | None = None
    batch: str | None = None  # everything filled together
    commit: bool = False


class QualityRuleIn(BaseModel):
    check: str  # missing | flatline | range | spike | counter
    group: str  # kind:number | a Brick class | point:<id>
    unit: str | None = None
    remove: bool = False  # take the group's rule for this check away
    off: bool = False
    low: float | None = None
    high: float | None = None
    size: float | None = None
    hours: float | None = None
    zero_ok: bool | None = None
    intervals: int | None = None
    commit: bool = False


class QualityCriticalIn(BaseModel):
    group: str | None = None  # a Brick point class
    on: str | None = None  # the class of what the point is on
    point: str | None = None  # or one point, by its id
    critical: bool = True  # false: this one point is not critical
    remove: bool = False
    commit: bool = False


class QualityAutoIn(BaseModel):
    on: bool | None = None  # the master switch
    missing: bool | None = None
    spike: bool | None = None
    range: bool | None = None
    counter: bool | None = None
    established_days: int | None = None
    long_days: int | None = None
    short_minutes: int | None = None
    long_minutes: int | None = None
    per_day: int | None = None
    commit: bool = False


class QualityCheckRemoveIn(BaseModel):
    name: str
    commit: bool = False


class QualityCheckSetIn(BaseModel):
    """A custom check written on the page (0.35.0): a name, a group of
    points and a condition in the formula language."""

    name: str
    group: str
    condition: str = ""
    minutes: float | None = None
    unit: str | None = None
    time_zone: str | None = None  # where hour and weekday are read
    method: str | None = None  # 0.37.0: a check that learns, in place of a condition
    level: str | None = None
    least: float | None = None  # 0.38.0: less than this outside the usual range is nothing
    off: bool = False
    commit: bool = False


class QualityLookIn(BaseModel):
    """Try a condition over a building's last days; nothing is saved."""

    building: str
    group: str
    condition: str = ""
    days: int = 31
    minutes: float | None = None
    unit: str | None = None
    time_zone: str | None = None
    method: str | None = None
    level: str | None = None
    least: float | None = None


class QualityCheckIn(BaseModel):
    building: str
    start: str
    end: str
    point: str | None = None
    commit: bool = False


class CredentialIn(BaseModel):
    name: str
    secret: str
    kind: str = "login"
    username: str | None = None
    description: str | None = None
    source_kind: str = "distech-rest"  # the kind of data source it logs in to


class CredentialPatch(BaseModel):
    secret: str | None = None  # present: replace the secret; absent: leave it
    username: str | None = None
    description: str | None = None


class ConnectionPatch(BaseModel):
    credential: str | None = None  # a credential name; "" detaches
    tuning: str | None = None
    enabled: bool | None = None
    group: str | None = None
    label: str | None = None
    address: str | None = None
    device_instance: int | None = None
    vendor: str | None = None
    model: str | None = None
    notes: str | None = None


class TuningIn(BaseModel):
    kind: str
    name: str
    interval_s: int
    use_cov: bool = False
    config: dict[str, Any] | None = None


class TuningPatch(BaseModel):
    name: str | None = None
    interval_s: int | None = None
    use_cov: bool | None = None
    config: dict[str, Any] | None = None


class AssignTuningIn(BaseModel):
    connections: list[str]
    profile: str


class ImportConnectionsIn(BaseModel):
    node: str
    file: str
    prefix: str
    tuning: str | None = None
    routers: dict[int, str] | None = None  # network number -> router IP
    columns: dict[str, str] | None = None  # our field -> their column, for other layouts
    commit: bool = False
    kind: str = "bacnet"
    credentials: dict[str, str] | None = None  # distech-rest: group -> credential name


class LearnIn(BaseModel):
    local_address: str | None = None  # default: the node's host
    timeout_s: float = 5.0


class ModbusPointIn(BaseModel):
    name: str
    table: str
    address: int
    data_type: str
    byte_order: str = "big"
    word_swap: bool = False
    scale: float = 1.0
    unit: str | None = None
    writable: bool = False
    description: str | None = None
    point: str | None = None  # an existing point's id: change it


class ModbusReadIn(BaseModel):
    table: str
    address: int
    data_type: str
    byte_order: str = "big"
    word_swap: bool = False
    scale: float = 1.0
    timeout_s: float = 3.0


class SaveTemplateIn(BaseModel):
    connection: str  # the Modbus device whose points become the template
    name: str
    description: str | None = None
    replace: bool = False


class ApplyTemplateIn(BaseModel):
    connections: list[str]


class MapUnitIn(BaseModel):
    raw: str  # what a source calls it
    unit: str  # the unit it means, from the list


class TokenIn(BaseModel):
    name: str
    days: int = user_ops.TOKEN_DAYS_DEFAULT


class DeviationFinding(BaseModel):
    subject: str
    path: str = ""
    object: str | None = None
    component: str | None = None


class DeviationsIn(BaseModel):
    """Findings of the Brick check to approve as deviations, with one reason."""

    findings: list[DeviationFinding]
    reason: str
    commit: bool = False


class DeviationRevokeIn(BaseModel):
    commit: bool = False


class PingIn(BaseModel):
    connections: list[str]
    timeout_s: float = 3.0


class ExportConfigIn(BaseModel):
    timezone: str | None = None


class DiagnosticsLineIn(BaseModel):
    value: float | None = None  # None: back to Plenum's own


class BuildMappingIn(BaseModel):
    scope: str
    name: str | None = None
    source_system: str = "csv"
    file: str | None = None
    commit: bool = False


MAX_UPLOAD = 200 * 1024 * 1024
NODE_REPORT_MAX = 2 * 1024 * 1024  # a node's report: device paths and one error line


def build_app(
    database_url: str | None = None,
    agent: Agent | None = None,
    ask_agent: AskAgent | None = None,
) -> FastAPI:
    """`agent` and `ask_agent` let a test inject one with a fake model
    client; otherwise each is built from the environment on first use."""
    # Diagnostics (0.24.0): this process takes the install's figures once a
    # minute, on a thread of its own, and adds up how long its routes take.
    # No other service does it, so there is nothing more to install.
    page_times = diagnostics_ops.PageTimes()
    # The MCP server over HTTP, at /mcp, behind an access token (0.13.0). Each
    # tool call is timed with the routes, as "MCP <tool>" (0.48.0).
    mcp_app, mcp_server = mcp_http_app(
        database_url,
        file_root=upload_dir(),
        on_call=lambda tool, ms: page_times.add(f"MCP {tool}", ms),
    )
    # The light way in, at /mcp/lite: three tools that reach the same ones (0.48.0).
    lite_app, lite_server = mcp_lite_http_app(mcp_server, database_url, file_root=upload_dir())
    stop_collecting = threading.Event()

    def collect_forever() -> None:
        while not stop_collecting.wait(diagnostics_ops.COLLECT_EVERY_S):
            try:
                conn = connect(database_url)
                try:
                    diagnostics_ops.collect(conn)
                    page_times.flush(conn)
                    alerts_ops.check(conn)  # 0.25.0: tell what has stood (docs/alerts.md)
                    if dt.datetime.now(dt.UTC).minute == 13:  # once an hour
                        activity_ops.prune(conn)
                finally:
                    conn.close()
            except Exception:  # noqa: BLE001, S110 - a missed minute is a gap on a chart
                pass

    # Past data (0.41.0): a month a sender has sent is copied to the points
    # here, a little after it says so. One worker copies (past._LOCK), so a
    # second web worker finds nothing to do.
    def copy_past_forever() -> None:
        while not stop_collecting.wait(PAST_EVERY_S):
            try:
                conn = connect(database_url)
                try:
                    past_ops.work(conn)
                finally:
                    conn.close()
            except Exception:  # noqa: BLE001, S110 - the month stays sent and is tried again
                pass

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        if os.environ.get("PLENUM_PAST_DATA", "on").strip().lower() != "off":
            threading.Thread(target=copy_past_forever, name="plenum-past", daemon=True).start()
        collector = None
        if os.environ.get("PLENUM_DIAGNOSTICS", "on").strip().lower() != "off":
            collector = threading.Thread(
                target=collect_forever, name="plenum-diagnostics", daemon=True
            )
            collector.start()
        # The MQTT listener (0.31.1): Plenum listens to its MQTT sources by
        # itself, with nothing to install or start. Where `plenum mqtt run` is
        # also running, or the web app has several workers, one of them
        # listens (mqtt_listener.LOCK). PLENUM_MQTT=off leaves it to the service.
        stop_listening = None
        if os.environ.get("PLENUM_MQTT", "on").strip().lower() != "off":
            from plenum import mqtt_listener

            stop_listening = mqtt_listener.start_in_background(database_url)
        # Plenum's own broker (0.32.0): the same switch. It idles until a person
        # switches the broker on, and one part of Plenum runs it (mqtt_broker.LOCK).
        stop_broker = None
        if os.environ.get("PLENUM_MQTT", "on").strip().lower() != "off":
            from plenum import mqtt_broker

            stop_broker = mqtt_broker.start_in_background(database_url)
        # The Haystack reader (0.34.0): Plenum reads its Haystack sources by
        # itself. One reader reads for a database (haystack_reader.LOCK), so
        # `plenum haystack run` or a second worker waits. PLENUM_HAYSTACK=off
        # leaves it to the service.
        stop_reading = None
        if os.environ.get("PLENUM_HAYSTACK", "on").strip().lower() != "off":
            from plenum import haystack_reader

            stop_reading = haystack_reader.start_in_background(database_url)
        try:
            async with mcp_server.session_manager.run(), lite_server.session_manager.run():
                yield
        finally:
            stop_collecting.set()
            if stop_reading is not None:
                stop_reading.set()
            if stop_listening is not None:
                stop_listening.set()
            if stop_broker is not None:
                await run_in_threadpool(stop_broker)  # waits until the broker has ended

    app = FastAPI(
        title="Plenum GDF",
        version=__version__,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        lifespan=lifespan,
    )
    # in memory only, each tied to the person who started it (0.46.0)
    conversations = Conversations()
    asked = Conversations()
    state: dict[str, Agent | None] = {"agent": agent, "ask": ask_agent}

    @contextmanager
    def db():
        conn = connect(database_url)
        try:
            yield conn
        finally:
            conn.close()

    # --- sign-in (decisions 2026-11-09) ----------------------------------------
    #
    # Every /api route needs a session except signing in and the node route
    # (which checks its own token). The role a route needs comes from
    # `required_role`; the server enforces it, the screens only hide what a
    # role cannot use.

    @app.middleware("http")
    async def time_route(request: Request, call_next):
        """How long each /api route takes, by the route and not the address
        asked for, so a building's id is never kept (Diagnostics, Pages)."""
        if not request.url.path.startswith("/api/") or request.url.path == "/api/ping":
            return await call_next(request)
        began = time.monotonic()
        response = await call_next(request)
        route = request.scope.get("route")
        template = getattr(route, "path", None)
        if template:
            page_times.add(f"{request.method} {template}", (time.monotonic() - began) * 1000)
        return response

    @app.middleware("http")
    async def require_session(request: Request, call_next):
        need = required_role(request.method, request.url.path)
        if need is None:
            return await call_next(request)
        if request.method not in SAFE_METHODS and not _same_origin(request):
            return JSONResponse({"detail": "cross-origin request refused"}, status_code=403)
        token = request.cookies.get(SESSION_COOKIE)

        def lookup():
            with db() as conn:
                return user_ops.session_user(conn, token)

        who = await run_in_threadpool(lookup)
        if who is None:
            return JSONResponse({"detail": "sign in"}, status_code=401)
        if not who.can(need):
            return JSONResponse(
                {"detail": f"your role ({who.role}) cannot do this; it needs {need}"},
                status_code=403,
            )
        request.state.user = who
        # what this request changes is kept under this person's name (0.26.0,
        # docs/activity.md); the agent's builds are theirs too, made another way
        via = "agent" if request.url.path.startswith(AGENT_ROUTES) else "web"
        with acting(who.username, via):
            return await call_next(request)

    def _ip(request: Request) -> str | None:
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        return fwd or (request.client.host if request.client else None)

    @app.post("/api/auth/login")
    def auth_login(body: LoginIn, request: Request):
        try:
            with db() as conn:
                token, who = user_ops.sign_in(
                    conn,
                    body.username,
                    body.password,
                    _ip(request),
                    request.headers.get("user-agent"),
                )
        except user_ops.Throttled as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except user_ops.SignInRefused as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        resp = JSONResponse(_me(who))
        resp.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=int(user_ops.ABSOLUTE.total_seconds()),
            httponly=True,
            secure=_https(request),
            samesite="strict",
            path="/",
        )
        return resp

    @app.post("/api/auth/logout")
    def auth_logout(request: Request):
        with db() as conn:
            user_ops.sign_out(conn, request.cookies.get(SESSION_COOKIE), _ip(request))
        resp = JSONResponse({"ok": True})
        resp.delete_cookie(SESSION_COOKIE, path="/")
        return resp

    @app.get("/api/auth/me")
    def auth_me(request: Request):
        return _me(request.state.user)

    @app.get("/api/auth/connect")
    def auth_connect(request: Request):
        """What the Access tokens card shows someone connecting a client:
        whether the host's certificate authority can be downloaded, and why
        recent connections to /mcp were refused. A person sees the refusals
        from their own address (the machine they are setting up); an admin
        sees all of them."""
        who = request.state.user
        ip = None if who.can("admin") else _ip(request)
        return {"ca": _ca_file() is not None, "refused": mcp_refusals(ip)}

    @app.get("/api/auth/ca.crt")
    def auth_ca():
        """The certificate authority that signs this host's certificate, for
        a client machine to trust. A certificate is public; a file that holds
        anything else is never served."""
        path = _ca_file()
        if path is None:
            raise HTTPException(status_code=404, detail="no certificate authority file is set")
        return FileResponse(
            path,
            media_type="application/x-pem-file",
            filename="plenum-ca.crt",
            headers={"cache-control": "no-store"},
        )

    @app.get("/api/ping")
    def ping():
        """Whether the app can reach Plenum at all. No session is needed and
        none is touched: an open tab may ask this as often as it likes
        without keeping anyone signed in. It reads nothing and says nothing."""
        return {"ok": True}

    @app.post("/api/auth/password")
    def auth_password(body: PasswordIn, request: Request):
        who = request.state.user
        return run(
            lambda c: user_ops.set_password(
                c,
                who.username,
                body.new_password,
                current_password=body.current_password,
                actor=who.username,
                keep_session=who.session_id,
            ).to_dict()
        )

    # Access tokens (0.13.0): the sign-in for /mcp. Every signed-in user makes
    # and revokes their own; an admin sees and revokes anyone's. The token
    # itself is in the answer that made it and nowhere after.

    @app.get("/api/auth/tokens")
    def tokens_get(request: Request, everyone: bool = False):
        who = request.state.user
        if everyone and not who.can("admin"):
            raise HTTPException(403, "only an admin sees everyone's tokens")
        return run(lambda c: user_ops.tokens(c, None if everyone else who.username).to_dict())

    @app.post("/api/auth/tokens")
    def tokens_post(body: TokenIn, request: Request):
        who = request.state.user
        return run(
            lambda c: user_ops.create_token(
                c, who.username, body.name, body.days, actor=who.username, ip=_ip(request)
            ).to_dict()
        )

    @app.post("/api/auth/tokens/{token_id}/revoke")
    def tokens_revoke(token_id: str, request: Request):
        who = request.state.user
        owner = None if who.can("admin") else who.username
        return run(
            lambda c: user_ops.revoke_token(
                c, token_id, actor=who.username, owner=owner, ip=_ip(request)
            ).to_dict()
        )

    @app.get("/api/users")
    def users_get():
        return run(lambda c: user_ops.users(c).to_dict())

    @app.post("/api/users")
    def users_post(body: UserIn, request: Request):
        return run(
            lambda c: user_ops.add_user(
                c, body.username, body.password, body.role, body.display_name, _who(request)
            ).to_dict()
        )

    @app.put("/api/users/{username}")
    def users_put(username: str, body: UserPatch, request: Request):
        def go(c):
            if body.password:
                r = user_ops.set_password(c, username, body.password, actor=_who(request))
                if not r.ok or (body.role is None and body.disabled is None):
                    return r.to_dict()
            return user_ops.set_user(
                c, username, body.role, body.disabled, body.display_name, _who(request)
            ).to_dict()

        return run(go)

    @app.delete("/api/users/{username}/sessions")
    def users_sessions_delete(username: str, request: Request):
        return run(lambda c: user_ops.revoke_sessions(c, username, _who(request)).to_dict())

    @app.get("/api/auth/events")
    def auth_events(username: str | None = None, limit: int = 100):
        return run(lambda c: user_ops.auth_events(c, username, limit).to_dict())

    def run(fn):
        try:
            with db() as conn:
                return fn(conn)
        except _ANTICIPATED as exc:
            raise HTTPException(status_code=400, detail=f"{type(exc).__name__}: {exc}") from exc

    # --- read ---------------------------------------------------------------

    @app.get("/api/status")
    def status():
        return run(lambda c: ops.status(c).to_dict())

    # The home page (0.17.5): every building, how far its model and its point
    # data are along, and what wants a person. Any signed-in user reads it.
    @app.get("/api/home")
    def home():
        return run(lambda c: ops.home(c).to_dict())

    @app.get("/api/tree")
    def tree(
        root: str | None = None,
        depth: int = 2,
        attributes: bool = True,
        equipment: bool = True,
        hidden: bool = False,
    ):
        def go(c):
            r = ops.tree(
                c,
                root=root,
                depth=depth,
                attributes=attributes,
                equipment=equipment,
                hidden=hidden,
            )
            if root is not None and not r.roots:
                raise ValueError(r.refusal(root))
            return r.to_dict()

        return run(go)

    @app.get("/api/completeness")
    def completeness(site: str | None = None, stage: str | None = None, blocking: bool = False):
        def go(c):
            r = ops.completeness(c, site=site, stage=stage, blocking_only=blocking)
            if site is not None and not r.site_ids:
                raise ValueError(f"no site named {site!r}")
            d = r.to_dict()
            d["passes"] = r.passes
            d["blocking_gaps"] = [x.code for x in r.blocking]
            return d

        return run(go)

    @app.get("/api/checks")
    def checks():
        return [
            {
                "code": c.code,
                "stage": c.stage,
                "severity": c.severity,
                "description": c.description,
                "closes_by": c.closes_by,
            }
            for c in ops.CHECKS
        ]

    @app.get("/api/load-runs")
    def load_runs(limit: int = 20):
        return run(lambda c: ops.load_runs(c, limit=limit).to_dict())

    @app.get("/api/vocabulary")
    def vocabulary():
        return run(lambda c: ops.vocabulary(c).to_dict())

    @app.get("/api/mappings")
    def mappings():
        return run(lambda c: ops.mappings(c).to_dict())

    @app.get("/api/proposals/{scope}")
    def proposals(scope: str, status: str = "pending", kind: str | None = None):
        return run(lambda c: ops.proposals(c, scope, status, kind).to_dict())

    @app.get("/api/scopes")
    def scopes():
        def go(c):
            with c.cursor() as cur:
                cur.execute(
                    """
                    select scope, count(*) filter (where status = 'pending'), count(*),
                           max(created_at)
                    from proposal group by scope order by max(created_at) desc
                    """
                )
                rows = [
                    {"scope": s, "pending": p, "total": t, "last": str(ts)}
                    for s, p, t, ts in cur.fetchall()
                ]
            c.rollback()
            return {"scopes": rows}

        return run(go)

    @app.get("/api/inspect")
    def inspect(file: str):
        return run(lambda c: ops.inspect_source(file, c).to_dict())

    # --- uploads: a file from the browser becomes a path on the host ---------

    @app.post("/api/upload")
    async def upload(file: UploadFile):
        """Save an export the operator dragged in; returns the host path every
        other operation takes. Names are sanitized; a repeat upload of the
        same name gets a numbered suffix so nothing is overwritten."""
        folder = upload_dir()
        folder.mkdir(parents=True, exist_ok=True)
        target = free_target(folder, safe_name(file.filename))
        size = 0
        with target.open("wb") as out:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    out.close()
                    target.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail="file larger than 200 MB")
                out.write(chunk)
        return {"path": str(target), "name": target.name, "bytes": size}

    @app.get("/api/uploads")
    def uploads():
        folder = upload_dir()
        if not folder.is_dir():
            return {"dir": str(folder), "files": []}
        files = sorted(folder.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True)
        return {
            "dir": str(folder),
            "files": [
                {"path": str(p), "name": p.name, "bytes": p.stat().st_size}
                for p in files
                if p.is_file()
            ][:50],
        }

    # --- write (dry run unless commit) ----------------------------------------

    @app.post("/api/load-locations")
    def load_locations(body: LoadLocationsIn):
        return run(
            lambda c: ops.load_locations(
                c,
                body.file,
                mapping=body.mapping,
                source=body.source,
                commit=body.commit,
                under=body.under,
                hidden=body.hidden,
                partial=body.partial,
            ).to_dict()
        )

    @app.post("/api/quick-load")
    def quick_load(body: QuickLoadIn, request: Request):
        """A file into one location in one step: propose, accept what Plenum is
        sure of, build the mapping, dry-run the load (commit to write)."""

        def go(c):
            r = ops.quick_load(
                c,
                body.file,
                under=body.under,
                source_system=body.source,
                scope=body.scope,
                commit=body.commit,
                by=_who(request),
                kind=body.kind,
                answers=body.answers,
                hidden=body.hidden,
                partial=body.partial,
            )
            d = r.to_dict()
            d["summary"] = quick_summary(r)
            return d

        return run(go)

    @app.post("/api/load-attributes")
    def load_attributes(body: LoadAttributesIn):
        return run(
            lambda c: ops.load_attributes(c, body.file, body.mapping, commit=body.commit).to_dict()
        )

    @app.post("/api/propose-mapping")
    def propose_mapping(body: ProposeMappingIn):
        return run(
            lambda c: ops.propose_mapping(c, body.file, body.scope, body.source_system).to_dict()
        )

    @app.post("/api/propose")
    def propose(body: ProposeIn):
        return run(
            lambda c: ops.propose(
                c,
                body.scope,
                body.kind,
                body.subject,
                body.proposed,
                "operator",
                body.evidence,
                body.confidence,
            )
        )

    @app.post("/api/edit")
    def edit(body: EditIn, request: Request):
        def go(c):
            by = _who(request)
            kw = {"by": by, "note": body.note, "commit": body.commit}
            if body.action == "rename":
                return ops.rename(c, body.target or "", body.name or "", **kw).to_dict()
            if body.action == "move":
                return ops.move(c, body.target or "", body.parent, **kw).to_dict()
            if body.action == "create":
                return ops.create(
                    c, body.name or "", body.brick_class, body.parent, body.space_type, **kw
                ).to_dict()
            if body.action == "remove":
                return ops.remove(c, body.target or "", **kw).to_dict()
            if body.action == "restore":
                return ops.restore(c, body.target or "", **kw).to_dict()
            if body.action in ("hide", "show"):
                return ops.set_hidden(c, body.target or "", body.action == "hide", **kw).to_dict()
            if body.action == "add_alias":
                return ops.add_alias(c, body.target or "", body.alias or "", **kw).to_dict()
            if body.action == "remove_alias":
                return ops.remove_alias(c, body.target or "", body.alias or "", **kw).to_dict()
            if body.action == "link":
                return ops.link(
                    c, body.target or "", body.source or "", body.external_id or "", **kw
                ).to_dict()
            if body.action == "unlink":
                return ops.unlink(c, body.target or "", body.source or "", **kw).to_dict()
            if body.action == "set_attribute":
                return ops.set_attribute(
                    c, body.target or "", body.key or "", body.value, body.unit, **kw
                ).to_dict()
            if body.action == "clear_attribute":
                return ops.clear_attribute(c, body.target or "", body.key or "", **kw).to_dict()
            if body.action == "define_attribute":
                return ops.define_attribute(
                    c,
                    body.key or "",
                    body.label or "",
                    body.applies_to or [],
                    body.datatype or "text",
                    body.unit,
                    body.haystack_tag,
                    **kw,
                ).to_dict()
            if body.action == "remove_attribute_def":
                return ops.remove_attribute_def(c, body.key or "", **kw).to_dict()
            if body.action == "create_equipment":
                return ops.create_equipment(
                    c,
                    body.name or "",
                    body.brick_class if body.brick_class != "rec:Site" else "brick:Equipment",
                    body.location or body.parent,
                    body.connection,
                    **kw,
                ).to_dict()
            if body.action == "bind":
                cls = body.brick_class if body.brick_class != "rec:Site" else "brick:Point"
                return ops.bind(
                    c, body.point or "", body.target or "", body.name, cls, **kw
                ).to_dict()
            if body.action == "bind_connection":
                cls = body.brick_class if body.brick_class != "rec:Site" else "brick:Point"
                return ops.bind_connection(
                    c, body.connection or "", body.target or "", cls, **kw
                ).to_dict()
            if body.action == "unbind":
                return ops.unbind(c, body.point or body.target or "", **kw).to_dict()
            raise ValueError(f"unknown edit action {body.action!r}")

        return run(go)

    # --- help: the same text the agent answers from -----------------------------

    @app.get("/api/help")
    def help_topics():
        return ops.help().to_dict()

    @app.get("/api/help/{topic}")
    def help_topic(topic: str):
        try:
            return ops.help(topic).to_dict()
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # --- Mechanical ----------------------------------------------------

    @app.get("/api/mechanical")
    def mechanical(under: str | None = None, points: bool = False):
        return run(lambda c: ops.mechanical(c, under=under, points=points).to_dict())

    # --- Utilities: meters --------------------------------------------

    @app.get("/api/utilities")
    def utilities(under: str | None = None):
        return run(lambda c: ops.utilities(c, under=under).to_dict())

    @app.post("/api/utilities/meters/{meter_id}/duplicate")
    def utilities_duplicate(meter_id: str, request: Request):
        return run(
            lambda c: ops.duplicate_meter(c, meter_id, by=_who(request), commit=True).to_dict()
        )

    @app.post("/api/utilities/links")
    def utilities_link(body: MeterLinkIn, request: Request):
        return run(
            lambda c: ops.meter_link(
                c,
                body.meter,
                body.predicate,
                body.object,
                remove=body.remove,
                by=_who(request),
                commit=True,
            ).to_dict()
        )

    @app.put("/api/utilities/meters/{meter}/identifiers")
    def utilities_identifiers(meter: str, body: MeterIdentifiersIn, request: Request):
        def go(c):
            last = None
            for system, value in (("meter-id", body.meter_id), ("utility-account", body.account)):
                if value is None:
                    continue
                last = ops.set_meter_identifier(
                    c, meter, system, value, by=_who(request), commit=True
                )
                if not last.ok:
                    break
            if last is None:
                raise HTTPException(status_code=400, detail="nothing given to change")
            return last.to_dict()

        return run(go)

    @app.put("/api/utilities/meters/{meter}/virtual")
    def utilities_virtual(meter: str, body: MeterVirtualIn, request: Request):
        return run(
            lambda c: ops.set_meter_virtual(
                c, meter, body.virtual, by=_who(request), commit=True
            ).to_dict()
        )

    @app.put("/api/utilities/meters/{meter}/generation")
    def utilities_generation(meter: str, body: MeterGenerationIn, request: Request):
        return run(
            lambda c: ops.set_meter_generation(
                c, meter, body.generation, by=_who(request), commit=True
            ).to_dict()
        )

    @app.put("/api/equipment/{equipment}/historian-id")
    def equipment_historian_id(equipment: str, body: HistorianIdIn, request: Request):
        return run(
            lambda c: ops.set_historian_id(
                c, equipment, body.value, by=_who(request), commit=True
            ).to_dict()
        )

    @app.post("/api/equipment-classes")
    def equipment_class_add(body: EquipmentClassIn, request: Request):
        return run(
            lambda c: ops.add_equipment_class(
                c, body.label, body.parent, by=_who(request), commit=True
            ).to_dict()
        )

    @app.get("/api/diagram/positions")
    def diagram_positions(view: str):
        return run(lambda c: ops.diagram_positions(c, view).to_dict())

    @app.put("/api/diagram/positions")
    def diagram_positions_save(body: DiagramPositionsIn, request: Request):
        return run(
            lambda c: ops.save_diagram_positions(
                c, body.view, body.positions, by=_who(request), commit=True
            ).to_dict()
        )

    @app.get("/api/mechanical/fed-by")
    def mechanical_fed_by(target: str):
        return run(lambda c: ops.fed_by(c, target).to_dict())

    @app.get("/api/brick-classes")
    def brick_classes(
        kind: str = "Equipment",
        q: str | None = None,
        limit: int = 60,
        under: str | None = None,
        own: bool = False,
    ):
        return run(lambda c: ops.brick_classes(c, kind, q, min(limit, 200), under, own).to_dict())

    # --- points: onto an equipment or a space, named from Brick ---------------

    @app.post("/api/points/suggest")
    def points_suggest(body: PointsSuggestIn):
        return run(lambda c: ops.suggest_point_names(c, body.target, body.points).to_dict())

    @app.post("/api/points/bind")
    def points_bind(body: PointsBindIn, request: Request):
        return run(
            lambda c: ops.bind_points(
                c,
                body.target,
                [p.model_dump() for p in body.points],
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/points/move")
    def points_move(body: PointMoveIn, request: Request):
        return run(
            lambda c: ops.move_points(
                c, body.moves, by=_who(request), note=body.note, commit=body.commit
            ).to_dict()
        )

    @app.put("/api/points/{point}/location")
    def point_location(point: str, body: PointLocationIn, request: Request):
        return run(
            lambda c: ops.set_point_location(
                c, point, body.located_in, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.put("/api/points/{point}")
    def point_set(point: str, body: PointIn, request: Request):
        return run(
            lambda c: ops.set_point(
                c,
                point,
                brick_class=body.brick_class,
                qualifier=body.qualifier,
                unit=body.unit,
                no_unit=body.no_unit,
                totalized=body.totalized,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    # Data integration (0.21.0): every point of a building in one list, the
    # same class or unit for several, and a point's adjustment. Reading is
    # anyone's; the changes are an operator's (required_role: a write).
    @app.get("/api/points")
    def points_list(
        building: str | None = None,
        query: str | None = None,
        missing: str | None = None,
        compact: bool = False,
    ):
        return run(
            lambda c: ops.model_points(c, building, query, missing, compact=compact).to_dict()
        )

    @app.post("/api/points/set")
    def points_set(body: PointsSetIn, request: Request):
        return run(
            lambda c: ops.set_points(
                c,
                body.points,
                brick_class=body.brick_class,
                unit=body.unit,
                no_unit=body.no_unit,
                totalized=body.totalized,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.put("/api/points/{point}/adjust")
    def point_adjust(point: str, body: PointAdjustIn, request: Request):
        return run(
            lambda c: ops.adjust_point(
                c,
                point,
                multiply=body.multiply,
                divide=body.divide,
                add=body.add,
                convert_from=body.convert_from,
                convert_to=body.convert_to,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    # Virtual points (0.21.0): a point worked out from other points by a formula.
    @app.get("/api/virtual-points")
    def virtual_points_list(building: str | None = None):
        return run(lambda c: ops.virtual_points(c, building).to_dict())

    @app.get("/api/virtual-points/proposals")
    def virtual_points_proposals(building: str | None = None):
        return run(lambda c: ops.virtual_total_proposals(c, building))

    @app.get("/api/virtual-points/meter")
    def virtual_points_meter(owner: str, brick_class: str | None = None):
        return run(lambda c: ops.virtual_meter_context(c, owner, brick_class))

    @app.get("/api/virtual-points/ref")
    def virtual_points_ref(owner: str, point: str):
        return run(lambda c: ops.virtual_point_ref(c, owner, point))

    @app.post("/api/virtual-points/check")
    def virtual_points_check(body: VirtualFormulaIn):
        return run(
            lambda c: ops.check_virtual_formula(
                c,
                body.owner,
                body.formula,
                body.step_s,
                body.point,
                body.missing,
                body.brick_class,
            )
        )

    @app.post("/api/virtual-points/preview")
    def virtual_points_preview(body: VirtualFormulaIn):
        return run(
            lambda c: ops.preview_virtual_point(
                c,
                body.owner,
                body.formula,
                body.step_s,
                body.point,
                body.start,
                body.end,
                missing=body.missing,
                brick_class=body.brick_class,
            )
        )

    @app.post("/api/virtual-points")
    def virtual_points_make(body: VirtualPointIn, request: Request):
        return run(
            lambda c: ops.set_virtual_point(
                c,
                owner=body.owner,
                brick_class=body.brick_class,
                name=body.name,
                unit=body.unit,
                formula=body.formula,
                step_s=body.step_s,
                missing=body.missing,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.put("/api/virtual-points/{point}")
    def virtual_points_set(point: str, body: VirtualPointIn, request: Request):
        return run(
            lambda c: ops.set_virtual_point(
                c,
                point,
                brick_class=body.brick_class,
                name=body.name,
                unit=body.unit,
                formula=body.formula,
                step_s=body.step_s,
                missing=body.missing,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/virtual-points/{point}/remove")
    def virtual_points_remove(point: str, body: CommitIn, request: Request):
        return run(
            lambda c: ops.remove_virtual_point(
                c, point, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/virtual-points/{point}/detach")
    def virtual_points_detach(point: str, body: CommitIn, request: Request):
        return run(
            lambda c: ops.detach_virtual_point(
                c, point, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # Templates (0.22.1): a virtual point written once for a kind of equipment.
    @app.get("/api/virtual-templates")
    def virtual_templates_list():
        return run(lambda c: ops.virtual_templates(c).to_dict())

    @app.post("/api/virtual-templates/check")
    def virtual_templates_check(body: VirtualTemplateCheckIn):
        return run(
            lambda c: ops.check_virtual_template(
                c, body.for_class, body.formula, body.point_name, body.template
            )
        )

    # what a template's formula can name on a kind of equipment (0.25.1)
    @app.get("/api/virtual-templates/points")
    def virtual_templates_points(for_class: str):
        return run(lambda c: ops.virtual_template_points(c, for_class))

    def _template_set(template: str | None, body: VirtualTemplateIn, request: Request):
        return run(
            lambda c: ops.set_virtual_template(
                c,
                template,
                name=body.name,
                for_class=body.for_class,
                brick_class=body.brick_class,
                point_name=body.point_name,
                unit=body.unit,
                formula=body.formula,
                step_s=body.step_s,
                missing=body.missing,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/virtual-templates")
    def virtual_templates_make(body: VirtualTemplateIn, request: Request):
        return _template_set(None, body, request)

    @app.put("/api/virtual-templates/{template}")
    def virtual_templates_set(template: str, body: VirtualTemplateIn, request: Request):
        return _template_set(template, body, request)

    @app.post("/api/virtual-templates/{template}/apply")
    def virtual_templates_apply(template: str, body: VirtualTemplateApplyIn, request: Request):
        return run(
            lambda c: ops.apply_virtual_template(
                c, template, body.building, body.only, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/virtual-templates/{template}/remove")
    def virtual_templates_remove(template: str, body: VirtualTemplateRemoveIn, request: Request):
        return run(
            lambda c: ops.remove_virtual_template(
                c, template, body.remove_points, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # A point's samples already in the store, put right after its adjustment
    # changed, and that taken back.
    @app.get("/api/points/{point}/history")
    def point_history(point: str):
        return run(lambda c: ops.point_history(c, point).to_dict())

    @app.post("/api/points/{point}/history/correct")
    def point_history_correct(point: str, body: PointHistoryIn, request: Request):
        return run(
            lambda c: ops.correct_history(
                c, point, since=body.since, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/points/history/{correction}/undo")
    def point_history_undo(correction: str, body: CommitIn, request: Request):
        return run(
            lambda c: ops.undo_history(
                c, correction, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/point-classes")
    def point_class_add(body: PointClassIn, request: Request):
        return run(
            lambda c: ops.add_point_class(
                c,
                body.label,
                body.parent,
                by=_who(request),
                commit=body.commit,
                no_unit=body.no_unit,
            ).to_dict()
        )

    @app.post("/api/mechanical/collections")
    def mechanical_add_collection(body: CollectionIn, request: Request):
        return run(
            lambda c: ops.add_collection(
                c,
                body.name,
                body.brick_class,
                body.part_of,
                body.located_in,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/mechanical/equipment")
    def mechanical_add(body: EquipmentIn, request: Request):
        return run(
            lambda c: ops.add_equipment(
                c,
                body.name,
                body.brick_class,
                body.part_of,
                body.fed_by,
                body.located_in,
                body.on,
                by=_who(request),
                commit=body.commit,
                metered_only=body.metered_only,
            ).to_dict()
        )

    @app.put("/api/mechanical/equipment/{equipment_id}")
    def mechanical_set(equipment_id: str, body: EquipmentPatch, request: Request):
        return run(
            lambda c: ops.set_equipment(
                c,
                equipment_id,
                body.brick_class,
                body.located_in,
                body.clear_location,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/mechanical/links")
    def mechanical_link(body: LinkIn, request: Request):
        fn = ops.unrelate if body.remove else ops.relate
        more = {"medium": body.medium} if body.medium and not body.remove else {}
        return run(
            lambda c: fn(
                c,
                body.subject,
                body.predicate,
                body.object,
                by=_who(request),
                commit=body.commit,
                **more,
            ).to_dict()
        )

    @app.post("/api/mechanical/connect-loops")
    def mechanical_connect_loops(body: ConnectLoopsIn, request: Request):
        return run(
            lambda c: ops.connect_loops(
                c,
                body.loop,
                body.supplied_by,
                body.via,
                by=_who(request),
                commit=body.commit,
                direction=body.direction,
            ).to_dict()
        )

    @app.post("/api/mechanical/service")
    def mechanical_service(body: ServiceIn, request: Request):
        return run(
            lambda c: ops.set_service(
                c,
                body.target,
                body.status,
                body.date,
                body.note,
                body.include_parts,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/mechanical/loop-direction")
    def mechanical_loop_direction(body: LoopDirectionIn, request: Request):
        return run(
            lambda c: ops.set_loop_direction(
                c, body.loop, body.other, body.direction, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/mechanical/medium")
    def mechanical_medium(body: MediumIn, request: Request):
        return run(
            lambda c: ops.set_medium(
                c, body.subject, body.object, body.medium, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/mechanical/zones")
    def mechanical_zone_add(body: ZoneIn, request: Request):
        return run(
            lambda c: ops.add_zone(
                c,
                body.name,
                body.supply,
                body.exhaust,
                body.rooms,
                body.on,
                by=_who(request),
                commit=True,
            ).to_dict()
        )

    @app.delete("/api/mechanical/zones/{zone_id}")
    def mechanical_zone_remove(zone_id: str, request: Request):
        return run(lambda c: ops.remove_zone(c, zone_id, by=_who(request), commit=True).to_dict())

    @app.get("/api/attribute-defs")
    def attribute_defs(curie: str | None = None):
        return run(lambda c: ops.attribute_defs(c, curie).to_dict())

    # every fact the site defined for itself, by class (0.45.0)
    @app.get("/api/site-facts")
    def site_facts():
        return run(lambda c: ops.site_facts(c).to_dict())

    @app.get("/api/removed")
    def removed_locations():
        return run(lambda c: ops.removed(c).to_dict())

    @app.get("/api/hidden")
    def hidden_locations():
        return run(lambda c: ops.hidden(c).to_dict())

    @app.post("/api/decide")
    def decide(body: DecideIn):
        return run(
            lambda c: ops.decide(
                c,
                body.decision,
                body.group_key,
                body.ids,
                body.value,
                body.scope,
                body.by,
                body.note,
            ).to_dict()
        )

    @app.post("/api/build-mapping")
    def build_mapping(body: BuildMappingIn):
        return run(
            lambda c: ops.build_mapping(
                c, body.scope, body.name, body.source_system, body.file, body.commit
            ).to_dict()
        )

    @app.post("/api/validate-brick")
    def validate_brick(base: str = "urn:plenum:"):
        return run(lambda c: ops.validate_brick(c, base=base).to_dict())

    # The Brick in use, and upgrading it (0.18.10). Reading is every signed-in
    # user's; checking, loading and discarding a release are an admin's
    # (required_role: ADMIN_WRITE). The file comes in the request itself:
    # nothing here names a path on the host.

    @app.get("/api/brick/release")
    def brick_release():
        return run(lambda c: ops.brick_release(c).to_dict())

    @app.post("/api/brick/upgrade")
    async def brick_upgrade_check(file: UploadFile, request: Request):
        from starlette.concurrency import run_in_threadpool

        from plenum.ops.brick_upgrade import MAX_RELEASE_BYTES

        raw = await file.read(MAX_RELEASE_BYTES + 1)
        if len(raw) > MAX_RELEASE_BYTES:
            raise HTTPException(status_code=413, detail="a Brick release file is a few MB")
        name, who = safe_name(file.filename, "Brick.ttl"), _who(request)
        # two Brick checks: off the event loop, like every other route's work
        return await run_in_threadpool(
            run, lambda c: ops.brick_upgrade_check(c, raw, name, who).to_dict()
        )

    @app.post("/api/brick/upgrade/load")
    def brick_upgrade_load(body: BrickUpgradeLoadIn, request: Request):
        return run(lambda c: ops.brick_upgrade_load(c, _who(request), body.sha256).to_dict())

    @app.post("/api/brick/upgrade/discard")
    def brick_upgrade_discard():
        return run(lambda c: ops.brick_upgrade_discard(c).to_dict())

    # ASHRAE 223 beside Brick (0.36.0). Reading is every signed-in user's;
    # the check and an owner's Brick-to-223 answers are an operator's; loading
    # a release is an admin's (ADMIN_WRITE). A release file comes in the
    # request itself, as Brick's does.

    @app.get("/api/s223")
    def s223_state():
        return run(lambda c: ops.s223_checks(c).to_dict())

    @app.get("/api/s223/mediums")
    def s223_mediums(q: str | None = None):
        return run(lambda c: ops.s223_mediums(c, q).to_dict())

    @app.get("/api/s223/crosswalk")
    def s223_crosswalk(q: str | None = None):
        return run(lambda c: ops.s223_crosswalk(c, q).to_dict())

    @app.post("/api/s223/crosswalk")
    def s223_crosswalk_set(body: S223ClassIn, request: Request):
        return run(
            lambda c: ops.set_s223_class(
                c,
                body.brick_class,
                body.s223_class,
                clear=body.clear,
                by=_who(request),
                note=body.note,
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/s223/check")
    def s223_check(body: S223CheckIn, request: Request):
        return run(lambda c: ops.s223_check(c, body.building, by=_who(request)).to_dict())

    @app.post("/api/s223/release")
    async def s223_load(request: Request, file: UploadFile | None = None, commit: bool = False):
        from starlette.concurrency import run_in_threadpool

        from plenum.ops.s223 import MAX_RELEASE_BYTES

        raw, name, who = None, None, _who(request)
        if file is not None:
            raw = await file.read(MAX_RELEASE_BYTES + 1)
            if len(raw) > MAX_RELEASE_BYTES:
                raise HTTPException(status_code=413, detail="a 223 release file is under 1 MB")
            name = safe_name(file.filename, "223p.ttl")
        return await run_in_threadpool(
            run,
            lambda c: ops.s223_load(c, raw=raw, source=name, by=who, commit=commit).to_dict(),
        )

    # Reading a project's 223 model in (0.39.0): an operator's, like any build.
    # Without commit the file is read and nothing is written.

    @app.get("/api/s223/imports")
    def s223_imports(building: str | None = None):
        return run(lambda c: ops.s223_imports(c, building).to_dict())

    @app.post("/api/s223/import")
    async def s223_import(
        request: Request,
        building: str,
        file: UploadFile | None = None,
        commit: bool = False,
        check: bool = False,
        sample: bool = False,
    ):
        from starlette.concurrency import run_in_threadpool

        from plenum.s223.absorb import MAX_BYTES

        raw, name, who = None, None, _who(request)
        if file is not None and not sample:
            raw = await file.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise HTTPException(status_code=413, detail="a 223 model file is under 64 MB")
            name = safe_name(file.filename, "model.ttl")
        return await run_in_threadpool(
            run,
            lambda c: ops.s223_import(
                c,
                building,
                raw=raw,
                source=name,
                by=who,
                commit=commit,
                check=check,
                sample=sample,
            ).to_dict(),
        )

    @app.post("/api/s223/imports/{import_id}/remove")
    def s223_import_remove(import_id: str, request: Request, commit: bool = False):
        return run(
            lambda c: ops.s223_import_remove(
                c, import_id, by=_who(request), commit=commit
            ).to_dict()
        )

    @app.get("/api/s223/connections")
    def s223_connections(equipment: str):
        return run(lambda c: ops.s223_connections(c, equipment).to_dict())

    # Approved deviations from Brick (0.12.1). Reading is every signed-in
    # user's; approving and revoking are an operator's (required_role: a
    # change), and the name recorded is the session's, never the request's.

    # Points whose class says less than their names do (0.42.0): reads only.
    @app.get("/api/brick/too-general")
    def brick_too_general(building: str | None = None):
        return run(lambda c: ops.too_general(c, building).to_dict())

    @app.get("/api/brick/setpoints")
    def brick_setpoints(building: str | None = None):
        return run(lambda c: ops.setpoints_to_link(c, building).to_dict())

    # the links made (0.45.3), listed with Unlink on Data integration
    @app.get("/api/points/setpoints/links")
    def points_setpoint_links(building: str | None = None):
        return run(lambda c: ops.setpoint_links(c, building).to_dict())

    @app.post("/api/points/setpoints/link")
    def points_link_setpoints(body: SetpointLinksIn, request: Request):
        return run(
            lambda c: ops.link_setpoints(
                c, body.pairs, by=_who(request), note=body.note, commit=body.commit
            ).to_dict()
        )

    @app.post("/api/points/setpoints/unlink")
    def points_unlink_setpoint(body: SetpointUnlinkIn, request: Request):
        return run(
            lambda c: ops.unlink_setpoint(
                c, body.setpoint, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/points/setpoints/unlink-many")
    def points_unlink_setpoints(body: SetpointsUnlinkIn, request: Request):
        return run(
            lambda c: ops.unlink_setpoints(
                c, body.setpoints, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # Point check (0.46.1; Needs attention from 0.45.4): one list a building, read in one request
    @app.get("/api/points/attention")
    def points_attention(building: str | None = None):
        return run(lambda c: ops.needs_attention(c, building).to_dict())

    @app.post("/api/points/attention/leave")
    def points_attention_leave(body: LeaveIn, request: Request):
        return run(
            lambda c: ops.leave_as_is(
                c, body.points, body.leave, body.kind, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.get("/api/brick/deviations")
    def brick_deviations(revoked: bool = False):
        return run(lambda c: ops.deviations(c, revoked=revoked).to_dict())

    @app.post("/api/brick/deviations")
    def brick_deviations_approve(body: DeviationsIn, request: Request):
        return run(
            lambda c: ops.approve_deviations(
                c,
                [f.model_dump() for f in body.findings],
                body.reason,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/brick/deviations/{deviation}/revoke")
    def brick_deviation_revoke(deviation: str, body: DeviationRevokeIn, request: Request):
        return run(
            lambda c: ops.revoke_deviation(
                c, deviation, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # --- the agent panel (API path, R-33) -------------------------------------

    # --- acquisition: the Connections page --------------------------------

    @app.get("/api/nodes")
    def nodes(count: bool = True):
        # count=false leaves out each node's samples in 24 hours, which is a
        # count over a day of samples: the pages ask for it afterwards (0.28.3)
        return run(lambda c: ops.nodes(c, count=count).to_dict())

    @app.post("/api/nodes")
    def nodes_post(body: NodeIn):
        return run(lambda c: ops.register_node(c, body.code, body.label, body.host, True).to_dict())

    @app.put("/api/nodes/{code}")
    def nodes_put(code: str, body: NodeIn):
        return run(lambda c: ops.set_node(c, code, body.label, body.host, True).to_dict())

    @app.get("/api/connections")
    def connections(node: str | None = None, group: str | None = None):
        return run(lambda c: ops.connections(c, node, group).to_dict())

    @app.post("/api/connections")
    def connections_post(body: ConnectionIn):
        return run(
            lambda c: ops.add_connection(
                c,
                body.node,
                body.kind,
                body.label,
                body.address,
                body.device_path,
                body.device_instance,
                body.group,
                body.tuning,
                body.vendor,
                body.model,
                commit=True,
            ).to_dict()
        )

    @app.put("/api/connections/{connection_id}")
    def connections_put(connection_id: str, body: ConnectionPatch):
        return run(
            lambda c: ops.set_connection(
                c,
                connection_id,
                body.tuning,
                body.enabled,
                body.group,
                body.label,
                body.address,
                body.device_instance,
                body.vendor,
                body.model,
                body.notes,
                credential=body.credential,
                commit=True,
            ).to_dict()
        )

    @app.delete("/api/connections/{connection_id}")
    def connections_delete(connection_id: str):
        return run(lambda c: ops.remove_connection(c, connection_id, commit=True).to_dict())

    @app.get("/api/tuning")
    def tuning(kind: str | None = None):
        return run(lambda c: ops.tuning_profiles(c, kind).to_dict())

    @app.post("/api/tuning")
    def tuning_post(body: TuningIn):
        return run(
            lambda c: ops.add_tuning(
                c, body.kind, body.name, body.interval_s, body.use_cov, body.config, commit=True
            ).to_dict()
        )

    @app.post("/api/tuning/assign")
    def tuning_assign(body: AssignTuningIn):
        return run(
            lambda c: ops.assign_tuning(c, body.connections, body.profile, commit=True).to_dict()
        )

    @app.put("/api/tuning/{profile_id}")
    def tuning_put(profile_id: str, body: TuningPatch):
        return run(
            lambda c: ops.set_tuning(
                c, profile_id, body.name, body.interval_s, body.use_cov, body.config, commit=True
            ).to_dict()
        )

    @app.delete("/api/tuning/{profile_id}")
    def tuning_delete(profile_id: str):
        return run(lambda c: ops.remove_tuning(c, profile_id, commit=True).to_dict())

    @app.post("/api/connections/import")
    def connections_import(body: ImportConnectionsIn):
        path = body.file  # a path on the host, as /api/upload returns it
        return run(
            lambda c: ops.import_devices(
                c,
                body.node,
                path,
                body.prefix,
                body.tuning,
                body.routers,
                body.columns,
                commit=body.commit,
                kind=body.kind,
                credentials=body.credentials,
            ).to_dict()
        )

    @app.get("/api/connections/template.csv")
    def connections_template():
        from plenum.connectors.device_list import TEMPLATE

        return StreamingResponse(
            iter([TEMPLATE]),
            media_type="text/csv",
            headers={"Content-Disposition": 'attachment; filename="plenum-devices.csv"'},
        )

    @app.get("/api/connections/{connection_id}/points")
    def connection_points(connection_id: str):
        return run(lambda c: ops.learned_points(c, connection_id).to_dict())

    # --- units: one list for every data source (migration 0021) -----------------

    @app.get("/api/units")
    def units_get(q: str | None = None, limit: int = 50):
        return run(lambda c: ops.units(c, q, max(1, min(limit, 500))).to_dict())

    @app.get("/api/units/unmapped")
    def units_unmapped():
        return run(lambda c: ops.unmapped_units(c).to_dict())

    @app.post("/api/units/map")
    def units_map(body: MapUnitIn, request: Request):
        return run(
            lambda c: ops.map_unit(c, body.raw, body.unit, _who(request), commit=True).to_dict()
        )

    # --- Modbus points: built on the device, each read live (decisions 2026-11-09)

    @app.get("/api/connections/{connection_id}/modbus/points")
    def modbus_points_get(connection_id: str, live: bool = False):
        return run(lambda c: ops.modbus_points(c, connection_id, live=live).to_dict())

    @app.post("/api/connections/{connection_id}/modbus/points")
    def modbus_points_post(connection_id: str, body: ModbusPointIn):
        return run(
            lambda c: ops.set_modbus_point(
                c,
                connection_id,
                body.name,
                body.table,
                body.address,
                body.data_type,
                body.byte_order,
                body.word_swap,
                body.scale,
                body.unit,
                body.writable,
                body.description,
                body.point,
                commit=True,
            ).to_dict()
        )

    @app.delete("/api/connections/{connection_id}/modbus/points/{point_id}")
    def modbus_points_delete(connection_id: str, point_id: str):
        return run(lambda c: ops.remove_modbus_point(c, point_id, commit=True).to_dict())

    @app.get("/api/modbus/templates")
    def modbus_templates_get(template: str | None = None):
        return run(lambda c: ops.modbus_templates(c, template).to_dict())

    @app.post("/api/modbus/templates")
    def modbus_templates_post(body: SaveTemplateIn, request: Request):
        return run(
            lambda c: ops.save_modbus_template(
                c,
                body.connection,
                body.name,
                body.description,
                body.replace,
                _who(request),
                commit=True,
            ).to_dict()
        )

    @app.post("/api/modbus/templates/{template_id}/apply")
    def modbus_templates_apply(template_id: str, body: ApplyTemplateIn):
        return run(
            lambda c: ops.apply_modbus_template(
                c, template_id, body.connections, commit=True
            ).to_dict()
        )

    @app.delete("/api/modbus/templates/{template_id}")
    def modbus_templates_delete(template_id: str):
        return run(lambda c: ops.remove_modbus_template(c, template_id, commit=True).to_dict())

    # a read of the device with a point's parameters as typed: POST because it
    # reaches out to a device, so it is an operator's, not a viewer's
    @app.post("/api/connections/{connection_id}/modbus/read")
    def modbus_read(connection_id: str, body: ModbusReadIn):
        return run(
            lambda c: ops.read_modbus(
                c,
                connection_id,
                body.table,
                body.address,
                body.data_type,
                body.byte_order,
                body.word_swap,
                body.scale,
                body.timeout_s,
            ).to_dict()
        )

    @app.post("/api/connections/ping")
    def connections_ping(body: PingIn):
        return run(
            lambda c: ops.ping_devices(c, body.connections, timeout_s=body.timeout_s).to_dict()
        )

    @app.post("/api/connections/{connection_id}/learn")
    def connection_learn(connection_id: str, body: LearnIn):
        def go(c):
            local = body.local_address
            if not local:
                with c.cursor() as cur:
                    cur.execute(
                        "select a.host from connection x join acquisition_node a "
                        "on a.id = x.node_id where x.id::text = %s or x.device_path = %s "
                        "or x.label = %s",
                        (connection_id, connection_id, connection_id),
                    )
                    row = cur.fetchone()
                c.rollback()
                local = (row[0] if row and row[0] else None) or "host"
            return ops.learn_device(c, connection_id, local, body.timeout_s, commit=True).to_dict()

        return run(go)

    @app.post("/api/nodes/{code}/export-config")
    def node_export_config(code: str, body: ExportConfigIn):
        out = upload_dir() / "volttron-config" / code

        def go(c):
            r = ops.export_volttron_config(c, code, out, body.timezone).to_dict()
            script = Path(r["script"]) if r.get("script") else None
            r["script_text"] = script.read_text() if script and script.is_file() else ""
            return r

        return run(go)

    # --- agent --------------------------------------------------------------
    @app.get("/api/agent/config")
    def agent_cfg():
        if state["agent"] is not None:
            return state["agent"].cfg.public()
        return agent_config().public()

    # --- settings: the owner (in the database) -----------------------------------

    @app.get("/api/settings/owner")
    def settings_owner():
        return run(ops.owner)

    @app.put("/api/settings/owner")
    def settings_owner_put(body: dict[str, str | None]):
        name = (body.get("owner_name") or "").strip() or None

        def go(c):
            ops.set_setting(c, ops.settings.OWNER_NAME, name)
            return ops.owner(c)

        return run(go)

    # --- credentials (decisions 2026-11-09) ------------------------------------
    #
    # Write-only: nothing here returns a secret. Node tokens are issued only
    # on the host (`plenum node token`), never over HTTP: the screens have no
    # sign-in yet, and a token is what lets a caller fetch a login.

    def _actor(request: Request) -> str:
        who = getattr(request.state, "user", None)
        return who.username if who else f"web:{_ip(request) or '?'}"

    @app.get("/api/credentials")
    def credentials_get(source: str | None = None):
        return run(lambda c: credential_ops.credentials(c, source).to_dict())

    @app.post("/api/credentials")
    def credentials_post(body: CredentialIn, request: Request):
        return run(
            lambda c: credential_ops.set_credential(
                c,
                body.name,
                body.secret,
                body.kind,
                body.username,
                body.description,
                _actor(request),
                source_kind=body.source_kind,
            ).to_dict()
        )

    @app.put("/api/credentials/{name}")
    def credentials_put(name: str, body: CredentialPatch, request: Request):
        def go(c):
            if body.secret:
                cur = next(
                    (x for x in credential_ops.credentials(c).credentials if x.name == name), None
                )
                if cur is None:
                    raise HTTPException(status_code=404, detail=f"no credential {name!r}")
                return credential_ops.set_credential(
                    c, name, body.secret, cur.kind, body.username, body.description, _actor(request)
                ).to_dict()
            return credential_ops.update_credential(
                c, name, body.username, body.description, _actor(request)
            ).to_dict()

        return run(go)

    @app.delete("/api/credentials/{name}")
    def credentials_delete(name: str, request: Request):
        return run(lambda c: credential_ops.remove_credential(c, name, _actor(request)).to_dict())

    @app.get("/api/credentials/events")
    def credentials_events(
        credential: str | None = None,
        node: str | None = None,
        limit: int = 100,
        source: str | None = None,
    ):
        return run(
            lambda c: credential_ops.credential_events(c, credential, node, limit, source).to_dict()
        )

    @app.get("/api/nodes/{code}/tokens")
    def node_tokens(code: str):
        return run(lambda c: credential_ops.tokens(c, code).to_dict())

    @app.delete("/api/nodes/{code}/tokens")
    def node_tokens_revoke(code: str, request: Request):
        return run(lambda c: credential_ops.revoke_tokens(c, code, _actor(request)).to_dict())

    @app.get("/api/node/credentials/{name}")
    def node_credential(name: str, request: Request):
        """What a node's driver calls, with `Authorization: Bearer <node token>`."""
        auth = request.headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        try:
            with db() as conn:
                s = credential_ops.fetch_for_node(conn, token, name, peer=_actor(request))
        except credential_ops.Denied as exc:
            raise HTTPException(status_code=403, detail="not allowed") from exc
        except (LookupError, MasterKeyError) as exc:
            raise HTTPException(status_code=503, detail=f"credential unavailable: {exc}") from exc
        return JSONResponse(
            {"name": s.name, "kind": s.kind, "username": s.username, "secret": s.secret},
            headers={"cache-control": "no-store"},
        )

    # --- a node keeps its own driver configs current (0.18.0) -----------------
    #
    # Both are the node's, by its token; neither takes a session. A node reads
    # and reports on its own configs only (ops/node_sync.py).

    def _node_token(request: Request) -> str:
        auth = request.headers.get("authorization", "")
        return auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    @app.get("/api/node/config")
    def node_config_get(request: Request, have: str | None = None):
        """What a node's sync service calls: its device configs, or `unchanged`."""
        try:
            with db() as conn:
                doc = node_sync.config_for_node(
                    conn, _node_token(request), have, peer=_actor(request)
                ).to_dict()
        except credential_ops.Denied as exc:
            raise HTTPException(status_code=403, detail="not allowed") from exc
        return JSONResponse(doc, headers={"cache-control": "no-store"})

    @app.post("/api/node/config")
    async def node_config_report(request: Request):
        """What the node says after an apply: revision, stored, deleted, error."""
        raw = await request.body()
        if len(raw) > NODE_REPORT_MAX:
            raise HTTPException(status_code=413, detail="report too large")
        token, peer = _node_token(request), _actor(request)

        def record(report):
            with db() as conn:
                return node_sync.report_from_node(conn, token, report, peer=peer)

        try:
            return await run_in_threadpool(record, json.loads(raw or b"{}"))
        except credential_ops.Denied as exc:
            raise HTTPException(status_code=403, detail="not allowed") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/api/node/status")
    async def node_status_report(request: Request):
        """What a node says about its own machine, each minute (0.24.0)."""
        raw = await request.body()
        if len(raw) > 64 * 1024:
            raise HTTPException(status_code=413, detail="report too large")
        token, peer = _node_token(request), _actor(request)

        def record(report):
            with db() as conn:
                return diagnostics_ops.report_from_node(conn, token, report, peer=peer)

        try:
            return await run_in_threadpool(record, json.loads(raw or b"{}"))
        except credential_ops.Denied as exc:
            raise HTTPException(status_code=403, detail="not allowed") from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # --- Sync sources (0.30.0, docs/data-integration.md) ---------------------------
    #
    # A person's side: any signed-in user reads them, an admin adds one and
    # renews its token (ADMIN_WRITE), since the token is what lets a system
    # outside Plenum write samples.

    @app.get("/api/sync-sources")
    def sync_sources():
        return run(lambda c: sync_ops.sync_sources(c).to_dict())

    @app.get("/api/sync-sources/{code}/tree")
    def sync_sources_tree(
        code: str,
        site: str | None = None,
        equip: str | None = None,
        find: str | None = None,
        unbound: bool = False,
        place: str | None = None,
    ):
        """One level of a source's points: its sites, a site's equipment, or
        an equipment's points (`equip=` with nothing after it is the points
        on no equipment). `place` is an equipment's path as the equipment
        level gave it, as JSON: the points of that one where two share a name."""
        at = None
        if place is not None:
            try:
                at = json.loads(place)
            except ValueError:
                at = None
            if not isinstance(at, list):
                raise HTTPException(status_code=400, detail="place is a JSON list of names")
        return run(lambda c: sync_ops.sync_tree(c, code, site, equip, find, unbound, at).to_dict())

    @app.get("/api/sync-sources/{code}/points")
    def sync_sources_points(code: str):
        """The source's points that are in the model."""
        return run(lambda c: sync_ops.sync_points(c, code).to_dict())

    @app.post("/api/sync-sources")
    def sync_sources_post(body: SyncSourceIn, request: Request):
        return run(
            lambda c: sync_ops.add_sync_source(
                c, body.code, body.label, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/sync-sources/{code}")
    def sync_sources_set(code: str, body: SyncSourceSetIn, request: Request):
        """The one project at the source this sync source is for."""
        return run(
            lambda c: sync_ops.set_sync_source(
                c, code, body.scope, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/sync-sources/{code}/learn")
    def sync_sources_learn(code: str, body: CommitIn, request: Request):
        """Ask the source for its point list; its sender sends it at its next call."""
        return run(
            lambda c: sync_ops.ask_points(c, code, by=_who(request), commit=body.commit).to_dict()
        )

    # Bring in past data (0.41.0, ops/past.py): a person asks on the source,
    # its sender picks the request up and sends a month at a time, and Plenum
    # copies each month to the points. Asking is an admin's, like Learn: it
    # sets the source system reading for hours.

    @app.get("/api/sync-sources/{code}/past")
    def sync_sources_past(code: str):
        return run(lambda c: past_ops.past_data(c, code).to_dict())

    @app.post("/api/sync-sources/{code}/past")
    def sync_sources_past_ask(code: str, body: PastDataIn, request: Request):
        return run(
            lambda c: past_ops.ask_past(
                c, code, body.site, body.since, body.again, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/sync-sources/{code}/past/{rid}/cancel")
    def sync_sources_past_cancel(code: str, rid: str, body: CommitIn, request: Request):
        return run(
            lambda c: past_ops.cancel_past(c, rid, by=_who(request), commit=body.commit).to_dict()
        )

    @app.post("/api/sync-sources/{code}/past/{rid}/retry")
    def sync_sources_past_retry(code: str, rid: str, body: CommitIn, request: Request):
        return run(
            lambda c: past_ops.retry_past(c, rid, by=_who(request), commit=body.commit).to_dict()
        )

    @app.post("/api/sync-sources/{code}/token")
    def sync_sources_token(code: str, body: CommitIn, request: Request):
        return run(
            lambda c: sync_ops.renew_sync_token(
                c, code, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # --- MQTT sources (0.31.0) ------------------------------------------------
    #
    # A broker Plenum listens to (docs/data-integration.md, MQTT sources). Any
    # signed-in user reads them; adding or changing one is an admin's
    # (ADMIN_WRITE), since it says where Plenum connects out to and with which
    # login. The login itself is in the credential store and is never returned.

    @app.get("/api/mqtt-sources")
    def mqtt_sources():
        return run(lambda c: mqtt_ops.mqtt_sources(c).to_dict())

    @app.post("/api/mqtt-sources")
    def mqtt_sources_post(body: MqttSourceIn, request: Request):
        return run(
            lambda c: mqtt_ops.add_mqtt_source(
                c,
                body.code,
                body.host,
                body.label,
                body.port,
                body.tls,
                body.topics,
                body.layout,
                body.credential,
                body.ca_file,
                body.client_id,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/mqtt-sources/{code}")
    def mqtt_sources_set(code: str, body: MqttSourceSetIn, request: Request):
        return run(
            lambda c: mqtt_ops.set_mqtt_source(
                c,
                code,
                body.label,
                body.host,
                body.port,
                body.tls,
                body.topics,
                body.layout,
                body.credential,
                body.ca_file,
                body.client_id,
                body.discover,
                body.enabled,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    # --- Haystack sources (0.34.0) -------------------------------------------
    #
    # A server Plenum signs in to and reads stored history from
    # (docs/data-integration.md, Haystack sources). Any signed-in user reads
    # them; adding, changing or trying one is an admin's (ADMIN_WRITE), since
    # it says where Plenum connects out to and with which login. The login is
    # in the credential store and is never returned. Learn is the sync
    # source's route (/api/sync-sources/{code}/learn).

    @app.get("/api/haystack-sources")
    def haystack_sources():
        return run(lambda c: haystack_ops.haystack_sources(c).to_dict())

    @app.post("/api/haystack-sources")
    def haystack_sources_post(body: HaystackSourceIn, request: Request):
        return run(
            lambda c: haystack_ops.add_haystack_source(
                c,
                body.code,
                body.uri,
                body.label,
                body.credential,
                body.sign_in,
                body.ca_file,
                body.learn_filter,
                body.group_tag,
                body.every_s,
                body.pause_ms,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/haystack-sources/{code}")
    def haystack_sources_set(code: str, body: HaystackSourceSetIn, request: Request):
        return run(
            lambda c: haystack_ops.set_haystack_source(
                c,
                code,
                body.label,
                body.uri,
                body.credential,
                body.sign_in,
                body.ca_file,
                body.learn_filter,
                body.group_tag,
                body.every_s,
                body.pause_ms,
                body.enabled,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/haystack-sources/{code}/check")
    def haystack_sources_check(code: str):
        """Sign in and read a little, and write nothing: five requests."""
        return run(lambda c: haystack_ops.check(c, code).to_dict())

    # Plenum's own broker (0.32.0). Anyone signed in sees it and who is
    # connected; an admin switches it on and gives out logins (ADMIN_WRITE),
    # since a login lets a device outside Plenum send it data. A login's
    # password is in the answer that made it, once, and nowhere after.

    @app.get("/api/mqtt-broker")
    def mqtt_broker_get():
        return run(lambda c: broker_ops.broker(c).to_dict())

    @app.post("/api/mqtt-broker")
    def mqtt_broker_set(body: BrokerIn, request: Request):
        return run(
            lambda c: broker_ops.set_broker(
                c,
                body.enabled,
                body.port,
                body.local_port,
                body.cert_file,
                body.key_file,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/mqtt-broker/logins")
    def mqtt_broker_login_add(body: BrokerLoginIn, request: Request):
        return run(
            lambda c: broker_ops.add_broker_login(
                c, body.name, body.topics, body.note, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/mqtt-broker/logins/{name}")
    def mqtt_broker_login_set(name: str, body: BrokerLoginSetIn, request: Request):
        if body.remove:
            return run(
                lambda c: broker_ops.remove_broker_login(
                    c, name, by=_who(request), commit=body.commit
                ).to_dict()
            )
        return run(
            lambda c: broker_ops.set_broker_login(
                c,
                name,
                body.topics,
                body.enabled,
                body.note,
                body.new_password,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/mqtt-broker/source")
    def mqtt_broker_source(body: BrokerSourceIn, request: Request):
        return run(
            lambda c: broker_ops.add_broker_source(
                c,
                body.code,
                body.label,
                body.topics,
                body.layout,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    # The sender's side, with `Authorization: Bearer <the source's token>` and
    # no session. A sender that is refused learns nothing of why.

    async def _from_sender(request: Request, call):
        raw = await request.body()
        if len(raw) > SYNC_BODY_MAX:
            raise HTTPException(status_code=413, detail="too large: send it in parts")
        token, peer = _node_token(request), _actor(request)
        # the project the sender says it runs in, for a source that is for one
        scope = request.headers.get(SYNC_SCOPE_HEADER)

        def go(body):
            with db() as conn:
                return call(conn, token, body, peer, scope)

        try:
            return await run_in_threadpool(go, json.loads(raw or b"{}"))
        except credential_ops.Denied as exc:
            raise HTTPException(status_code=403, detail="not allowed") from exc
        except sync_ops.WrongScope as exc:  # its token is good: it may know why
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ValueError as exc:  # a body that is not JSON, or not the shape
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/sync/wanted")
    async def sync_wanted(request: Request):
        """Which of its points are bound, and how far each has been received."""
        return await _from_sender(
            request, lambda c, t, _b, p, s: sync_ops.wanted(c, t, peer=p, scope=s)
        )

    @app.post("/api/sync/points")
    async def sync_points(request: Request):
        """The sender's point list, or a part of it."""
        return await _from_sender(
            request, lambda c, t, b, p, s: sync_ops.receive_points(c, t, b, peer=p, scope=s)
        )

    @app.post("/api/sync/samples")
    async def sync_samples(request: Request):
        """Samples of bound points, with the source's own times."""
        return await _from_sender(
            request, lambda c, t, b, p, s: sync_ops.receive_samples(c, t, b, peer=p, scope=s)
        )

    @app.get("/api/sync/past")
    async def sync_past_next(request: Request):
        """The next month of past data to send, with the ids to send it for."""
        return await _from_sender(
            request, lambda c, t, _b, p, s: past_ops.past_next(c, t, peer=p, scope=s)
        )

    @app.post("/api/sync/past")
    async def sync_past_report(request: Request):
        """A month of past data is in the landing table (or could not be sent)."""
        return await _from_sender(
            request, lambda c, t, b, p, s: past_ops.past_report(c, t, b, peer=p, scope=s)
        )

    # --- Diagnostics (0.24.0, docs/diagnostics.md) --------------------------------
    #
    # All of it is an admin's (required_role: ADMIN_ANY), reading included.

    @app.get("/api/diagnostics")
    def diagnostics(view: str = "recent"):
        if view not in ("recent", "long"):
            raise HTTPException(status_code=400, detail="view is recent or long")
        return run(lambda c: diagnostics_ops.report(c, view).to_dict())

    @app.get("/api/diagnostics/warnings")
    def diagnostics_warnings():
        return run(lambda c: diagnostics_ops.warnings(c).to_dict())

    @app.put("/api/diagnostics/lines/{key}")
    def diagnostics_line(key: str, body: DiagnosticsLineIn):
        return run(lambda c: diagnostics_ops.set_line(c, key, body.value).to_dict())

    # --- Activity (0.26.0, docs/activity.md) ---------------------------------------
    #
    # Who changed what. Any signed-in user reads the model's and the data's
    # changes; the setup's (users, tokens, credentials, settings) and
    # sign-ins are shown to an admin only.

    @app.get("/api/activity")
    def activity(
        request: Request,
        before: str | None = None,
        who: str | None = None,
        area: str | None = None,
        q: str | None = None,
        limit: int = activity_ops.PAGE,
    ):
        admin = request.state.user.can("admin")
        try:
            return run(
                lambda c: activity_ops.activity(c, admin, before, who, area, q, limit).to_dict()
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Alerts (0.25.0, docs/alerts.md): where a warning is sent. An admin's,
    # like the rest of Diagnostics. Addresses and the mail password go to the
    # app's secrets file and are never sent back.

    @app.get("/api/diagnostics/alerts")
    def diagnostics_alerts():
        fields = app_settings.describe(fields=app_settings.ALERT_FIELDS)
        return run(lambda c: {**alerts_ops.alerts(c).to_dict(), "fields": fields})

    @app.put("/api/diagnostics/alerts")
    def diagnostics_alerts_put(body: dict[str, str | None]):
        try:
            app_settings.update(body, fields=app_settings.ALERT_FIELDS)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return diagnostics_alerts()

    @app.post("/api/diagnostics/alerts/test")
    def diagnostics_alerts_test():
        tested = alerts_ops.test()
        return {**tested.to_dict(), "ok": tested.ok}

    # --- a building's wiki page (0.15.0) ----------------------------------------
    #
    # Reading is anyone's; saving is an operator's (required_role: a write
    # that is not under /api/settings).

    @app.get("/api/wiki")
    def wiki_list(hidden: bool = False):
        return run(lambda c: ops.wiki(c, hidden=hidden).to_dict())

    @app.get("/api/wiki/{building}")
    def wiki_get(building: str, revision: int | None = None):
        return run(lambda c: ops.wiki(c, building, revision=revision).to_dict())

    @app.put("/api/wiki/{building}")
    def wiki_put(building: str, body: WikiIn, request: Request):
        return run(
            lambda c: ops.set_wiki(
                c, building, body.text, by=_who(request), note=body.note, commit=body.commit
            ).to_dict()
        )

    # --- publish (0.14.0; docs/publish.md) --------------------------------------
    #
    # Reading the state is anyone's; publishing is an operator's; where the
    # store is, is an admin's (`/api/settings`). There is no MCP or agent tool
    # for publishing: a person publishes.

    @app.get("/api/publish")
    def publish_get():
        return run(lambda c: publish_ops.publish_status(c).to_dict())

    @app.post("/api/publish")
    def publish_post(body: PublishIn, request: Request):
        return run(
            lambda c: publish_ops.publish(
                c, body.area, body.building, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/publish/changed")
    def publish_changed_post(body: PublishChangedIn, request: Request):
        return run(
            lambda c: publish_ops.publish_changed(
                c, by=_who(request), commit=body.commit, first=body.first
            ).to_dict()
        )

    # Sampling rules (0.19.1): read here, set by asking the agent.
    @app.get("/api/sampling")
    def sampling_get():
        return run(lambda c: sampling_ops.sampling_rules(c).to_dict())

    # Data quality (0.20.0): what the checks found, device health, a point's
    # samples for the graph. Reading is anyone's; asking for an older range
    # to be checked is an operator's (required_role: a write).
    @app.get("/api/quality")
    def quality_get(
        building: str,
        kind: str | None = None,
        state: str | None = None,
        since: str | None = None,
        until: str | None = None,
        device: str | None = None,
        area: str | None = None,
        outcome: str | None = None,
    ):
        return run(
            lambda c: quality_ops.findings(
                c,
                building,
                kind=kind,
                state=state,
                since=since,
                until=until,
                device=device,
                area=area,
                outcome=outcome,
            ).to_dict()
        )

    # 0.38.1: every building with how much is waiting in it, so nobody has to
    # open each one to learn where the problems are.
    @app.get("/api/quality/buildings")
    def quality_buildings_get():
        return run(lambda c: quality_ops.waiting(c).to_dict())

    # 0.20.3: what happens to a finding is an operator's to say.
    @app.post("/api/quality/decide")
    def quality_decide_post(body: QualityDecideIn, request: Request):
        return run(
            lambda c: quality_ops.decide(
                c,
                body.ids,
                body.outcome,
                note=body.note,
                again=body.again,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    # 0.20.5: a fill or an exclusion changes samples in the store, so it is
    # an operator's (required_role: a write). The preview is anyone's to see.
    @app.get("/api/quality/preview")
    def quality_preview_get(
        finding: str, value: float | None = None, other: str | None = None, similar: bool = False
    ):
        return run(
            lambda c: quality_fix_ops.preview(
                c, finding, value=value, other=other, similar=similar
            ).to_dict()
        )

    @app.post("/api/quality/preview")
    def quality_preview_post(body: QualityPreviewIn):
        return run(
            lambda c: quality_fix_ops.preview(
                c,
                body.finding,
                value=body.value,
                other=body.other,
                similar=body.similar,
                series=body.series,
                time_zone=body.time_zone,
            ).to_dict()
        )

    @app.post("/api/quality/fill")
    def quality_fill_post(body: QualityFillIn, request: Request):
        return run(
            lambda c: quality_fix_ops.fill(
                c,
                body.finding,
                body.method,
                value=body.value,
                note=body.note,
                by=_who(request),
                commit=body.commit,
                other=body.other,
                series=body.series,
                source=body.source,
                time_zone=body.time_zone,
            ).to_dict()
        )

    # 0.34.1: every point of an outage, or of a line of several points, each
    # by Plenum's suggestion. The dry run is the count the page shows first.
    @app.post("/api/quality/fill-suggested")
    def quality_fill_suggested_post(body: QualityFillManyIn, request: Request):
        return run(
            lambda c: quality_fix_ops.fill_suggested(
                c,
                ids=body.ids,
                building=body.building,
                since=body.since,
                until=body.until,
                kind=body.kind,
                note=body.note,
                by=_who(request),
                commit=body.commit,
                include_critical=body.include_critical,
            ).to_dict()
        )

    @app.post("/api/quality/undo")
    def quality_undo_post(body: QualityUndoIn, request: Request):
        return run(
            lambda c: quality_fix_ops.undo(
                c,
                correction_id=body.correction,
                finding_id=body.finding,
                batch=body.batch,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.get("/api/quality/corrections")
    def quality_corrections_get(building: str):
        return run(lambda c: quality_fix_ops.corrections(c, building).to_dict())

    # 0.20.6: the saved custom checks are read here and set by asking the
    # agent. 0.32.2: one is taken away on the Data quality page's Rules tab.
    @app.get("/api/quality/checks")
    def quality_checks_get():
        return run(lambda c: quality_checks_ops.quality_checks(c).to_dict())

    @app.post("/api/quality/checks/remove")
    def quality_checks_remove_post(body: QualityCheckRemoveIn, request: Request):
        return run(
            lambda c: quality_checks_ops.remove_quality_check(
                c, body.name, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # 0.35.0: a custom check is written on the Rules tab too. The dry run
    # checks the condition as it is typed and says how many points it would
    # check; a look tries it over the last days, and saves nothing.
    @app.post("/api/quality/checks")
    def quality_checks_post(body: QualityCheckSetIn, request: Request):
        return run(
            lambda c: quality_checks_ops.set_quality_check(
                c,
                body.name,
                body.group,
                body.condition,
                minutes=body.minutes,
                unit=body.unit,
                off=body.off,
                by=_who(request),
                commit=body.commit,
                time_zone=body.time_zone,
                method=body.method,
                level=body.level,
                least=body.least,
            ).to_dict()
        )

    @app.post("/api/quality/checks/look")
    def quality_checks_look_post(body: QualityLookIn):
        end = dt.datetime.now(dt.UTC)
        days = max(1, min(body.days, quality_checks_ops.MAX_LOOK_DAYS))
        return run(
            lambda c: quality_checks_ops.look(
                c,
                body.building,
                body.group,
                body.condition,
                end - dt.timedelta(days=days),
                end,
                minutes=body.minutes,
                unit=body.unit,
                time_zone=body.time_zone,
                method=body.method,
                level=body.level,
                least=body.least,
            ).to_dict()
        )

    @app.get("/api/quality/checks/names")
    def quality_checks_names_get(group: str, unit: str | None = None):
        return run(lambda c: quality_checks_ops.names(c, group, unit=unit).to_dict())

    @app.get("/api/quality/rules")
    def quality_rules_get():
        return run(lambda c: quality_rules_ops.quality_rules(c).to_dict())

    # 0.32.2: the rules are set on the Data quality page's Rules tab too, not
    # only by asking. Setting one is an operator's (required_role: a write);
    # a dry run says how many points the group has before anything is saved.
    @app.get("/api/quality/rules/groups")
    def quality_rule_groups_get():
        return run(lambda c: quality_rules_ops.rule_groups(c).to_dict())

    @app.post("/api/quality/rules")
    def quality_rules_post(body: QualityRuleIn, request: Request):
        if body.remove:
            return run(
                lambda c: quality_rules_ops.remove_quality_rule(
                    c, body.check, body.group, unit=body.unit, commit=body.commit
                ).to_dict()
            )
        return run(
            lambda c: quality_rules_ops.set_quality_rule(
                c,
                body.check,
                body.group,
                off=body.off,
                low=body.low,
                high=body.high,
                size=body.size,
                hours=body.hours,
                zero_ok=body.zero_ok,
                intervals=body.intervals,
                unit=body.unit,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    # 0.33.0: automatic cleaning. Which points are critical, and the switches
    # that let Plenum commit its own suggested fill on a small finding. Both
    # are an operator's to change (required_role: a write), dry unless commit.
    @app.get("/api/quality/critical")
    def quality_critical_get():
        return run(lambda c: quality_auto_ops.critical(c).to_dict())

    @app.post("/api/quality/critical")
    def quality_critical_post(body: QualityCriticalIn, request: Request):
        return run(
            lambda c: quality_auto_ops.set_critical(
                c,
                group=body.group,
                on=body.on,
                point=body.point,
                critical=body.critical,
                remove=body.remove,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.get("/api/quality/auto")
    def quality_auto_get(count: bool = True):
        return run(lambda c: quality_auto_ops.auto(c, count=count).to_dict())

    @app.post("/api/quality/auto")
    def quality_auto_post(body: QualityAutoIn, request: Request):
        return run(
            lambda c: quality_auto_ops.set_auto(
                c,
                on=body.on,
                missing=body.missing,
                spike=body.spike,
                range=body.range,
                counter=body.counter,
                established_days=body.established_days,
                long_days=body.long_days,
                short_minutes=body.short_minutes,
                long_minutes=body.long_minutes,
                per_day=body.per_day,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.get("/api/quality/health")
    def quality_health_get(building: str | None = None):
        return run(lambda c: quality_ops.device_health(c, building).to_dict())

    @app.get("/api/quality/series")
    def quality_series_get(point: str, start: str, end: str):
        return run(lambda c: quality_ops.series(c, point, start, end).to_dict())

    # Trends (0.22.0): points over time, read from the store; nothing is written
    @app.get("/api/trends")
    def trends_get(
        points: str, start: str, end: str, interval: str = "auto", tz: str | None = None
    ):
        ids = [p for p in points.split(",") if p]
        return run(lambda c: ops.trend(c, ids, start, end, interval, tz).to_dict())

    @app.get("/api/trends/points")
    def trends_points_get(under: str | None = None):
        return run(lambda c: ops.trend_points(c, under).to_dict())

    @app.post("/api/quality/check")
    def quality_check_post(body: QualityCheckIn):
        return run(
            lambda c: quality_ops.check_range(
                c, body.building, body.start, body.end, point=body.point, commit=body.commit
            ).to_dict()
        )

    # Point data (0.19.0): the switch. Starting publishes the building's points
    # and from then on its samples are copied by `plenum publish stream`.
    @app.post("/api/publish/stream")
    def publish_stream_post(body: StreamIn, request: Request):
        def switch(c):
            if body.on:
                return stream_ops.start_streaming(
                    c, body.building, by=_who(request), commit=body.commit
                ).to_dict()
            return stream_ops.stop_streaming(
                c, body.building, by=_who(request), commit=body.commit
            ).to_dict()

        return run(switch)

    # Start streaming all (0.42.1): every building that can start and is not
    # streaming, as one confirm; the dry run lists them and the ones left out.
    @app.post("/api/publish/stream-all")
    def publish_stream_all_post(body: CommitIn, request: Request):
        return run(
            lambda c: stream_ops.start_streaming_all(
                c, by=_who(request), commit=body.commit
            ).to_dict()
        )

    # History import (0.29.0; docs/publish.md): past samples wait in a landing
    # table in the store and a person copies them into point data, a month at
    # a time. Reading is anyone's; the rest is an operator's.
    @app.get("/api/history")
    def history_status(building: str | None = None):
        return run(lambda c: ops.history_status(c, building).to_dict())

    @app.get("/api/history/template")
    def history_template():
        return ops.history_file_template()

    @app.post("/api/history/load")
    def history_load(body: HistoryLoadIn, request: Request):
        return run(
            lambda c: ops.load_history(c, body.file, by=_who(request), commit=body.commit).to_dict()
        )

    @app.post("/api/history/{building}/copy")
    def history_copy(building: str, body: HistoryCopyIn, request: Request):
        return run(
            lambda c: ops.copy_history(
                c,
                building,
                month=body.month,
                again=body.again,
                by=_who(request),
                commit=body.commit,
            ).to_dict()
        )

    @app.post("/api/history/{building}/clear")
    def history_clear(building: str, body: CommitIn, request: Request):
        return run(
            lambda c: ops.clear_history(c, building, by=_who(request), commit=body.commit).to_dict()
        )

    @app.post("/api/points/{point}/history/start")
    def point_history_start(point: str, body: HistoryStartIn, request: Request):
        return run(
            lambda c: ops.set_history_start(
                c, point, body.since, by=_who(request), commit=body.commit
            ).to_dict()
        )

    @app.post("/api/points/{point}/history/remove")
    def point_history_remove(point: str, body: CommitIn, request: Request):
        return run(
            lambda c: ops.remove_history(c, point, by=_who(request), commit=body.commit).to_dict()
        )

    @app.get("/api/settings/publish")
    def settings_publish():
        return run(lambda c: publish_ops.store_settings(c).to_dict())

    @app.put("/api/settings/publish")
    def settings_publish_put(body: PublishStoreIn, request: Request):
        return run(
            lambda c: publish_ops.set_store_settings(
                c,
                body.host,
                body.username,
                port=body.port,
                database=body.database,
                secure=body.secure,
                password=body.password,
                actor=_who(request),
                sample_days=body.sample_days,
            ).to_dict()
        )

    @app.post("/api/settings/publish/test")
    def settings_publish_test(request: Request):
        def check(c):
            r = publish_ops.test_store(c, actor=_who(request))
            return {
                "ok": r.ok,
                "version": r.version,
                "database": r.database,
                "problems": r.problems,
            }

        return run(check)

    # --- settings: whether an MCP client may build (in the database) ------------

    @app.get("/api/settings/mcp")
    def settings_mcp():
        with db() as c:
            return {"allow_builds": ops.mcp_builds_allowed(c)}

    @app.put("/api/settings/mcp")
    def settings_mcp_put(body: dict[str, bool]):
        with db() as c:
            ops.set_mcp_builds(c, bool(body.get("allow_builds")))
            return {"allow_builds": ops.mcp_builds_allowed(c)}

    # --- settings: the agent's connection, from the screen ---------------------

    @app.get("/api/settings/agent")
    def settings_agent():
        return {
            "fields": app_settings.describe(),
            "config": agent_config().public(),
            "providers": provider_choices(),
        }

    @app.put("/api/settings/agent")
    def settings_agent_put(body: dict[str, str | None]):
        try:
            fields = app_settings.update(body)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        if agent is None:
            state["agent"] = None  # rebuilt from the new settings on next use
        if ask_agent is None:
            state["ask"] = None
        return {
            "fields": fields,
            "config": agent_config().public(),
            "providers": provider_choices(),
        }

    @app.post("/api/settings/agent/test")
    def settings_agent_test():
        return test_connection()

    @app.post("/api/agent/recommend-roles")
    def agent_recommend_roles(body: RecommendIn):
        """The agent's pick for each unclassified column, to pre-fill the
        onboarding table. Recommendations only: nothing is proposed or decided."""
        with db() as conn:
            vocab = ops.vocabulary(conn)
        ag = state["agent"]
        return recommend_roles(
            body.file,
            body.columns,
            vocab.column_roles,
            cfg=ag.cfg if ag else None,
            client=ag.client if ag else None,
        )

    @app.post("/api/agent/chat")
    async def agent_chat(body: ChatIn, request: Request):
        if state["agent"] is None:
            cfg = agent_config()
            if not cfg.configured:
                raise HTTPException(status_code=400, detail=f"agent not configured: {cfg.reason}")
            state["agent"] = Agent(cfg=cfg, database_url=database_url, file_root=upload_dir())
        ag = state["agent"]
        conv = conversations.take(body.conversation_id, _who(request))

        async def events():
            yield f"data: {json.dumps({'type': 'conversation', 'id': conv.id})}\n\n"
            try:
                text = body.message
                if body.files:
                    text = "".join(f"[file: {f}]\n" for f in body.files) + text
                if body.context:
                    ctx = ", ".join(f"{k}: {v}" for k, v in body.context.items() if v)
                    if ctx:
                        text = f"[The operator is looking at — {ctx}]\n{text}"
                async for ev in ag.turn(
                    conv, text, allow_commit=body.allow_commit, actor=_who(request)
                ):
                    yield f"data: {json.dumps(ev)}\n\n"
            except Exception as exc:  # the model call or the gateway failed
                err = {"type": "error", "text": agent_error_text(exc)}
                yield f"data: {json.dumps(err)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    # --- Ask: questions answered from the data foundation (0.46.0) --------------

    @app.get("/api/ask/status")
    def ask_status():
        """What the Ask page needs before a question: is a model connected,
        is the store set up, and the questions it offers to start with."""
        ag = state["ask"]
        cfg = ag.cfg if ag is not None else agent_config()
        with db() as conn:
            store = publish_ops.store_settings(conn)
        return {
            "model": cfg.public(),
            "store": {"configured": store.configured, "database": store.database},
            "samples": list(ask_ops.SAMPLE_QUESTIONS),
            "limits": vars(ask_ops.limits()),
        }

    @app.post("/api/ask/chat")
    async def ask_chat(body: AskIn, request: Request):
        if state["ask"] is None:
            cfg = agent_config()
            if not cfg.configured:
                raise HTTPException(status_code=400, detail=f"no model is connected: {cfg.reason}")
            state["ask"] = AskAgent(cfg=cfg, database_url=database_url)
        ag = state["ask"]
        message = body.message.strip()[: ask_ops.MAX_SQL]
        if not message:
            raise HTTPException(status_code=400, detail="ask a question")
        conv = asked.take(body.conversation_id, _who(request))

        def keep() -> None:
            with db() as conn:
                ask_ops.record(conn, "question", message)

        await run_in_threadpool(keep)

        async def events():
            yield f"data: {json.dumps({'type': 'conversation', 'id': conv.id})}\n\n"
            try:
                async for ev in ag.turn(conv, message, actor=_who(request)):
                    yield f"data: {json.dumps(ev, default=str)}\n\n"
            except Exception as exc:  # the model call or the gateway failed
                err = {"type": "error", "text": agent_error_text(exc)}
                yield f"data: {json.dumps(err)}\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    # --- the app ---------------------------------------------------------------

    dist = resources.files("plenum") / "ui_dist"
    if dist.is_dir():
        app.mount("/assets", StaticFiles(directory=str(dist / "assets")), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            target = dist / path
            if path and target.is_file():
                return FileResponse(str(target))
            return FileResponse(str(dist / "index.html"))

    else:

        @app.get("/", include_in_schema=False)
        def no_ui():
            return {
                "plenum": __version__,
                "api": "/api/docs",
                "ui": "not built: run `npm run build` in ui/ (see ui/README.md)",
            }

    # Added last, so it is outermost: /mcp never reaches the session
    # middleware or the routes above — its own gate signs the caller in.
    app.add_middleware(_McpRoute, mcp={MCP_PATH: mcp_app, LITE_PATH: lite_app})
    return app


class _McpRoute:
    """ASGI: hand /mcp and /mcp/lite to their MCP apps (`mcp`, by path);
    everything else is the web app's."""

    def __init__(self, app: Any, mcp: dict[str, Any]) -> None:
        self.app = app
        self.mcp = mcp

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path", "").rstrip("/") if scope["type"] == "http" else None
        if path in self.mcp:
            await self.mcp[path]({**scope, "path": path, "raw_path": path.encode()}, receive, send)
            return
        await self.app(scope, receive, send)


def serve(database_url: str | None = None, host: str = "127.0.0.1", port: int = 8420) -> None:
    import uvicorn

    uvicorn.run(build_app(database_url), host=host, port=port, log_level="info")
