"""Acquisition: nodes, connections, learned points, and the binding
of learned points into the model as equipment and points.

The shape is the one BAS operators already know (decisions 2026-11-06): one page where
every connection is made, whatever the protocol, then a builder where a
learned point is dragged onto an equipment. Here that is three layers:

    connection        how we reach a device (owned by Plenum, pushed to VOLTTRON)
    connection_point  what the device exposes (a "learn", connector-side only)
    point             what we modeled from it (an entity, bound by the operator)

Nothing here talks to a controller. Learning a device's points is a
connector's job (`plenum.connectors.*`); this module stores what it found
and lets the operator bind it. Like edits, every write is a dry run unless
`commit=True`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from plenum.connectors import bacnet_address
from plenum.connectors.base import DiscoveredPoint
from plenum.ops import jobs
from plenum.ops.edit import _log, _resolve
from plenum.ops.results import Result, RunResult, Sample
from plenum.ops.units import resolve as resolve_unit

VOLTTRON_SOURCE_PREFIX = "volttron:"

# --- results ----------------------------------------------------------------


@dataclass
class Node:
    id: str
    code: str
    label: str
    host: str | None
    connections: int
    enabled: int
    bound_points: int
    last_sample_at: datetime | None
    samples_24h: int | None  # None when the caller did not ask for the count
    sampling: bool = False  # a sample arrived in the last 24 hours
    # the node's own fetch of its driver configs (0.18.0, ops/node_sync.py):
    # never (it has not asked) | current | behind (it has not applied the
    # latest yet) | error (its last apply failed; config_error says why)
    config: str = "never"
    config_applied_at: datetime | None = None
    config_checked_at: datetime | None = None
    config_error: str | None = None


@dataclass
class NodesResult(Result):
    nodes: list[Node] = field(default_factory=list)


@dataclass
class Connection:
    id: str
    node: str
    kind: str
    label: str
    group: str | None
    address: str
    device_instance: int | None
    device_path: str
    tuning_id: str
    tuning: str
    interval_s: int
    use_cov: bool
    enabled: bool
    equipment_id: str | None
    vendor: str | None
    model: str | None
    learned_points: int
    bound_points: int
    learned_at: datetime | None
    pushed_at: datetime | None
    last_sample_at: datetime | None
    route_unknown: bool = False  # a routed BACnet device whose router host is not set yet
    credential: str | None = None  # the login it uses, by name (never the secret)
    status: str = "unknown"  # unknown | ok | fail | disabled (see device_status)
    status_detail: str | None = None  # why
    status_at: datetime | None = None  # when the evidence is from


@dataclass
class ConnectionsResult(Result):
    connections: list[Connection] = field(default_factory=list)


# BACnet object types by their usual short names. The key is the type with its
# case and hyphens taken out, so `analog-input` (BACnet learn) and
# `analogInput` (Distech REST) are one entry.
_OBJECT_SHORT = {
    "analoginput": "AI",
    "analogoutput": "AO",
    "analogvalue": "AV",
    "binaryinput": "BI",
    "binaryoutput": "BO",
    "binaryvalue": "BV",
    "multistateinput": "MSI",
    "multistateoutput": "MSO",
    "multistatevalue": "MSV",
    "integervalue": "IV",
    "positiveintegervalue": "PIV",
    "largeanalogvalue": "LAV",
    "characterstringvalue": "CSV",
    "accumulator": "ACC",
    "pulseconverter": "PC",
    "loop": "LP",
    "schedule": "SCH",
    "calendar": "CAL",
    "trendlog": "TL",
    "notificationclass": "NC",
    "device": "DEV",
}
_MODBUS_TABLE_SHORT = {
    "holding_register": "HR",
    "input_register": "IR",
    "coil": "C",
    "discrete_input": "DI",
}


def object_tag(kind: str | None, external_id: str | None, modbus: Any = None) -> str | None:
    """A device point's object in the short form people say: `AV1`, `BI3`,
    `MSV2`; for Modbus the table and address, `HR100`. None when the point's
    identifier is not an object type and instance (the name is then all there
    is), so nothing is made up for it."""
    if kind == "modbus":
        if not isinstance(modbus, dict) or "address" not in modbus:
            return None
        table = _MODBUS_TABLE_SHORT.get(str(modbus.get("table", "holding_register")))
        return f"{table}{modbus['address']}" if table else None
    type_, sep, instance = (external_id or "").partition(",")
    instance = instance.strip()
    if not sep or not instance.isdigit():
        return None
    short = _OBJECT_SHORT.get(re.sub(r"[^a-z]", "", type_.lower()))
    return f"{short}{int(instance)}" if short else None


def point_sampling(
    bound: bool,
    enabled: bool | None,
    interval_s: int | None,
    last_ts: datetime | None,
    now: datetime,
    synced: bool = False,
) -> tuple[str, str]:
    """Whether one model point is being sampled -> (state, in words). The rule
    is the device's (`device_status`): a sample within the last few poll
    intervals is sampling.

    synced    it is a sync source's point (0.30.8): nothing is polled, and
              its samples carry the source's times, which may run days
              behind (utility interval data does). It is not judged by the
              age of its newest sample; whether the source is still sending
              is the source's status, on Data sources.
    unbound   it is read from no device.
    disabled  its device is switched off in Plenum.
    never     bound, and no sample has arrived.
    ok        sampled within the last few poll intervals.
    stale     it has samples, and none lately."""
    if not bound:
        return "unbound", "not bound to a device"
    if synced:
        if enabled is False:
            return "disabled", "its site is switched off in Plenum: its samples are not taken"
        if last_ts is None:
            return "synced", "sent by its source; no samples yet"
        age = max((now - last_ts).total_seconds(), 0.0)
        return "synced", f"sent by its source; newest sample {_span(age)} ago"
    every = f"every {interval_s} s" if interval_s else "at its device's interval"
    if last_ts is None:
        if enabled is False:
            return "disabled", "its device is disabled in Plenum; no samples"
        return "never", f"no samples yet (polled {every})"
    age = max((now - last_ts).total_seconds(), 0.0)
    if enabled is False:
        return "disabled", f"its device is disabled in Plenum; last sample {_span(age)} ago"
    if age <= STALE_AFTER_INTERVALS * max(interval_s or 60, 1):
        return "ok", f"sampling, {every}"
    return "stale", f"not sampling: last sample {_span(age)} ago (polled {every})"


@dataclass
class LearnedPoint:
    id: str
    external_id: str
    name: str
    kind: str | None
    unit: str | None
    writable: bool
    description: str | None
    bound_to: str | None  # point entity id, when bound
    missing: bool
    unit_raw: str | None = None  # what the source calls its unit; set and `unit` empty = unmapped
    object: str | None = None  # the object on the device, short: AV1, BI3; a Modbus register: HR100


@dataclass
class LearnedPointsResult(Result):
    connection: str = ""
    points: list[LearnedPoint] = field(default_factory=list)


@dataclass
class WriteResult(Result):
    """A single write: node, tuning or connection created or changed."""

    action: str = ""
    committed: bool = False
    id: str | None = None
    before: dict[str, Any] | None = None  # set by removals
    after: dict[str, Any] | None = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class ImportConnectionsResult(RunResult):
    node: str = ""
    created: int = 0
    updated: int = 0
    # routed devices with no router: not in their address and not in `routers`
    route_unknown: int = 0
    networks_seen: dict[int, int] = field(default_factory=dict)  # dnet -> devices
    skipped: list[str] = field(default_factory=list)
    no_credential: int = 0  # Distech controllers imported without a credential


@dataclass
class LearnResult(Result):
    connection: str = ""
    committed: bool = False
    created: int = 0
    updated: int = 0
    missing: int = 0
    unmapped_units: list[str] = field(default_factory=list)  # spellings Plenum has no unit for
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class BindResult(Result):
    action: str = ""
    committed: bool = False
    target: Sample | None = None  # the equipment or location bound to
    points: list[Sample] = field(default_factory=list)  # the model points made or removed
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- helpers ----------------------------------------------------------------


def _finish(conn: psycopg.Connection, result: Any, commit: bool) -> Any:
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
        result.committed = False
    return result


def _node(cur: psycopg.Cursor, ref: str) -> tuple[str, str]:
    """A node by id or code -> (id, code)."""
    cur.execute(
        "select id::text, code from acquisition_node where id::text = %(s)s or code = %(s)s",
        {"s": ref},
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"no node matches {ref!r}")
    return row


def _connection(cur: psycopg.Cursor, ref: str, node_id: str | None = None) -> tuple[str, str, str]:
    """A connection by id, device path or label -> (id, label, node_id)."""
    cur.execute(
        """
        select id::text, label, node_id::text from connection
        where (id::text = %(s)s or device_path = %(s)s or label = %(s)s)
          and (%(node)s::uuid is null or node_id = %(node)s::uuid)
        order by label
        """,
        {"s": ref, "node": node_id},
    )
    rows = cur.fetchall()
    if not rows:
        raise ValueError(f"no connection matches {ref!r}")
    if len(rows) > 1:
        exact = [r for r in rows if r[0] == ref]
        if len(exact) == 1:
            return exact[0]
        raise ValueError(f"{ref!r} matches {len(rows)} connections; use the id or device path")
    return rows[0]


def _entity(cur: psycopg.Cursor, ref: str, kind: str) -> tuple[str, str, str]:
    """An equipment or point by id or exact name -> (id, name, curie)."""
    cur.execute(
        """
        select e.id::text, e.name, b.curie
        from entity e join brick_class b on b.iri = e.brick_class
        where e.kind = %(kind)s and e.origin <> 'operator-removed'
          and (e.id::text = %(s)s or e.name = %(s)s)
        order by e.name
        """,
        {"s": ref, "kind": kind},
    )
    rows = cur.fetchall()
    if not rows:
        raise ValueError(f"no {kind} matches {ref!r}")
    if len(rows) > 1:
        exact = [r for r in rows if r[0] == ref]
        if len(exact) == 1:
            return exact[0]
        raise ValueError(f"{ref!r} matches {len(rows)} {kind} entities; use the id")
    return rows[0]


def _class(cur: psycopg.Cursor, name: str, kind: str) -> tuple[str, str]:
    cur.execute("select resolve_brick_class(%s)", (name,))
    iri = cur.fetchone()[0]
    if iri is None:
        raise ValueError(f"unknown brick class: {name}")
    cur.execute("select curie, kind from brick_class where iri = %s", (iri,))
    curie, k = cur.fetchone()
    if k != kind:
        raise ValueError(f"{curie} is a {k} class, not {kind}")
    return iri, curie


_TOPIC_SAFE = re.compile(r"[^A-Za-z0-9_.\-]+")


def point_name(name: str) -> str:
    """A device's point name as a topic segment: no slashes, no whitespace."""
    return _TOPIC_SAFE.sub("_", name.strip()).strip("_") or "point"


def _ensure_source(cur: psycopg.Cursor, code: str, label: str) -> str:
    """The source system a bound point's path is filed under: the node that
    reads its device, or (0.30.0) the sync source that sends it."""
    cur.execute("select kind from acquisition_node where code = %s", (code,))
    row = cur.fetchone()
    sync = bool(row) and row[0] == "sync"
    source = ("sync:" if sync else VOLTTRON_SOURCE_PREFIX) + code
    cur.execute(
        "insert into source_system (code, label, kind) values (%s, %s, 'bms') "
        "on conflict (code) do nothing",
        (source, f"{'Sync source' if sync else 'VOLTTRON node'} {label}"),
    )
    return source


# --- nodes --------------------------------------------------------------------


def register_node(
    conn: psycopg.Connection,
    code: str,
    label: str | None = None,
    host: str | None = None,
    commit: bool = False,
) -> WriteResult:
    """One VOLTTRON instance. Its historian writes into this database, into
    schema `volttron`; `code` names it in provenance (`volttron:<code>`).
    The historian's own connection string stays on the node, never here."""
    code = code.strip().lower()
    result = WriteResult(action="register-node")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", code):
        result.problems.append("code must be lowercase letters, digits and dashes")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        cur.execute("select 1 from acquisition_node where code = %s", (code,))
        if cur.fetchone():
            result.problems.append(f"node {code!r} already exists")
            return _finish(conn, result, commit)
        cur.execute(
            "insert into acquisition_node (code, label, host) values (%s, %s, %s) "
            "returning id::text",
            (code, label or code, host),
        )
        result.id = cur.fetchone()[0]
        source = _ensure_source(cur, code, label or code)
        result.after = {"code": code, "label": label or code, "host": host, "source": source}
    return _finish(conn, result, commit)


def set_node(
    conn: psycopg.Connection,
    code: str,
    label: str | None = None,
    host: str | None = None,
    commit: bool = False,
) -> WriteResult:
    """Change a node's label or host. The host is the address the node's
    BACnet proxy binds, best given as ip/prefix (10.0.0.5/24)."""
    result = WriteResult(action="set-node")
    code = code.strip().lower()
    with conn.cursor() as cur:
        cur.execute("select id::text, label, host from acquisition_node where code = %s", (code,))
        row = cur.fetchone()
        if not row:
            result.problems.append(f"no node {code!r}")
            return _finish(conn, result, commit)
        result.id = row[0]
        result.before = {"label": row[1], "host": row[2]}
        new_label = label if label is not None else row[1]
        new_host = host if host is not None else row[2]
        if host is not None and host.strip():
            try:
                import ipaddress

                ipaddress.ip_interface(host.strip())
            except ValueError:
                result.problems.append(f"host must be an IP or ip/prefix, not {host!r}")
                return _finish(conn, result, commit)
        cur.execute(
            "update acquisition_node set label = %s, host = %s where id = %s",
            (new_label, new_host.strip() if new_host else None, row[0]),
        )
        result.after = {"label": new_label, "host": new_host}
    return _finish(conn, result, commit)


def nodes(conn: psycopg.Connection, count: bool = True) -> NodesResult:
    """The nodes that read devices (a sync source is not one: `ops.sync`).
    `count=False` leaves `samples_24h` out: it counts a day of
    samples, which a caller that only asks whether a node is sampling
    (`sampling`, from its newest sample) does not need (Home, 0.28.2)."""
    with conn.cursor() as cur:
        cur.execute(
            "select id::text, code, label, host, connections, enabled, bound_points, "
            "last_sample_at, case when %s then samples_24h end, "
            "coalesce(last_sample_at >= now() - interval '24 hours', false) "
            "from node_status where id in "
            "(select id from acquisition_node where kind = 'volttron') order by code",
            (count,),
        )
        out = NodesResult(nodes=[Node(*row) for row in cur.fetchall()])
        cur.execute(
            "select id::text, config_revision, config_applied_at, config_checked_at, "
            "config_error from acquisition_node"
        )
        sync = {row[0]: row[1:] for row in cur.fetchall()}
    conn.rollback()
    from plenum.ops.node_sync import wanted_revision

    for n in out.nodes:
        revision, n.config_applied_at, n.config_checked_at, n.config_error = sync[n.id]
        if n.config_checked_at is None:
            continue  # no sync service has asked: configs reach this node by hand, or not yet
        if n.config_error:
            n.config = "error"
        elif revision == wanted_revision(conn, n.id):
            n.config = "current"
        else:
            n.config = "behind"
    return out


# --- tuning profiles ----------------------------------------------------------


@dataclass
class TuningProfile:
    id: str
    kind: str
    name: str
    interval_s: int
    use_cov: bool
    config: dict[str, Any]
    connections: int


@dataclass
class TuningResult(Result):
    profiles: list[TuningProfile] = field(default_factory=list)


def tuning_profiles(conn: psycopg.Connection, kind: str | None = None) -> TuningResult:
    with conn.cursor() as cur:
        cur.execute(
            """
            select t.id::text, t.kind, t.name, t.interval_s, t.use_cov, t.config,
                   (select count(*) from connection c where c.tuning_id = t.id)
            from tuning_profile t
            where %(kind)s::text is null or t.kind = %(kind)s
            order by t.kind, t.interval_s, t.name
            """,
            {"kind": kind},
        )
        out = TuningResult(profiles=[TuningProfile(*r) for r in cur.fetchall()])
    conn.rollback()
    return out


def _tuning(cur: psycopg.Cursor, ref: str, kind: str | None = None) -> str:
    cur.execute(
        "select id::text from tuning_profile where (id::text = %(s)s or name = %(s)s) "
        "and (%(kind)s::text is null or kind = %(kind)s)",
        {"s": ref, "kind": kind},
    )
    rows = cur.fetchall()
    if len(rows) != 1:
        raise ValueError(
            f"{ref!r} matches {len(rows)} tuning profiles" + (f" for {kind}" if kind else "")
        )
    return rows[0][0]


def _inert(kind: str, config: dict[str, Any] | None) -> str | None:
    """Why `config` is refused: it carries a setting the driver ignores."""
    from plenum.connectors.volttron import INERT_DRIVER_SETTINGS

    found = [k for k in INERT_DRIVER_SETTINGS.get(kind, ()) if k in (config or {})]
    if not found:
        return None
    return (
        f"{', '.join(found)}: the {kind} driver does nothing with this setting "
        "(it always reads in batches), so a profile cannot carry it"
    )


def add_tuning(
    conn: psycopg.Connection,
    kind: str,
    name: str,
    interval_s: int,
    use_cov: bool = False,
    config: dict[str, Any] | None = None,
    commit: bool = False,
) -> WriteResult:
    """A named tuning for one source kind: how often, and the kind's knobs."""
    result = WriteResult(action="add-tuning")
    if why := _inert(kind, config):
        result.problems.append(why)
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            cur.execute(
                "insert into tuning_profile (kind, name, interval_s, use_cov, config) "
                "values (%s, %s, %s, %s, %s::jsonb) returning id::text",
                (kind, name.strip(), interval_s, use_cov, json.dumps(config or {})),
            )
        except psycopg.errors.CheckViolation:
            conn.rollback()
            result.problems.append(f"unknown kind {kind!r} or interval <= 0")
            return _finish(conn, result, commit)
        except psycopg.errors.UniqueViolation:
            conn.rollback()
            result.problems.append(f"a {kind} tuning named {name!r} exists")
            return _finish(conn, result, commit)
        result.id = cur.fetchone()[0]
        result.after = {"kind": kind, "name": name, "interval_s": interval_s, "use_cov": use_cov}
    return _finish(conn, result, commit)


def set_tuning(
    conn: psycopg.Connection,
    profile: str,
    name: str | None = None,
    interval_s: int | None = None,
    use_cov: bool | None = None,
    config: dict[str, Any] | None = None,
    commit: bool = False,
) -> WriteResult:
    """Change a profile; every connection on it follows."""
    result = WriteResult(action="set-tuning")
    with conn.cursor() as cur:
        try:
            result.id = _tuning(cur, profile)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        if interval_s is not None and interval_s <= 0:
            result.problems.append("interval_s must be positive")
            return _finish(conn, result, commit)
        cur.execute("select kind from tuning_profile where id = %s", (result.id,))
        if why := _inert(cur.fetchone()[0], config):
            result.problems.append(why)
            return _finish(conn, result, commit)
        cur.execute(
            """
            update tuning_profile set
                name = coalesce(%s, name), interval_s = coalesce(%s, interval_s),
                use_cov = coalesce(%s, use_cov), config = coalesce(%s::jsonb, config)
            where id = %s returning kind, name, interval_s, use_cov, config
            """,
            (
                name,
                interval_s,
                use_cov,
                json.dumps(config) if config is not None else None,
                result.id,
            ),
        )
        k, n, i, c, cfg = cur.fetchone()
        result.after = {"kind": k, "name": n, "interval_s": i, "use_cov": c, "config": cfg}
    return _finish(conn, result, commit)


def remove_tuning(conn: psycopg.Connection, profile: str, commit: bool = False) -> WriteResult:
    """Only when nothing uses it."""
    result = WriteResult(action="remove-tuning")
    with conn.cursor() as cur:
        try:
            result.id = _tuning(cur, profile)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        cur.execute("select count(*) from connection where tuning_id = %s", (result.id,))
        n = cur.fetchone()[0]
        if n:
            result.problems.append(f"{n} connection(s) use it; move them first")
            return _finish(conn, result, commit)
        cur.execute("delete from tuning_profile where id = %s", (result.id,))
    return _finish(conn, result, commit)


def assign_tuning(
    conn: psycopg.Connection, connections: list[str], profile: str, commit: bool = False
) -> WriteResult:
    """Put many connections on one profile (the bulk select on the page)."""
    result = WriteResult(action="assign-tuning")
    with conn.cursor() as cur:
        ids = [_connection(cur, c)[0] for c in connections]
        cur.execute("select distinct kind from connection where id = any(%s::uuid[])", (ids,))
        kinds = [r[0] for r in cur.fetchall()]
        if len(kinds) != 1:
            result.problems.append("the connections must all be of one kind")
            return _finish(conn, result, commit)
        try:
            tid = _tuning(cur, profile, kinds[0])
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        cur.execute("update connection set tuning_id = %s where id = any(%s::uuid[])", (tid, ids))
        result.id = tid
        result.after = {"assigned": cur.rowcount, "tuning_id": tid}
    return _finish(conn, result, commit)


def _default_tuning(cur: psycopg.Cursor, kind: str) -> str:
    cur.execute(
        "select id::text from tuning_profile where kind = %s order by (name = '1 min') desc, "
        "interval_s limit 1",
        (kind,),
    )
    row = cur.fetchone()
    if row is None:  # a kind added after 0013 without a seed
        cur.execute(
            "insert into tuning_profile (kind, name, interval_s) values (%s, '1 min', 60) "
            "returning id::text",
            (kind,),
        )
        row = cur.fetchone()
    return row[0]


# --- connections ------------------------------------------------------------


def _distech_address(address: str, result: WriteResult) -> str | None:
    """A controller's REST address, normalized to scheme://host[:port]."""
    from plenum.connectors.distech_learn import Target

    try:
        return Target.parse(address).url
    except ValueError as exc:
        result.problems.append(str(exc))
        return None


def _modbus_address(address: str, result: WriteResult) -> str | None:
    """'10.0.0.20', '10.0.0.20:502/3' ... -> modbus://host:port/unit, or None with a problem."""
    from plenum.connectors.modbus import Target

    try:
        return Target.parse(address).uri()
    except ValueError as exc:
        result.problems.append(str(exc))
        return None


def add_connection(
    conn: psycopg.Connection,
    node: str,
    kind: str,
    label: str,
    address: str,
    device_path: str,
    device_instance: int | None = None,
    group: str | None = None,
    tuning: str | None = None,
    vendor: str | None = None,
    model: str | None = None,
    commit: bool = False,
) -> WriteResult:
    """One device, as the acquisition layer reaches it. A BACnet address is
    the URI `bacnet://host/instance[?dnet=N&dadr=HEX]` (host 'unknown' for a
    routed device whose router is not known yet); `device_instance` is read
    from it. A Modbus address is `modbus://host[:port]/unit`: the device, or
    the gateway in front of it with the device's unit id. `tuning` names a
    profile of its kind; the kind's "1 min" when not given. `device_path` is the
    VOLTTRON device topic below `devices/` (campus/building/device) and must
    be unique across every node, since all nodes share one historian."""
    result = WriteResult(action="add-connection")
    if kind == "sync":
        result.problems.append(
            "a sync source's groups of points are made when it sends its point list: "
            "add the source, and give its token to the sender"
        )
        return _finish(conn, result, commit)
    device_path = device_path.strip("/ ")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+(/[A-Za-z0-9_.\-]+)*", device_path):
        result.problems.append("device_path must be segments of letters, digits, _ . - joined by /")
        return _finish(conn, result, commit)
    if kind == "bacnet":
        try:
            addr = bacnet_address.parse(address, device_instance)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        address, device_instance = addr.uri(), addr.instance
    elif kind == "distech-rest":
        address = _distech_address(address, result)
        if address is None:
            return _finish(conn, result, commit)
    elif kind == "modbus":
        address = _modbus_address(address, result)
        if address is None:
            return _finish(conn, result, commit)
    with conn.cursor() as cur:
        node_id, _ = _node(cur, node)
        cur.execute("select kind from acquisition_node where id = %s", (node_id,))
        if cur.fetchone()[0] != "volttron":
            result.problems.append(f"{node} is a sync source: it reads no devices")
            return _finish(conn, result, commit)
        try:
            tuning_id = _tuning(cur, tuning, kind) if tuning else _default_tuning(cur, kind)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        try:
            cur.execute(
                """
                insert into connection (node_id, kind, label, "group", address,
                    device_instance, device_path, tuning_id, vendor, model)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id::text
                """,
                (
                    node_id,
                    kind,
                    label,
                    group,
                    address,
                    device_instance,
                    device_path,
                    tuning_id,
                    vendor,
                    model,
                ),
            )
        except psycopg.errors.CheckViolation:
            conn.rollback()
            result.problems.append(f"unknown connection kind {kind!r}")
            return _finish(conn, result, commit)
        except psycopg.errors.UniqueViolation as exc:
            conn.rollback()
            result.problems.append(
                "a connection with this label, address or device path exists: "
                f"{exc.diag.constraint_name}"
            )
            return _finish(conn, result, commit)
        result.id = cur.fetchone()[0]
        result.after = {
            "kind": kind,
            "label": label,
            "address": address,
            "device_instance": device_instance,
            "device_path": device_path,
            "tuning_id": tuning_id,
        }
    return _finish(conn, result, commit)


def set_connection(
    conn: psycopg.Connection,
    connection: str,
    tuning: str | None = None,
    enabled: bool | None = None,
    group: str | None = None,
    label: str | None = None,
    address: str | None = None,
    device_instance: int | None = None,
    vendor: str | None = None,
    model: str | None = None,
    notes: str | None = None,
    credential: str | None = None,
    commit: bool = False,
) -> WriteResult:
    """Everything the device popup can change. The device path is not here:
    it is the topic history is filed under. A BACnet address is validated
    as the bacnet:// URI and the instance follows it. `credential` names the
    login the device uses (`secret://plenum/<name>` or the bare name); an
    empty string detaches it. The secret itself is never here."""
    result = WriteResult(action="set-connection")
    with conn.cursor() as cur:
        cid, _, node_id = _connection(cur, connection)
        result.id = cid
        cur.execute("select kind, device_instance from connection where id = %s", (cid,))
        kind, current_instance = cur.fetchone()
        if kind == "distech-rest" and address is not None:
            address = _distech_address(address, result)
            if address is None:
                return _finish(conn, result, commit)
        if kind == "modbus" and address is not None:
            address = _modbus_address(address, result)
            if address is None:
                return _finish(conn, result, commit)
        if kind == "bacnet" and address is not None:
            try:
                addr = bacnet_address.parse(address, device_instance or current_instance)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
            address, device_instance = addr.uri(), addr.instance
        tuning_id = None
        if tuning is not None:
            try:
                tuning_id = _tuning(cur, tuning, kind)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
        if credential is not None:
            from plenum.ops.credentials import parse_ref

            if credential.strip() == "":
                cur.execute("update connection set credential_id = null where id = %s", (cid,))
                result.after["credential"] = None
            else:
                try:
                    name = parse_ref(credential)
                except ValueError as exc:
                    result.problems.append(str(exc))
                    return _finish(conn, result, commit)
                cur.execute("select id, source_kind from credential where name = %s", (name,))
                row = cur.fetchone()
                if row is None:
                    result.problems.append(
                        f"no credential {name!r} (Data sources › Credentials holds them)"
                    )
                    return _finish(conn, result, commit)
                if row[1] != kind:
                    result.problems.append(
                        f"credential {name!r} is a {row[1]} credential; this is a {kind} device"
                    )
                    return _finish(conn, result, commit)
                cur.execute("update connection set credential_id = %s where id = %s", (row[0], cid))
                result.after["credential"] = name
        try:
            cur.execute(
                """
                update connection set
                    tuning_id = coalesce(%s::uuid, tuning_id),
                    enabled = coalesce(%s, enabled),
                    "group" = coalesce(%s, "group"),
                    label = coalesce(%s, label),
                    address = coalesce(%s, address),
                    device_instance = coalesce(%s, device_instance),
                    vendor = coalesce(%s, vendor),
                    model = coalesce(%s, model),
                    notes = coalesce(%s, notes)
                where id = %s
                returning tuning_id::text, enabled, "group", label, address, device_instance
                """,
                (
                    tuning_id,
                    enabled,
                    group,
                    label,
                    address,
                    device_instance,
                    vendor,
                    model,
                    notes,
                    cid,
                ),
            )
        except psycopg.errors.UniqueViolation as exc:
            conn.rollback()
            result.problems.append(
                f"another connection has that label or address: {exc.diag.constraint_name}"
            )
            return _finish(conn, result, commit)
        t, e, g, lb, ad, di = cur.fetchone()
        result.after = {
            **(result.after or {}),
            "tuning_id": t,
            "enabled": e,
            "group": g,
            "label": lb,
            "address": ad,
            "device_instance": di,
        }
    return _finish(conn, result, commit)


def remove_connection(
    conn: psycopg.Connection, connection: str, commit: bool = False
) -> WriteResult:
    """Delete a device and its learned points. Bound points stay in the
    model (they lose their link to the source and stop sampling); history
    already in the historian is untouched."""
    result = WriteResult(action="remove-connection")
    with conn.cursor() as cur:
        cid, label, _ = _connection(cur, connection)
        result.id = cid
        cur.execute(
            """
            select c.device_path,
                   (select count(*) from connection_point cp where cp.connection_id = c.id),
                   (select count(*) from point p
                      join connection_point cp on cp.id = p.connection_point_id
                     where cp.connection_id = c.id)
            from connection c where c.id = %s
            """,
            (cid,),
        )
        device_path, learned, bound = cur.fetchone()
        result.before = {
            "label": label,
            "device_path": device_path,
            "learned_points": learned,
            "bound_points": bound,
        }
        cur.execute("delete from connection where id = %s", (cid,))
        result.after = None
        if bound:
            result.notes.append(
                f"{bound} bound point(s) keep their place in the model but no longer sample"
            )
    return _finish(conn, result, commit)


def connections(
    conn: psycopg.Connection, node: str | None = None, group: str | None = None
) -> ConnectionsResult:
    with conn.cursor() as cur:
        node_id = _node(cur, node)[0] if node else None
        cur.execute(
            """
            select cs.id::text, a.code, cs.kind, cs.label, cs."group", cs.address,
                   cs.device_instance, cs.device_path, cs.tuning_id::text, cs.tuning,
                   cs.interval_s, cs.use_cov, cs.enabled, cs.equipment_id::text, cs.vendor,
                   cs.model, cs.learned_points, cs.bound_points, cs.learned_at,
                   cs.pushed_at, cs.last_sample_at, cs.route_unknown, cr.name,
                   k.check_ok, k.check_detail, k.checked_at, now(), sc.seen_at, sc.sender,
                   hs.node_id is not null, ht.heard_at, ht.connected, ht.last_error,
                   mq.node_id is not null, ms.heard_at, ms.connected, ms.last_error
            from connection_status cs
            join acquisition_node a on a.id = cs.node_id
            join connection k on k.id = cs.id
            left join credential cr on cr.id = k.credential_id
            left join sync_contact sc on sc.node_id = cs.node_id
            left join mqtt_source mq on mq.node_id = cs.node_id
            left join mqtt_status ms on ms.node_id = cs.node_id
            left join haystack_source hs on hs.node_id = cs.node_id
            left join haystack_status ht on ht.node_id = cs.node_id
            where (%(node)s::uuid is null or cs.node_id = %(node)s::uuid)
              and (%(group)s::text is null or cs."group" = %(group)s)
            order by a.code, cs."group" nulls last, cs.label
            """,
            {"node": node_id, "group": group},
        )
        out = ConnectionsResult()
        for row in cur.fetchall():
            *fields, check_ok, check_detail, checked_at, now, seen_at, sender = row[:-8]
            haystack, read_at, signed_in, server_error = row[-8:-4]
            mqtt, heard_at, connected, broker_error = row[-4:]
            c = Connection(*fields)
            if haystack:
                c.status, c.status_detail, c.status_at = haystack_status(
                    c.enabled, c.bound_points, read_at, bool(signed_in), server_error, now
                )
                out.connections.append(c)
                continue
            if mqtt:
                c.status, c.status_detail, c.status_at = mqtt_status(
                    c.enabled,
                    c.bound_points,
                    c.interval_s,
                    c.last_sample_at,
                    heard_at,
                    bool(connected),
                    broker_error,
                    now,
                )
                out.connections.append(c)
                continue
            if c.kind == "sync":
                c.status, c.status_detail, c.status_at = sync_status(
                    c.enabled, c.interval_s, seen_at, sender, now
                )
                out.connections.append(c)
                continue
            c.status, c.status_detail, c.status_at = device_status(
                c.enabled,
                c.bound_points,
                c.interval_s,
                c.last_sample_at,
                check_ok,
                check_detail,
                checked_at,
                now,
            )
            out.connections.append(c)
    conn.rollback()
    return out


STALE_AFTER_INTERVALS = 3  # a polled device this many poll intervals quiet has failed


def _span(seconds: float) -> str:
    if seconds < 120:
        return f"{round(seconds)} s"
    if seconds < 7200:
        return f"{round(seconds / 60)} min"
    if seconds < 172800:
        return f"{round(seconds / 3600)} h"
    return f"{round(seconds / 86400)} d"


def device_status(
    enabled: bool,
    bound_points: int,
    interval_s: int,
    last_sample_at: datetime | None,
    check_ok: bool | None,
    check_detail: str | None,
    checked_at: datetime | None,
    now: datetime,
) -> tuple[str, str | None, datetime | None]:
    """One status per device -> (status, why, when the evidence is from).

    disabled  switched off in Plenum.
    ok / fail from polling, when the device has bound points and has ever
              sampled: samples within the last few poll intervals are ok, a
              device gone quiet has failed — whatever a ping said before.
    ok / fail otherwise from the last time Plenum asked it something (a ping
              or a learn).
    unknown   nothing has been asked and nothing has arrived."""
    if not enabled:
        return "disabled", "disabled in Plenum", None
    if bound_points and last_sample_at is not None:
        age = (now - last_sample_at).total_seconds()
        if age <= STALE_AFTER_INTERVALS * max(interval_s, 1):
            return "ok", f"sampling (polled every {interval_s} s)", last_sample_at
        why = f"no samples for {_span(age)} (polled every {interval_s} s)"
        if check_ok and checked_at and checked_at > last_sample_at:
            why += f"; it answered Plenum since: {check_detail}"
        return "fail", why, last_sample_at
    if checked_at is not None:
        return ("ok" if check_ok else "fail"), check_detail, checked_at
    return "unknown", "not checked yet: ping it", None


def sync_status(
    enabled: bool,
    interval_s: int,
    seen_at: datetime | None,
    sender: str | None,
    now: datetime,
) -> tuple[str, str | None, datetime | None]:
    """The status of a sync source's group of points (0.30.0). Nothing is
    polled, and its samples carry the source's times, which may run hours
    behind: so it is not judged by its newest sample. It is ok while the
    sender keeps asking Plenum what to send, and has failed when the sender
    has been quiet for a few of its intervals."""
    if not enabled:
        return "disabled", "disabled in Plenum: its samples are not taken", None
    if seen_at is None:
        return "unknown", "the sender has not connected yet", None
    age = (now - seen_at).total_seconds()
    who = sender or "the sender"
    if age <= STALE_AFTER_INTERVALS * max(interval_s, 1):
        return (
            "ok",
            f"{who} last asked {_span(age)} ago (asked to send every {_span(interval_s)})",
            seen_at,
        )
    return "fail", f"nothing heard from {who} for {_span(age)}", seen_at


MQTT_SILENT_S = 120  # the listener reports every few seconds


def haystack_status(
    enabled: bool,
    bound_points: int,
    heard_at: datetime | None,
    connected: bool,
    server_error: str | None,
    now: datetime,
) -> tuple[str, str | None, datetime | None]:
    """The status of one group of a Haystack source's points (0.34.0). Its
    samples carry the server's own times and arrive a round behind, so a
    group is not judged by its newest sample: it has failed when Plenum is
    not reading (its reader is not running, or cannot sign in to the
    server)."""
    if not enabled:
        return "disabled", "disabled in Plenum: its history is not read", None
    if heard_at is None or (now - heard_at).total_seconds() > MQTT_SILENT_S:
        return "fail", "the Haystack reader is not running on the Plenum host", heard_at
    if not connected:
        why = f": {server_error}" if server_error else ""
        return "fail", f"not signed in to the server{why}", heard_at
    if not bound_points:
        return "ok", "signed in; none of its points is bound, so no history is read", heard_at
    return "ok", "signed in; the history of its bound points is read on the source's pace", heard_at


def mqtt_status(
    enabled: bool,
    bound_points: int,
    interval_s: int,
    last_sample_at: datetime | None,
    heard_at: datetime | None,
    connected: bool,
    broker_error: str | None,
    now: datetime,
) -> tuple[str, str | None, datetime | None]:
    """The status of one group of an MQTT source's values (0.31.0). Nothing
    is polled and nothing asks: devices publish when they choose. So a group
    has failed when Plenum is not listening (its listener is not running, or
    is not connected to the broker), or when it has bound values and none
    has come for as long as the group is expected to be heard from."""
    if not enabled:
        return "disabled", "disabled in Plenum: its samples are not taken", None
    if heard_at is None or (now - heard_at).total_seconds() > MQTT_SILENT_S:
        return "fail", "the MQTT listener is not running on the Plenum host", heard_at
    if not connected:
        why = f": {broker_error}" if broker_error else ""
        return "fail", f"not connected to the broker{why}", heard_at
    if not bound_points:
        return "ok", "listening; none of its values is bound, so no samples are kept", heard_at
    if last_sample_at is None:
        return "unknown", "listening; no samples yet", heard_at
    age = (now - last_sample_at).total_seconds()
    every = f"expected at least every {_span(interval_s)}"
    if age <= max(interval_s, 1):
        return "ok", f"newest sample {_span(age)} ago ({every})", last_sample_at
    return "fail", f"no samples for {_span(age)} ({every})", last_sample_at


def _record_checks(conn: psycopg.Connection, checks: list[tuple[str, bool, str | None]]) -> None:
    """Store what a ping or a learn found: (connection id, answered?, detail)."""
    if not checks:
        return
    with conn.cursor() as cur:
        for cid, ok, detail in checks:
            cur.execute(
                "update connection set check_ok = %s, check_detail = %s, checked_at = now() "
                "where id = %s",
                (ok, (detail or "")[:500] or None, cid),
            )
    conn.commit()


def import_devices(
    conn: psycopg.Connection,
    node: str,
    file: str | Path,
    prefix: str,
    tuning: str | None = None,
    routers: dict[int, str] | None = None,
    columns: dict[str, str] | None = None,
    commit: bool = False,
    kind: str = "bacnet",
    credentials: dict[str, str] | None = None,
) -> ImportConnectionsResult:
    """Create connections from a device list CSV: the Plenum format
    (name, address, group, vendor, model, notes), a BACnet device table or a
    Haystack connector export mapped automatically, or any other file with
    `columns` naming which of its columns are which.
    `prefix` is the device-path prefix for every device, e.g. campus/building.
    Devices behind routers get `bacnet://<router>/…?dnet=…&dadr=…` when
    `routers` maps their network number to the router's IP; an address that
    already names its router keeps it (`routers` wins where both do); the
    rest get host 'unknown' (counted in route_unknown) to fill in later. Rows already
    imported (same node and name) are updated, not duplicated; a row whose
    address or device path is already taken by a *different* connection is
    skipped and reported, and the rest of the file still goes through.

    `kind="distech-rest"`: each address is a controller (https://host or a
    bare host). `credentials` maps a group to the credential name its
    controllers use ("*" for any group not named) — never assumed: a
    controller whose group has no entry is imported without one, and Learn
    asks for it."""
    from plenum.connectors.device_list import path_segment, read_device_list

    dl = read_device_list(file, columns)
    result = ImportConnectionsResult(source_system=dl.layout, source_ref=Path(file).name)
    result.problems.extend(dl.problems)
    result.skipped.extend(dl.skipped)
    if result.problems:
        return result
    prefix = prefix.strip("/ ")
    devices = dl.rows
    with conn.cursor() as cur:
        node_id, code = _node(cur, node)
        result.node = code
        if kind not in ("bacnet", "distech-rest"):
            result.problems.append(f"import is not implemented for {kind} yet")
            conn.rollback()
            return result
        try:
            tuning_id = _tuning(cur, tuning, kind) if tuning else _default_tuning(cur, kind)
        except ValueError as exc:
            result.problems.append(str(exc))
            conn.rollback()
            return result
        cred_ids: dict[str, str] = {}
        for grp, name in (credentials or {}).items():
            from plenum.ops.credentials import parse_ref

            cur.execute(
                "select id::text, source_kind from credential where name = %s", (parse_ref(name),)
            )
            row = cur.fetchone()
            if row is None:
                result.problems.append(
                    f"no credential {name!r} (Data sources › Credentials holds them)"
                )
                conn.rollback()
                return result
            if row[1] != kind:
                result.problems.append(
                    f"credential {name!r} is a {row[1]} credential; these are {kind} devices"
                )
                conn.rollback()
                return result
            cred_ids[grp] = row[0]
        routers = {int(k): v for k, v in (routers or {}).items()}
        unrouted: set[int] = set()  # networks with a device whose router is not known
        for d in devices:
            if kind == "distech-rest":
                from plenum.connectors.distech_learn import Target

                try:
                    url = Target.parse(d.address).url
                except ValueError as exc:
                    result.skipped.append(f"{d.name}: {exc}")
                    continue
                device_path = f"{prefix}/{path_segment(d.name)}"
                cur.execute(
                    "select label, device_path, address from connection where label <> %s "
                    "and ((node_id = %s and address = %s) or device_path = %s) limit 1",
                    (d.name, node_id, url, device_path),
                )
                clash = cur.fetchone()
                if clash:
                    what = "address" if clash[2] == url else "device path"
                    result.skipped.append(
                        f"{d.name}: {what} already belongs to {clash[0]} ({clash[1]}); "
                        "remove or rename that device first"
                    )
                    continue
                cred = cred_ids.get(d.group or "", cred_ids.get("*"))
                cur.execute(
                    """
                    insert into connection (node_id, kind, label, "group", address, device_path,
                        tuning_id, vendor, model, notes, credential_id)
                    values (%s, 'distech-rest', %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    on conflict (node_id, label) do update set
                        "group" = coalesce(excluded."group", connection."group"),
                        address = excluded.address,
                        vendor = coalesce(excluded.vendor, connection.vendor),
                        model = coalesce(excluded.model, connection.model),
                        notes = coalesce(excluded.notes, connection.notes),
                        credential_id = coalesce(excluded.credential_id, connection.credential_id)
                    returning (xmax = 0)
                    """,
                    (
                        node_id,
                        d.name,
                        d.group,
                        url,
                        device_path,
                        tuning_id,
                        d.vendor,
                        d.model,
                        d.notes,
                        cred,
                    ),
                )
                if cur.fetchone()[0]:
                    result.created += 1
                else:
                    result.updated += 1
                if cred is None:
                    result.no_credential += 1
                continue
            try:
                addr = d.bacnet()
            except ValueError as exc:
                result.skipped.append(f"{d.name}: {exc}")
                continue
            if addr.routed:
                result.networks_seen[addr.dnet] = result.networks_seen.get(addr.dnet, 0) + 1
                if addr.dnet in routers:
                    addr = bacnet_address.BacnetAddress(
                        routers[addr.dnet], addr.instance, 47808, addr.dnet, addr.dadr
                    )
                # an address that names its router has one: only a host of
                # 'unknown' is a device still to route
                if not addr.reachable:
                    result.route_unknown += 1
                    unrouted.add(addr.dnet)
            device_path = f"{prefix}/{path_segment(d.name)}"
            cur.execute(
                """
                select label, device_path, address from connection
                where label <> %s
                  and ((node_id = %s and address = %s) or device_path = %s)
                limit 1
                """,
                (d.name, node_id, addr.uri(), device_path),
            )
            clash = cur.fetchone()
            if clash:
                what = "address" if clash[2] == addr.uri() else "device path"
                result.skipped.append(
                    f"{d.name}: {what} already belongs to {clash[0]} ({clash[1]}); "
                    "remove or rename that device first"
                )
                continue
            cur.execute(
                """
                insert into connection (node_id, kind, label, "group", address,
                    device_instance, device_path, tuning_id, vendor, model, notes)
                values (%s, 'bacnet', %s, %s, %s, %s, %s, %s, %s, %s, %s)
                on conflict (node_id, label) do update set
                    "group" = coalesce(excluded."group", connection."group"),
                    address = excluded.address, device_instance = excluded.device_instance,
                    vendor = coalesce(excluded.vendor, connection.vendor),
                    model = coalesce(excluded.model, connection.model),
                    notes = coalesce(excluded.notes, connection.notes)
                returning (xmax = 0)
                """,
                (
                    node_id,
                    d.name,
                    d.group,
                    addr.uri(),
                    addr.instance,
                    device_path,
                    tuning_id,
                    d.vendor,
                    d.model,
                    d.notes,
                ),
            )
            inserted = cur.fetchone()[0]
            if inserted:
                result.created += 1
            else:
                result.updated += 1
        result.notes.append(f"{len(devices)} devices in the file ({dl.layout})")
        if result.no_credential:
            result.notes.append(
                f"{result.no_credential} controller(s) have no credential yet: name one per group "
                "(credentials={group: name}), or pick it in each device's popup"
            )
        if result.skipped:
            result.notes.append(f"{len(result.skipped)} skipped: see skipped")
        if result.route_unknown:
            nets = ", ".join(str(n) for n in sorted(unrouted))
            result.notes.append(
                f"{result.route_unknown} device(s) behind routers on network(s) {nets} have no "
                "router host yet (bacnet://unknown/…): set it per device, or re-import with routers"
            )
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- learned points ---------------------------------------------------------


def learn(
    conn: psycopg.Connection,
    connection: str,
    points: Iterable[DiscoveredPoint],
    commit: bool = False,
) -> LearnResult:
    """Record what a connector found on a device. Points seen before are
    refreshed; points no longer listed are marked missing, never deleted,
    since a bound model point may still refer to one."""
    result = LearnResult()
    with conn.cursor() as cur:
        cid, label, _ = _connection(cur, connection)
        result.connection = label
        seen: list[str] = []
        resolved: dict[str | None, tuple[str | None, str | None]] = {}
        for p in points:
            seen.append(p.external_id)
            if p.unit not in resolved:  # the source's spelling -> a unit of the list, or unmapped
                resolved[p.unit] = resolve_unit(cur, p.unit)
                if resolved[p.unit][0] is None and resolved[p.unit][1]:
                    result.unmapped_units.append(resolved[p.unit][1])
            unit, unit_raw = resolved[p.unit]
            cur.execute(
                """
                insert into connection_point (connection_id, external_id, name, description, kind,
                    unit, unit_raw, writable, enum_labels, attributes)
                values (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb)
                on conflict (connection_id, external_id) do update set
                    name = excluded.name, description = excluded.description,
                    kind = excluded.kind, unit = excluded.unit, unit_raw = excluded.unit_raw,
                    writable = excluded.writable,
                    enum_labels = excluded.enum_labels, attributes = excluded.attributes,
                    last_seen = now(), missing_since = null
                returning (xmax = 0)
                """,
                (
                    cid,
                    p.external_id,
                    p.name,
                    p.description,
                    p.kind,
                    unit,
                    unit_raw,
                    p.writable,
                    json.dumps(p.attributes.get("enum_labels"))
                    if p.attributes.get("enum_labels")
                    else None,
                    json.dumps({k: v for k, v in p.attributes.items() if k != "enum_labels"}),
                ),
            )
            if cur.fetchone()[0]:
                result.created += 1
            else:
                result.updated += 1
        cur.execute(
            "update connection_point set missing_since = coalesce(missing_since, now()) "
            "where connection_id = %s and missing_since is null and not (external_id = any(%s))",
            (cid, seen),
        )
        result.missing = cur.rowcount
        cur.execute("update connection set learned_at = now() where id = %s", (cid,))
        # a bound model point follows its learned point's unit, unless the
        # operator set the unit on the point itself (0.8.6)
        cur.execute(
            "update point p set unit = cp.unit from connection_point cp "
            "where cp.id = p.connection_point_id and cp.connection_id = %s "
            "and p.unit_origin = 'source' and p.unit is distinct from cp.unit",
            (cid,),
        )
    return _finish(conn, result, commit)


def learned_points(conn: psycopg.Connection, connection: str) -> LearnedPointsResult:
    with conn.cursor() as cur:
        cid, label, _ = _connection(cur, connection)
        cur.execute(
            """
            select cp.id::text, cp.external_id, cp.name, cp.kind, cp.unit, cp.writable,
                   cp.description, p.id::text, cp.missing_since is not null, cp.unit_raw,
                   c.kind, cp.attributes -> 'modbus'
            from connection_point cp
            join connection c on c.id = cp.connection_id
            left join point p on p.connection_point_id = cp.id
            where cp.connection_id = %s
            order by cp.missing_since is not null, cp.name
            """,
            (cid,),
        )
        out = LearnedPointsResult(
            connection=label,
            points=[
                LearnedPoint(*row[:10], object=object_tag(row[10], row[1], row[11]))
                for row in cur.fetchall()
            ],
        )
    conn.rollback()
    return out


# --- model: equipment and binding ------------------------------------------


def create_equipment(
    conn: psycopg.Connection,
    name: str,
    brick_class: str = "brick:Equipment",
    location: str | None = None,
    connection: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> BindResult:
    """An equipment entity, placed in a location. With `connection`, the
    device is the equipment (a VAV controller is the VAV): the connection
    links to it and its device path becomes the equipment's identifier in
    the node's source."""
    name = name.strip()
    result = BindResult(action="create-equipment")
    if not name:
        result.problems.append("name is empty")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            iri, curie = _class(cur, brick_class, "Equipment")
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        location_id = None
        if location is not None:
            location_id, _, _ = _resolve(cur, location)
        cur.execute(
            "insert into entity (kind, brick_class, name, origin, name_origin) "
            "values ('equipment', %s, %s, 'operator', 'operator') returning id::text",
            (iri, name),
        )
        eid = cur.fetchone()[0]
        cur.execute("insert into equipment (id, location_id) values (%s, %s)", (eid, location_id))
        after: dict[str, Any] = {"name": name, "class": curie, "location_id": location_id}
        if connection is not None:
            cid, clabel, node_id = _connection(cur, connection)
            cur.execute("select code, label from acquisition_node where id = %s", (node_id,))
            code, nlabel = cur.fetchone()
            cur.execute("update connection set equipment_id = %s where id = %s", (eid, cid))
            cur.execute("select device_path from connection where id = %s", (cid,))
            device_path = cur.fetchone()[0]
            source = _ensure_source(cur, code, nlabel)
            cur.execute(
                "insert into identifier (entity_id, source_system, external_id) "
                "values (%s, %s, %s)",
                (eid, source, device_path),
            )
            after["connection"] = clabel
        _log(cur, eid, "create", {}, after, by, note)
        result.target = Sample(eid, name, curie)
    return _finish(conn, result, commit)


def _unique_topic(cur: psycopg.Cursor, device_path: str, cp_name: str, ext: str) -> str:
    """device_path/name, made unique: controllers often carry two objects whose
    names differ only in characters the topic drops ("Dmpr Fail Alarm Delay" as
    an AV and a BV), so a taken topic gets the object's type and instance
    appended (…/Dmpr_Fail_Alarm_Delay_AV12), and the next clash a counter."""
    base = f"{device_path}/{point_name(cp_name)}"
    candidates = [base]
    obj, _, inst = (ext or "").replace(":", ",").partition(",")  # "analogValue,12"
    abbr = (obj[:1] + "".join(ch for ch in obj[1:] if ch.isupper())).upper()  # binaryValue -> BV
    if abbr and inst:
        candidates.append(f"{base}_{abbr}{inst}")
    candidates += [f"{base}_{i}" for i in range(2, 100)]
    for t in candidates:
        cur.execute("select 1 from point where topic = %s", (t,))
        if not cur.fetchone():
            return t
    raise ValueError(f"no free topic for {base}")


def _bind_one(
    cur: psycopg.Cursor,
    cp_row: tuple,
    node_code: str,
    node_label: str,
    equipment_id: str | None,
    location_id: str | None,
    name: str | None,
    class_iri: str,
    collection_id: str | None = None,
) -> Sample:
    """The point entity for one learned point, on its owner: an equipment, a
    space, or (0.18.3) a loop or system — exactly one of the three."""
    cp_id, ext, cp_name, kind, unit, writable, device_path = cp_row
    display = (name or cp_name).strip()
    topic = _unique_topic(cur, device_path, cp_name, ext)
    cur.execute(
        "insert into entity (kind, brick_class, name, origin, name_origin) "
        "values ('point', %s, %s, 'operator', 'operator') returning id::text",
        (class_iri, display),
    )
    pid = cur.fetchone()[0]
    cur.execute(
        "insert into point (id, equipment_id, location_id, collection_id, connection_point_id, "
        "topic, kind, unit, writable) values (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            pid,
            equipment_id,
            location_id,
            collection_id,
            cp_id,
            topic,
            kind or "number",
            unit,
            writable,
        ),
    )
    source = _ensure_source(cur, node_code, node_label)
    cur.execute(
        "insert into identifier (entity_id, source_system, external_id) values (%s, %s, %s)",
        (pid, source, topic),
    )
    _claim_history(cur, pid, cp_id, ext)
    if equipment_id:
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "values (%s, 'hasPoint', %s, 'operator') on conflict do nothing",
            (equipment_id, pid),
        )
    if location_id:
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "values (%s, 'hasPoint', %s, 'operator') on conflict do nothing",
            (location_id, pid),
        )
    cur.execute("select curie from brick_class where iri = %s", (class_iri,))
    return Sample(pid, display, cur.fetchone()[0], topic)


def _claim_history(cur: psycopg.Cursor, pid: str, cp_id: str, ext: str) -> None:
    """A point bound to a sync source's point is that point (0.30.7): the
    source holds its history under the id it was listed with, so that id is
    the point's historian id, and its past data finds it with nothing typed
    (ops/history.py). Not for a device's point: a device holds no history.
    Left alone when another thing already carries the id, or it is too long
    to be one: a person's own word is never displaced."""
    cur.execute(
        "select c.kind from connection_point cp join connection c on c.id = cp.connection_id "
        "where cp.id = %s",
        (cp_id,),
    )
    row = cur.fetchone()
    if row is None or row[0] != "sync" or not ext or len(ext) > 100:
        return
    cur.execute(
        "insert into identifier (entity_id, source_system, external_id) "
        "select %s, 'historian', %s where not exists ("
        "  select 1 from identifier where source_system = 'historian' and external_id = %s)",
        (pid, ext, ext),
    )


def _target(cur: psycopg.Cursor, target: str) -> tuple[str | None, str | None, Sample]:
    """An equipment or a location to bind to -> (equipment_id, location_id, sample)."""
    try:
        eid, name, curie = _entity(cur, target, "equipment")
        return eid, None, Sample(eid, name, curie)
    except ValueError:
        lid, name, curie = _resolve(cur, target)
        return None, lid, Sample(lid, name, curie)


def bind(
    conn: psycopg.Connection,
    connection_point: str,
    target: str,
    name: str | None = None,
    brick_class: str = "brick:Point",
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> BindResult:
    """Drag one learned point onto an equipment (or a location): the model
    gets a point entity with the class given, named as the device names it
    unless told otherwise, and the historian topic it will be read from."""
    result = BindResult(action="bind")
    with conn.cursor() as cur:
        cur.execute(
            """
            select cp.id::text, cp.external_id, cp.name, cp.kind, cp.unit, cp.writable,
                   c.device_path, a.code, a.label, p.id::text
            from connection_point cp
            join connection c on c.id = cp.connection_id
            join acquisition_node a on a.id = c.node_id
            left join point p on p.connection_point_id = cp.id
            where cp.id::text = %s
            """,
            (connection_point,),
        )
        row = cur.fetchone()
        if row is None:
            result.problems.append(f"no learned point with id {connection_point!r}")
            return _finish(conn, result, commit)
        if row[9] is not None:
            result.problems.append("already bound; unbind first")
            return _finish(conn, result, commit)
        try:
            iri, _ = _class(cur, brick_class, "Point")
            equipment_id, location_id, result.target = _target(cur, target)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        sample = _bind_one(cur, row[:7], row[7], row[8], equipment_id, location_id, name, iri)
        result.points.append(sample)
        _log(
            cur,
            sample.id,
            "bind",
            {},
            {"target": result.target.id, "topic": sample.external_id},
            by,
            note,
        )
    return _finish(conn, result, commit)


def bind_connection(
    conn: psycopg.Connection,
    connection: str,
    target: str,
    brick_class: str = "brick:Point",
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> BindResult:
    """Bind every unbound learned point of a device to one equipment: the
    whole-controller drag, for the case where the device is the equipment."""
    result = BindResult(action="bind-connection")
    with conn.cursor() as cur:
        cid, _, node_id = _connection(cur, connection)
        cur.execute("select code, label from acquisition_node where id = %s", (node_id,))
        code, nlabel = cur.fetchone()
        try:
            iri, _ = _class(cur, brick_class, "Point")
            equipment_id, location_id, result.target = _target(cur, target)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        cur.execute(
            """
            select cp.id::text, cp.external_id, cp.name, cp.kind, cp.unit, cp.writable,
                   c.device_path
            from connection_point cp join connection c on c.id = cp.connection_id
            left join point p on p.connection_point_id = cp.id
            where cp.connection_id = %s and p.id is null and cp.missing_since is null
            order by cp.name
            """,
            (cid,),
        )
        for row in cur.fetchall():
            result.points.append(
                _bind_one(cur, row, code, nlabel, equipment_id, location_id, None, iri)
            )
        if not result.points:
            result.problems.append("nothing to bind: no unbound learned points (learn first?)")
            return _finish(conn, result, commit)
        _log(
            cur,
            result.target.id,
            "bind",
            {},
            {"connection": cid, "points": len(result.points)},
            by,
            note,
        )
    return _finish(conn, result, commit)


def unbind(
    conn: psycopg.Connection,
    point: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> BindResult:
    """Take a point out of the model. The learned point stays (the device
    still has it); the model point goes, since it existed only as the
    binding. Its samples stay in the historian under the topic."""
    result = BindResult(action="unbind")
    with conn.cursor() as cur:
        try:
            pid, name, curie = _entity(cur, point, "point")
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        cur.execute(
            "select coalesce(equipment_id, location_id, collection_id)::text, topic from point "
            "where id = %s",
            (pid,),
        )
        owner_id, topic = cur.fetchone()
        result.points.append(Sample(pid, name, curie, topic))
        from plenum.ops import virtual

        why = virtual.read_by(cur, pid, name)
        if why:
            result.problems.append(why)
            return _finish(conn, result, commit)
        if owner_id:
            _log(cur, owner_id, "unbind", {"point": pid, "topic": topic}, {}, by, note)
        cur.execute("delete from entity where id = %s", (pid,))
    return _finish(conn, result, commit)


# --- maintenance --------------------------------------------------------------


@dataclass
class MaintainResult(Result):
    partitions_created: int = 0
    partitions_dropped: int = 0  # days dropped whole
    keep_from: str = ""
    keep_days: int = 0
    # 0.19.0: days past the window that still hold samples not yet in the
    # data foundation. Only what was sent is deleted from them.
    partitions_trimmed: int = 0
    rows_deleted: int = 0
    by_age: bool = False  # no data foundation: days are dropped by age alone


@jobs.timed("maintain", lambda r, _: {"amount": r.rows_deleted, "unit": "samples deleted"})
def maintain(
    conn: psycopg.Connection, days_ahead: int = 7, keep_days: int | None = None
) -> MaintainResult:
    """Keep the historian's daily partitions ahead of today and delete the
    samples past the retention window that are in the data foundation
    (`ops.stream.expire`: a sample that was not sent is never deleted by
    age). `keep_days` is the admin's setting (90) unless given. Run daily (a
    systemd timer on the host)."""
    from plenum.ops import stream  # it imports the publish ops, which import this module's users

    with conn.cursor() as cur:
        cur.execute("select volttron_adopt_historian_role()")  # no-op until the role exists
        cur.execute("select volttron_ensure_partitions(%s)", (days_ahead,))
        created = cur.fetchone()[0]
    conn.commit()
    gone = stream.expire(conn, keep_days)
    conn.commit()
    return MaintainResult(
        partitions_created=created,
        partitions_dropped=gone.dropped,
        keep_from=gone.keep_from,
        keep_days=gone.keep_days,
        partitions_trimmed=gone.trimmed,
        rows_deleted=gone.rows_deleted,
        by_age=gone.by_age,
    )


# --- learning through a connector --------------------------------------------


def learn_device(
    conn: psycopg.Connection,
    connection: str,
    local_address: str = "host",
    timeout_s: float = 5.0,
    commit: bool = False,
) -> LearnResult:
    """`_learn_device`, and what it found becomes the device's last check
    (its status): a learn that read the device is ok, one the device did not
    answer is fail. A missing library or credential says nothing about the
    device and is not recorded."""
    r = _learn_device(conn, connection, local_address, timeout_s, commit)
    silent = (
        "is not installed",
        "not implemented",
        "no credential",
        "master key",
        "no learn",
        "could not open",
    )
    problem = r.problems[0] if r.problems else None
    if r.ok or not any(m in (problem or "") for m in silent):
        with conn.cursor() as cur:
            cid = _connection(cur, connection)[0]
        conn.rollback()
        detail = f"learned {r.created + r.updated} point(s)" if r.ok else problem
        _record_checks(conn, [(cid, r.ok, detail)])
    return r


def _learn_device(
    conn: psycopg.Connection,
    connection: str,
    local_address: str,
    timeout_s: float,
    commit: bool,
) -> LearnResult:
    """Ask the device what it has and record it (`learn`). BACnet needs the
    `bacnet` extra; a routed device needs the router's IP in its address
    (bacnet://<router>/…?dnet=…&dadr=…). Distech REST needs the driver's
    client and a credential on the connection; Plenum decrypts it for this
    one request and records the use."""
    from plenum.connectors.bacnet_learn import LearnError, LearnTarget, learn_bacnet

    with conn.cursor() as cur:
        cid, label, _ = _connection(cur, connection)
        cur.execute(
            "select c.kind, c.address, c.device_instance, cr.name from connection c "
            "left join credential cr on cr.id = c.credential_id where c.id = %s",
            (cid,),
        )
        kind, address, instance, credential = cur.fetchone()
    conn.rollback()
    result = LearnResult(connection=label)
    if kind == "distech-rest":
        return _learn_distech(conn, connection, label, address, credential, timeout_s, commit)
    if kind == "modbus":
        result.problems.append(
            "Modbus has no learn — a device cannot list its registers: build its points "
            "(open the device › Points)"
        )
        return result
    if kind == "sync":
        result.problems.append("a sync source sends its own point list: there is no learn")
        return result
    if kind != "bacnet":
        result.problems.append(f"learn is not implemented for {kind} connections yet")
        return result
    addr = bacnet_address.parse(address, instance)
    if not addr.reachable:
        result.problems.append(
            f"{address}: the router that reaches network {addr.dnet} is not set yet — "
            "put its IP in the address (bacnet://<router ip>/…)"
        )
        return result
    try:
        points = learn_bacnet(LearnTarget(addr, local_address=local_address, timeout_s=timeout_s))
    except ImportError:
        result.problems.append("bacpypes3 is not installed: pip install 'plenum[bacnet]'")
        return result
    except (LearnError, OSError) as exc:  # OSError: Plenum's own BACnet port would not open
        result.problems.append(str(exc))
        return result
    if not points:
        result.problems.append("the device answered with no point objects")
        return result
    return learn(conn, connection, points, commit=commit)


def _learn_distech(
    conn: psycopg.Connection,
    connection: str,
    label: str,
    address: str,
    credential: str | None,
    timeout_s: float,
    commit: bool,
) -> LearnResult:
    from plenum.connectors.distech_learn import LearnError, Target, learn_distech
    from plenum.keystore import MasterKeyError
    from plenum.ops.credentials import resolve

    result = LearnResult(connection=label)
    if not credential:
        result.problems.append(
            "no credential on this controller: pick one in its popup (Data sources › Credentials "
            "holds the logins)"
        )
        return result
    try:
        target = Target.parse(address)
        login = resolve(conn, credential, purpose=f"learn {label}", actor="plenum")
        api, points = learn_distech(
            target, login.username or "", login.secret, timeout_s=max(timeout_s, 10.0)
        )
    except ImportError as exc:
        result.problems.append(str(exc))
        return result
    except (ValueError, LookupError, MasterKeyError, LearnError) as exc:
        result.problems.append(str(exc))
        return result
    if not points:
        result.problems.append(f"the controller (REST API v{api}) answered with no point objects")
        return result
    return learn(conn, connection, points, commit=commit)


@dataclass
class LearnManyResult(Result):
    """Learn over several devices, one at a time; each gets a line."""

    requested: int = 0
    learned: int = 0
    failed: int = 0
    committed: bool = False
    results: list[dict[str, Any]] = field(default_factory=list)
    remaining: list[str] = field(default_factory=list)  # beyond the cap, not attempted
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def learn_devices(
    conn: psycopg.Connection,
    connections: list[str] | None = None,
    node: str | None = None,
    group: str | None = None,
    unlearned_only: bool = False,
    local_address: str = "host",
    timeout_s: float = 5.0,
    limit: int = 50,
    commit: bool = False,
) -> LearnManyResult:
    """Learn a set of devices in order: the ones named, or every connection on
    a node (optionally one group, optionally only those never learned). At
    most `limit` per call so a caller can show progress between batches;
    the rest come back in `remaining`. A device that fails is reported and
    the run goes on. Dry run unless commit."""
    result = LearnManyResult()
    if connections:
        targets = list(connections)
    elif node:
        cs = connections_list(conn, node, group)
        targets = [
            c.device_path
            for c in cs.connections
            if c.enabled and not (unlearned_only and c.learned_points)
        ]
    else:
        result.problems.append("name the connections, or a node (and optionally a group)")
        return result
    result.requested = len(targets)
    todo, result.remaining = targets[:limit], targets[limit:]
    for t in todo:
        try:
            r = learn_device(
                conn, t, local_address=local_address, timeout_s=timeout_s, commit=commit
            )
        except Exception as exc:  # a lookup error: unknown connection, bad address
            conn.rollback()
            r = LearnResult(connection=t, problems=[str(exc)])
        line = {
            "connection": r.connection,
            "ok": r.ok,
            "created": r.created,
            "updated": r.updated,
            "missing": r.missing,
            "problem": r.problems[0] if r.problems else None,
        }
        result.results.append(line)
        if r.ok:
            result.learned += 1
        else:
            result.failed += 1
    result.committed = commit and result.learned > 0
    return result


@dataclass
class PingResult(Result):
    """Ping over a set of devices: one line each, nothing written."""

    requested: int = 0
    answered: int = 0
    failed: int = 0
    results: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def ping_devices(
    conn: psycopg.Connection,
    connections: list[str],
    local_address: str | None = None,
    timeout_s: float = 3.0,
) -> PingResult:
    """Does each device answer, on the protocol it is polled with, from this
    host? The lightest real request each kind has (the connector contract's
    `health`): BACnet reads the device object's name, through the router if
    there is one; Distech REST detects v1/v2 with the controller's login;
    Modbus asks for one register (a point's own, when the device has points).
    The model is not touched: each answer (or failure) is stored as the
    device's last check, which its status reads; a Distech ping also records
    a use of the credential."""
    result = PingResult(requested=len(connections))
    if not connections:
        result.problems.append("name the connections to ping")
        return result
    rows: list[dict[str, Any]] = []
    with conn.cursor() as cur:
        for ref in connections:
            try:
                cid, label, _ = _connection(cur, ref)
            except ValueError as exc:
                rows.append({"id": None, "connection": ref, "kind": None, "problem": str(exc)})
                continue
            cur.execute(
                "select c.kind, c.address, c.device_instance, cr.name, a.host from connection c "
                "join acquisition_node a on a.id = c.node_id "
                "left join credential cr on cr.id = c.credential_id where c.id = %s",
                (cid,),
            )
            kind, address, instance, credential, host = cur.fetchone()
            rows.append(
                {
                    "id": cid,
                    "connection": label,
                    "kind": kind,
                    "address": address,
                    "instance": instance,
                    "credential": credential,
                    "local": local_address or host or "host",
                    "problem": None,
                }
            )
    conn.rollback()

    health: dict[int, Any] = {}
    checks: list[tuple[str, bool, str | None]] = []
    _ping_bacnet(rows, health, timeout_s)
    _ping_distech(conn, rows, health, timeout_s)
    _ping_modbus(conn, rows, health, timeout_s)
    for i, row in enumerate(rows):
        h = health.get(i)
        if h is None and not row["problem"] and row["kind"] == "sync":
            row["problem"] = "ping is not implemented for a sync source: it calls Plenum"
        if h is None and not row["problem"]:
            row["problem"] = f"ping is not implemented for {row['kind']} connections yet"
        line = {
            "id": row["id"],
            "connection": row["connection"],
            "kind": row["kind"],
            "ok": bool(h and h.ok),
            "ms": h.latency_ms if h else None,
            "detail": (
                f"{h.detail} ({round(h.latency_ms)} ms)"
                if h and h.ok and h.latency_ms is not None
                else h.detail
                if h
                else row["problem"]
            ),
        }
        result.results.append(line)
        if line["ok"]:
            result.answered += 1
        else:
            result.failed += 1
        if row["id"] and (h is not None or "not implemented" not in (row["problem"] or "")):
            # a missing library or a local port Plenum could not open says nothing of the device
            if not any(m in (line["detail"] or "") for m in ("is not installed", "could not open")):
                checks.append((row["id"], line["ok"], line["detail"]))
    _record_checks(conn, checks)
    return result


def _ping_bacnet(rows: list[dict[str, Any]], health: dict[int, Any], timeout_s: float) -> None:
    from plenum.connectors.bacnet_learn import LearnTarget, ping_bacnet

    by_local: dict[str, list[tuple[int, Any]]] = {}
    for i, row in enumerate(rows):
        if row["problem"] or row["kind"] != "bacnet":
            continue
        try:
            addr = bacnet_address.parse(row["address"], row["instance"])
        except ValueError as exc:
            row["problem"] = str(exc)
            continue
        if not addr.reachable:
            row["problem"] = (
                f"the router that reaches network {addr.dnet} is not set yet — "
                "put its IP in the address (bacnet://<router ip>/…)"
            )
            continue
        by_local.setdefault(row["local"], []).append((i, addr))
    for local, items in by_local.items():
        targets = [LearnTarget(a, local_address=local, timeout_s=timeout_s) for _, a in items]
        try:
            answers = ping_bacnet(targets)
        except ImportError:
            for i, _ in items:
                rows[i]["problem"] = "bacpypes3 is not installed: pip install 'plenum[bacnet]'"
            continue
        except OSError as exc:  # the local BACnet port could not be opened
            for i, _ in items:
                rows[i]["problem"] = str(exc)
            continue
        for (i, _), h in zip(items, answers, strict=True):
            health[i] = h


def _ping_modbus(
    conn: psycopg.Connection, rows: list[dict[str, Any]], health: dict[int, Any], timeout_s: float
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from plenum.connectors import modbus

    # devices behind one gateway share a serial line: one at a time per host,
    # the hosts side by side
    by_host: dict[tuple[str, int], list[tuple[int, Any, tuple[str, int] | None]]] = {}
    with conn.cursor() as cur:
        for i, row in enumerate(rows):
            if row["problem"] or row["kind"] != "modbus":
                continue
            try:
                target = modbus.Target.parse(row["address"])
            except ValueError as exc:
                row["problem"] = str(exc)
                continue
            cur.execute(
                "select attributes -> 'modbus' ->> 'table', "
                "(attributes -> 'modbus' ->> 'address')::int from connection_point "
                "where connection_id = %s and attributes ? 'modbus' order by name limit 1",
                (row["id"],),
            )
            probe = cur.fetchone()
            by_host.setdefault((target.host, target.port), []).append((i, target, probe))
    conn.rollback()
    if not by_host:
        return

    def line(items: list) -> list[tuple[int, Any]]:
        out = []
        for i, target, probe in items:
            try:
                out.append((i, modbus.ping_modbus(target, probe, timeout_s)))
            except ImportError as exc:
                out.append((i, str(exc)))
        return out

    with ThreadPoolExecutor(max_workers=8) as pool:
        for answers in pool.map(line, by_host.values()):
            for i, h in answers:
                if isinstance(h, str):
                    rows[i]["problem"] = h
                else:
                    health[i] = h


def _ping_distech(
    conn: psycopg.Connection, rows: list[dict[str, Any]], health: dict[int, Any], timeout_s: float
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    from plenum.connectors import distech_learn
    from plenum.keystore import MasterKeyError
    from plenum.ops.credentials import resolve

    jobs: list[tuple[int, Any, str, str]] = []
    for i, row in enumerate(rows):
        if row["problem"] or row["kind"] != "distech-rest":
            continue
        if not row["credential"]:
            row["problem"] = "no credential on this controller: pick one in its popup"
            continue
        try:
            target = distech_learn.Target.parse(row["address"])
            login = resolve(
                conn, row["credential"], purpose=f"ping {row['connection']}", actor="plenum"
            )
        except (ValueError, LookupError, MasterKeyError) as exc:
            row["problem"] = str(exc)
            continue
        jobs.append((i, target, login.username or "", login.secret))
    if not jobs:
        return

    def one(job: tuple[int, Any, str, str]) -> Any:
        _, target, username, secret = job
        return distech_learn.ping_distech(target, username, secret, timeout_s=timeout_s)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futures = [(job[0], pool.submit(one, job)) for job in jobs]
        for i, fut in futures:
            try:
                health[i] = fut.result()
            except ImportError as exc:
                rows[i]["problem"] = str(exc)


connections_list = connections


def export_volttron_config(
    conn: psycopg.Connection, node: str, out_dir: str | Path, timezone: str | None = None
):
    """Write the node's platform-driver configs (see connectors/volttron.py)."""
    from plenum.connectors.volttron import export_config
    from plenum.ops.settings import get_setting

    tz = timezone or get_setting(conn, "timezone") or "UTC"
    return export_config(conn, node, out_dir, timezone=tz)
