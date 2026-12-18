"""The home page (0.17.5): where every building stands, in one answer.

Plenum does two things: it builds the model, and it brings in point data.
The home page says how far along each is, building by building, and what of
it is published. Nothing here is stored or new: every figure is one another
operation already gives (publish status, the device list, the completeness
checks), put side by side so nobody has to visit four pages to add them up.

Read-only, for any signed-in user.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

import psycopg

from plenum import __version__
from plenum.ops import acquisition, core
from plenum.ops import publish as publish_ops
from plenum.ops.completeness import run_checks
from plenum.ops.mechanical import _BUILDINGS
from plenum.ops.results import Result
from plenum.ops.settings import OWNER_NAME, get_setting
from plenum.ops.source import RELOAD_KINDS

AREAS = ("spatial", "mechanical", "utilities")


@dataclass
class HomeBuilding:
    id: str
    name: str
    code: str | None
    site: str | None
    hidden: bool
    # the model: what each area holds now
    spatial: int = 0  # floors and rooms
    mechanical: int = 0  # equipment, zones, loops and systems
    utilities: int = 0  # meters and what they measure
    # point data
    points: int = 0  # points in the model, on this building's equipment and spaces
    bound: int = 0  # of those, bound to a data source's point
    # Two ways points arrive, judged apart (0.44.2). A device Plenum reads
    # itself (a node, an MQTT broker) is sampling while its samples keep
    # coming. A synced point (a sync or Haystack source) arrives when the
    # other system sends it, with that system's own times, which may run
    # hours or days behind: it is judged by when its source last made
    # contact, never by the age of its newest sample.
    devices: int = 0  # the devices Plenum reads those points from
    devices_failing: int = 0
    last_sample_at: dt.datetime | None = None  # the newest sample from those devices
    sampling: bool = False  # at least one of them is sampling now
    synced: int = 0  # bound points that a sync or Haystack source sends
    sync_sources: int = 0  # the sources that send them
    synced_at: dt.datetime | None = None  # when one of those sources last made contact
    syncing: bool = False  # at least one of them is in touch now
    # published, over the areas that hold anything: never (nothing to
    # publish) | unpublished (something built, none of it published) |
    # changed (some of it is not in the store as it is now) | current
    published: str = "never"
    published_at: dt.datetime | None = None


@dataclass
class Totals:
    sites: int = 0
    buildings: int = 0
    spatial: int = 0
    mechanical: int = 0
    utilities: int = 0
    points: int = 0
    bound: int = 0
    devices: int = 0  # devices Plenum reads; a sync source's sites are not counted
    sync_sources: int = 0


@dataclass
class Attention:
    """One thing that wants a person. `about` is which of Plenum's two jobs
    it belongs to; `page` is where it is dealt with (None: with the agent)."""

    about: str  # model | point data
    count: int
    text: str
    detail: str | None = None
    page: str | None = None
    blocking: bool = False


@dataclass
class HomeNode:
    code: str
    label: str
    devices: int
    bound_points: int
    last_sample_at: dt.datetime | None
    sampling: bool  # a sample arrived in the last 24 hours


@dataclass
class HomeResult(Result):
    owner: str | None = None
    version: str = __version__
    totals: Totals = field(default_factory=Totals)
    buildings: list[HomeBuilding] = field(default_factory=list)
    attention: list[Attention] = field(default_factory=list)
    nodes: list[HomeNode] = field(default_factory=list)
    store_configured: bool = False
    migrations_pending: int = 0


def _published(b: publish_ops.BuildingState) -> tuple[str, dt.datetime | None]:
    """One word for a building over its three areas. An area that holds
    nothing and was never published does not count against it."""
    areas = [getattr(b, a) for a in AREAS]
    live = [a for a in areas if a.count or a.status != "never"]
    at = max((a.published_at for a in areas if a.published_at), default=None)
    if not live:
        return "never", None
    if all(a.status == "never" for a in live):
        return "unpublished", None
    if all(a.status == "current" for a in live):
        return "current", at
    return "changed", at


def _plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def _quiet_sources(conn: psycopg.Connection, groups, r: HomeResult) -> None:
    """A sync or Haystack source that is out of touch, as one line a source
    (0.44.2), apart from the devices: its points are not late because a
    device stopped, but because the other system stopped sending (or Plenum
    cannot read it). Only a source with bound points: one nobody uses yet
    wants nothing. The count is its bound points, as a node's line is."""
    by_node: dict[str, list[acquisition.Connection]] = {}
    for c in groups:
        if c.enabled:
            by_node.setdefault(c.node, []).append(c)
    if not by_node:
        return
    with conn.cursor() as cur:
        cur.execute(
            "select a.code, a.label, h.node_id is not null from acquisition_node a "
            "left join haystack_source h on h.node_id = a.id where a.code = any(%s)",
            (list(by_node),),
        )
        named = {code: (label or code, haystack) for code, label, haystack in cur.fetchall()}
    conn.rollback()
    for code, cs in sorted(by_node.items()):
        bound = sum(c.bound_points for c in cs)
        if not bound:
            continue
        label, haystack = named.get(code, (code, False))
        what = f"{'Haystack' if haystack else 'sync'} source {label}"
        if any(c.status == "ok" for c in cs):
            continue
        failed = [c for c in cs if c.status == "fail"]
        if failed:
            r.attention.append(
                Attention(
                    about="point data",
                    count=bound,
                    text=f"{what}: out of touch",
                    detail=f"{failed[0].status_detail}; its {_plural(bound, 'synced point')} "
                    "are not being brought up to date",
                    page="/datasources",
                    blocking=True,
                )
            )
        elif all(c.status == "unknown" for c in cs):
            r.attention.append(
                Attention(
                    about="point data",
                    count=bound,
                    text=f"{what}: has not been in touch yet",
                    detail=f"{_plural(bound, 'point')} bound to it wait for its first contact",
                    page="/datasources",
                )
            )


def home(conn: psycopg.Connection) -> HomeResult:
    r = HomeResult(owner=get_setting(conn, OWNER_NAME))
    state = publish_ops.publish_status(conn)
    r.store_configured = state.store.configured
    r.migrations_pending = len(core.migrations_pending(conn))

    every = acquisition.connections(conn).connections
    devices = {c.id: c for c in every if c.kind != "sync"}
    # a sync or Haystack source's groups (its sites, its folders): one status
    # each, from the source's last contact, not from its samples
    synced = {c.id: c for c in every if c.kind == "sync"}
    by_building: dict[str, HomeBuilding] = {}
    for b in state.buildings:
        published, at = _published(b)
        by_building[b.id] = hb = HomeBuilding(
            id=b.id,
            name=b.name,
            code=b.code,
            site=b.site,
            hidden=b.hidden,
            spatial=b.spatial.count,
            mechanical=b.mechanical.count,
            utilities=b.utilities.count,
            published=published,
            published_at=at,
        )
        r.buildings.append(hb)

    with conn.cursor() as cur:
        # every point, by the building its equipment or space is in, and the
        # device it is read from (null: not bound)
        cur.execute(
            f"""
            with place as (
                select x.loc, x.anc as building_id
                from (
                    select id as loc, id as anc from location
                    union
                    select location_id, ancestor_id from location_ancestor
                ) x
                join entity e on e.id = x.anc
                where e.brick_class in ({_BUILDINGS})
            )
            select pl.building_id::text,
                   -- a point of equipment out of service is not read (0.45.0): it is
                   -- a point of the building, and no device's
                   case when coalesce(q.in_service, true) then cp.connection_id end::text,
                   count(*)
            from point p
            left join equipment q on q.id = p.equipment_id
            left join collection k on k.id = p.collection_id
            left join place pl on pl.loc = coalesce(q.location_id, p.location_id, k.location_id)
            left join connection_point cp on cp.id = p.connection_point_id
            group by 1, 2
            """  # noqa: S608
        )
        point_rows = cur.fetchall()
        cur.execute(
            "select count(*) from entity e join brick_class b on b.iri = e.brick_class "
            "where b.curie = 'rec:Site' and e.origin <> 'operator-removed'"
        )
        r.totals.sites = cur.fetchone()[0]
        # only what is about the model: a source that now disagrees with an
        # operator's edit. A mapping draft's open questions are about a file,
        # and nothing here waits on them (0.18.9)
        cur.execute(
            "select count(*), count(distinct scope) from proposal "
            "where status = 'pending' and kind = any(%s)",
            (list(RELOAD_KINDS),),
        )
        pending, pending_sources = cur.fetchone()
    conn.rollback()

    unplaced_points = 0
    by_source: dict[str, set[str]] = {}
    for building_id, device_id, n in point_rows:
        r.totals.points += n
        if device_id:
            r.totals.bound += n
        hb = by_building.get(building_id) if building_id else None
        if hb is None:
            unplaced_points += n
            continue
        hb.points += n
        if not device_id:
            continue
        hb.bound += n
        if s := synced.get(device_id):
            hb.synced += n
            by_source.setdefault(building_id, set()).add(s.node)
            if s.status_at and (hb.synced_at is None or s.status_at > hb.synced_at):
                hb.synced_at = s.status_at
            if s.status == "ok":
                hb.syncing = True
            continue
        d = devices.get(device_id)
        if d is None:
            continue
        hb.devices += 1
        if d.status == "fail":
            hb.devices_failing += 1
        if d.last_sample_at and (hb.last_sample_at is None or d.last_sample_at > hb.last_sample_at):
            hb.last_sample_at = d.last_sample_at
        if d.status == "ok" and d.last_sample_at is not None and d.status_at == d.last_sample_at:
            hb.sampling = True

    for building_id, codes in by_source.items():
        by_building[building_id].sync_sources = len(codes)
    t = r.totals
    t.buildings = len(r.buildings)
    t.spatial = sum(b.spatial for b in r.buildings)
    t.mechanical = sum(b.mechanical for b in r.buildings)
    t.utilities = sum(b.utilities for b in r.buildings)
    t.devices = len(devices)
    t.sync_sources = len({c.node for c in synced.values()})

    # --- what wants a person: the model ----------------------------------------
    for c in run_checks(conn, sample_size=0).checks:
        if c.gap:
            r.attention.append(
                Attention(
                    about="model",
                    count=c.gap,
                    text=c.description,
                    detail=f"{c.gap} of {c.count.population} · closes by: {c.closes_by}",
                    blocking=c.severity == "blocking",
                )
            )
    conn.rollback()
    if pending:
        r.attention.append(
            Attention(
                about="model",
                count=pending,
                text=f"{'decision' if pending == 1 else 'decisions'} waiting: "
                f"{_plural(pending_sources, 'source')} now "
                f"{'says' if pending_sources == 1 else 'say'} something else than your edits",
                detail="a reload wants to rename or move what you changed: "
                "ask the agent to list and decide them",
            )
        )
    for kind, names in state.unplaced.items():
        r.attention.append(
            Attention(
                about="model",
                count=len(names),
                text=f"{kind} in no building",
                detail="so in no publish: give each a building",
                page="/utilities" if kind.startswith("meter") else "/mechanical",
            )
        )
    unpublished = [b for b in r.buildings if b.published == "unpublished"]
    if unpublished:
        r.attention.append(
            Attention(
                about="model",
                count=len(unpublished),
                text=("building" if len(unpublished) == 1 else "buildings")
                + " built and never published",
                detail=", ".join(b.name for b in unpublished[:6])
                + (", …" if len(unpublished) > 6 else ""),
                page="/publish",
            )
        )
    changed = [b for b in r.buildings if b.published == "changed"]
    if changed:
        r.attention.append(
            Attention(
                about="model",
                count=len(changed),
                text=("building" if len(changed) == 1 else "buildings")
                + " with changes not yet published",
                page="/publish",
            )
        )

    # --- what wants a person: point data ---------------------------------------
    failing = [d for d in devices.values() if d.status == "fail"]
    if failing:
        r.attention.append(
            Attention(
                about="point data",
                count=len(failing),
                text=f"{'device' if len(failing) == 1 else 'devices'} failing",
                detail="not answering, or bound points gone quiet",
                page="/datasources",
                blocking=True,
            )
        )
    unknown = [d for d in devices.values() if d.status == "unknown"]
    if unknown:
        r.attention.append(
            Attention(
                about="point data",
                count=len(unknown),
                text=f"{'device' if len(unknown) == 1 else 'devices'} never checked",
                detail="ping them from Data sources",
                page="/datasources",
            )
        )
    _quiet_sources(conn, synced.values(), r)
    if unplaced_points:
        r.attention.append(
            Attention(
                about="point data",
                count=unplaced_points,
                text=f"{'point' if unplaced_points == 1 else 'points'} on equipment in no building",
                page="/mechanical",
            )
        )
    for n in acquisition.nodes(conn, count=False).nodes:
        r.nodes.append(
            HomeNode(
                code=n.code,
                label=n.label,
                devices=n.connections,
                bound_points=n.bound_points,
                last_sample_at=n.last_sample_at,
                sampling=n.sampling,
            )
        )
        if n.bound_points and not n.sampling:
            r.attention.append(
                Attention(
                    about="point data",
                    count=n.bound_points,
                    text=f"node {n.code}: no samples in 24 hours",
                    detail=f"{_plural(n.bound_points, 'bound point')} should be sampling",
                    page="/settings",
                    blocking=True,
                )
            )
        # a node that fetches its own configs (0.18.0) and has stopped doing so, or failed
        if n.config == "error":
            r.attention.append(
                Attention(
                    about="point data",
                    count=1,
                    text=f"node {n.code}: could not apply its device configs",
                    detail=n.config_error or "the node reported an error",
                    page="/settings",
                    blocking=True,
                )
            )
        elif n.config == "behind" and _quiet(n.config_checked_at):
            r.attention.append(
                Attention(
                    about="point data",
                    count=1,
                    text=f"node {n.code}: has stopped fetching its device configs",
                    detail="newly bound points are not polled until it does: "
                    "check the plenum-node-sync service on the node",
                    page="/settings",
                    blocking=True,
                )
            )
    return r


def _quiet(checked_at) -> bool:
    """True when a node that syncs has not asked for its configs for a while
    (it asks every half minute by default)."""
    from datetime import UTC, datetime, timedelta

    return checked_at is None or datetime.now(UTC) - checked_at > timedelta(minutes=10)
