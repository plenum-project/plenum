"""Publishing the model to the data foundation (docs/publish.md).

A person publishes one building's area, or the building list. Nothing here
runs on a schedule and nothing mirrors the model: what is being built and
not yet published never reaches a reader.

What a publish does:

1. builds the rows for that building and area from the model;
2. keeps them in Postgres (`published_row`) in place of that building and
   area's previous rows;
3. reloads the store's tables from everything kept, each in one atomic swap.

Step 3 is from what is kept, never from the model, so the store always holds
exactly the publishes that were made. It is also why a store that was
emptied or rebuilt comes back with any publish.

"Changed since the last publish" is not a timestamp: the rows the model
would publish now are hashed and compared with the hash of what was
published.

0.14.0 publishes the building list and the spatial area. Mechanical and
utilities follow in their own versions.

0.19.0: a building's points are one more area (`points`), with one
difference. Its first publish is the switch that starts the building's point
data (`ops.stream.start_streaming`); `publish` only publishes a change to
points that were started. What each point has had sent is `point_stream`,
kept in step here whenever the area is written.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum import __version__
from plenum.keystore import MasterKeyError
from plenum.ops import credentials as credential_ops
from plenum.ops import jobs, model_stamp
from plenum.ops.edit import Ambiguous, _resolve
from plenum.ops.results import Result, Sample
from plenum.ops.settings import get_setting, set_setting
from plenum.publish import design
from plenum.publish.clickhouse import ClickHouseStore, Store, StoreCheck, StoreError

# --- how the store is reached ---------------------------------------------------

CREDENTIAL = "analytics-store"
SOURCE_KIND = "analytics-store"
_KEYS = ("host", "port", "database", "username", "secure")
DEFAULT_PORT = 8123
DEFAULT_DATABASE = "plenum"
_DB_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_LOCK = 0x706C6E6D  # one publish at a time (pg advisory lock; "plnm")

ZONE_CLASSES = (
    "https://w3id.org/rec#HVACZone",
    "https://brickschema.org/schema/Brick#HVAC_Zone",
)


@dataclass
class StoreSettings(Result):
    host: str | None = None
    port: int = DEFAULT_PORT
    database: str = DEFAULT_DATABASE
    username: str | None = None
    secure: bool = False
    password_set: bool = False
    # how many days Postgres keeps a sample once it is in the store (0.19.0)
    sample_days: int = 90
    configured: bool = False  # everything a publish needs is there
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def store_settings(conn: psycopg.Connection) -> StoreSettings:
    s = StoreSettings()
    got = {k: get_setting(conn, f"publish.{k}") for k in _KEYS}
    s.host = got["host"] or None
    s.port = int(got["port"]) if (got["port"] or "").isdigit() else DEFAULT_PORT
    s.database = got["database"] or DEFAULT_DATABASE
    s.username = got["username"] or None
    s.secure = got["secure"] == "on"
    days = get_setting(conn, "publish.sample_days") or ""
    s.sample_days = int(days) if days.isdigit() and int(days) > 0 else 90
    with conn.cursor() as cur:
        cur.execute("select 1 from credential where name = %s", (CREDENTIAL,))
        s.password_set = cur.fetchone() is not None
    s.configured = bool(s.host and s.username and s.password_set)
    conn.rollback()
    return s


def set_store_settings(
    conn: psycopg.Connection,
    host: str,
    username: str,
    port: int = DEFAULT_PORT,
    database: str = DEFAULT_DATABASE,
    secure: bool = False,
    password: str | None = None,
    actor: str | None = None,
    sample_days: int | None = None,
) -> StoreSettings:
    """Where Plenum publishes. The password goes to the credential store and
    is never read back; leave it out to keep the one already there."""
    problems: list[str] = []
    host, username, database = (host or "").strip(), (username or "").strip(), database.strip()
    if not host or re.search(r"[\s/]", host):
        problems.append("the host is a name or an address, with no http:// and no path")
    if not username:
        problems.append("the account name is empty")
    if not 1 <= int(port) <= 65535:
        problems.append("the port is a number from 1 to 65535")
    if not _DB_NAME.match(database):
        problems.append("the database name is letters, digits and _ only")
    if sample_days is not None and not 1 <= int(sample_days) <= 3650:
        problems.append("the days Plenum keeps a sample is a number from 1 to 3650")
    if problems:
        s = store_settings(conn)
        s.problems = problems
        return s
    if password:
        w = credential_ops.set_credential(
            conn,
            CREDENTIAL,
            password,
            kind="login",
            username=username,
            description="The data foundation Plenum publishes to",
            actor=actor,
            source_kind=SOURCE_KIND,
        )
        if w.problems:
            s = store_settings(conn)
            s.problems = list(w.problems)
            return s
    values = {
        "host": host,
        "port": str(int(port)),
        "database": database,
        "username": username,
        "secure": "on" if secure else "off",
    }
    if sample_days is not None:
        values["sample_days"] = str(int(sample_days))
    for k, v in values.items():
        set_setting(conn, f"publish.{k}", v)
    return store_settings(conn)


def open_store(conn: psycopg.Connection, actor: str | None = None) -> Store:
    """The store, connected. Raises StoreError with what to do when it is
    not set up or does not answer."""
    s = store_settings(conn)
    if not s.configured:
        raise StoreError("the data foundation is not set up yet (Settings, Data foundation)")
    try:
        secret = credential_ops.resolve(conn, CREDENTIAL, "publish", actor=actor)
    except (LookupError, MasterKeyError) as exc:
        raise StoreError(f"the store's password cannot be read: {exc}") from exc
    return ClickHouseStore.connect(
        s.host, s.port, s.username, secret.secret, s.database, secure=s.secure
    )


def test_store(conn: psycopg.Connection, actor: str | None = None) -> StoreCheck:
    """Can Plenum publish with the settings as saved."""
    try:
        store = open_store(conn, actor)
    except StoreError as exc:
        return StoreCheck(problems=[str(exc)])
    try:
        return store.check()
    finally:
        store.close()


test_store.__test__ = False  # not a pytest test, whatever its name


# --- what a building's rows are -------------------------------------------------


@dataclass
class _Detail:
    code: str | None = None  # its id in the owner's space records
    ids: list[tuple[str, str, bool]] = field(default_factory=list)  # system, value, spatial
    attrs: dict[str, tuple[Any, str | None]] = field(default_factory=dict)  # key -> value, unit
    aliases: list[str] = field(default_factory=list)
    space_type: str | None = None


@dataclass
class _Node:
    id: str
    parent: str | None
    name: str
    curie: str
    label: str
    iri: str


@dataclass
class _Scope:
    """One building's area (or the building list) as rows, by table. A table
    whose name starts with `_` is kept in Postgres only: what a store table
    is worked out from when the store is loaded."""

    rows: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    items: int = 0
    building: tuple[str, str | None, str] | None = None  # id, code, name
    area: str = "spatial"

    def add(self, table: str, row: dict[str, Any]) -> None:
        self.rows.setdefault(table, []).append(row)

    @property
    def counts(self) -> dict[str, int]:
        return {
            t: len(rows) for t, rows in sorted(self.rows.items()) if rows and not t.startswith("_")
        }

    @property
    def count(self) -> int:
        return sum(self.counts.values())

    def hash(self) -> str:
        body = {
            t: sorted(json.dumps(r, sort_keys=True, default=str) for r in rows)
            for t, rows in sorted(self.rows.items())
            if rows
        }
        raw = json.dumps({"design": design.AREA_VERSION[self.area], "rows": body}, sort_keys=True)
        return hashlib.sha256(raw.encode()).hexdigest()


def _class_set(cur: psycopg.Cursor, curie: str) -> list[str]:
    """A class, everything that is a kind of it, and the older names for them."""
    cur.execute(
        """
        with recursive c as (
            select iri from brick_class where curie = %s
            union
            select s.class_iri from brick_subclass s join c on s.parent_iri = c.iri
        )
        select iri from c
        union
        select iri from brick_class where replaced_by in (select iri from c)
        """,
        (curie,),
    )
    return [r[0] for r in cur.fetchall()]


def _details(cur: psycopg.Cursor, ids: list[str]) -> dict[str, _Detail]:
    out = {i: _Detail() for i in ids}
    if not ids:
        return out
    cur.execute(
        "select i.entity_id::text, i.source_system, i.external_id, s.kind = 'spatial' "
        "from identifier i join source_system s on s.code = i.source_system "
        "where i.entity_id = any(%s::uuid[]) order by i.source_system, i.external_id",
        (ids,),
    )
    for eid, system, value, spatial in cur.fetchall():
        d = out[eid]
        d.ids.append((system, value, spatial))
        if spatial and d.code is None:
            d.code = value
    cur.execute(
        "select entity_id::text, key, value, coalesce(resolve_unit(unit), unit) "
        "from attribute_current where entity_id = any(%s::uuid[])",
        (ids,),
    )
    for eid, key, value, unit in cur.fetchall():
        out[eid].attrs[key] = (value, unit)
    cur.execute(
        "select entity_id::text, name from alt_name where entity_id = any(%s::uuid[]) "
        "order by name",
        (ids,),
    )
    for eid, name in cur.fetchall():
        out[eid].aliases.append(name)
    cur.execute(
        "select id::text, space_type from location where id = any(%s::uuid[]) "
        "and space_type is not null",
        (ids,),
    )
    for eid, space_type in cur.fetchall():
        out[eid].space_type = space_type
    return out


def _labels(cur: psycopg.Cursor) -> dict[str, str]:
    cur.execute("select key, label from attribute_def")
    return dict(cur.fetchall())


def _take_text(d: _Detail, key: str, used: set[str]) -> str | None:
    v = d.attrs.get(key)
    if v is None or isinstance(v[0], (dict, list, bool)) or v[0] is None:
        return None
    used.add(key)
    return str(v[0])


def _take_number(d: _Detail, key: str, used: set[str]) -> float | None:
    v = d.attrs.get(key)
    if v is None or isinstance(v[0], bool):
        return None
    try:
        n = float(v[0])
    except (TypeError, ValueError):
        return None  # not a number: it stays a row in `attribute`, as written
    used.add(key)
    return n


def _split(value: Any) -> tuple[str | None, float | None]:
    if isinstance(value, bool):
        return ("true" if value else "false", None)
    if isinstance(value, (int, float)):
        return (None, float(value))
    if isinstance(value, str):
        return (value, None)
    return (json.dumps(value, sort_keys=True), None)


def _attribute_rows(
    scope: _Scope, eid: str, name: str, d: _Detail, used: set[str], labels: dict[str, str]
) -> None:
    for key in sorted(d.attrs):
        if key in used:
            continue
        value, unit = d.attrs[key]
        if value is None:
            continue
        text, number = _split(value)
        scope.add(
            "attribute",
            {
                "entity_id": eid,
                "entity_name": name,
                "key": key,
                "label": labels.get(key) or key.replace("_", " ").capitalize(),
                "value_text": text,
                "value_number": number,
                "unit": unit if number is not None else None,
            },
        )
    if d.space_type:
        scope.add(
            "attribute",
            {
                "entity_id": eid,
                "entity_name": name,
                "key": "space_type",
                "label": "Space type",
                "value_text": d.space_type,
                "value_number": None,
                "unit": None,
            },
        )


def _lookup_rows(
    scope: _Scope,
    eid: str,
    kind: str,
    name: str,
    d: _Detail,
    building_id: str | None,
    building_code: str | None,
) -> None:
    seen: set[tuple[str, str]] = set()

    def add(text: str, text_kind: str) -> None:
        text = (text or "").strip()
        if not text or (text.lower(), text_kind) in seen:
            return
        seen.add((text.lower(), text_kind))
        scope.add(
            "lookup",
            {
                "text": text,
                "text_lower": text.lower(),
                "text_kind": text_kind,
                "item_id": eid,
                "item_kind": kind,
                "item_name": name,
                "building_id": building_id,
                "building_code": building_code,
            },
        )

    add(name, "name")
    for alias in d.aliases:
        add(alias, "alias")
    for system, value, spatial in d.ids:
        add(value, "code" if spatial else system)


def _entity_row(
    scope: _Scope,
    n: _Node,
    kind: str,
    building_id: str | None,
    building_code: str | None,
) -> None:
    scope.add(
        "entity",
        {
            "entity_id": n.id,
            "entity_name": n.name,
            "kind": kind,
            "class_id": n.curie,
            "class_label": n.label,
            "building_id": building_id,
            "building_code": building_code,
            "area": "spatial",
        },
    )
    scope.items += 1


def _class_rows(cur: psycopg.Cursor, scopes: list[_Scope], used: list[set[str]]) -> None:
    """Every type a scope uses and every type above it."""
    every = sorted(set().union(*used)) if used else []
    if not every:
        return
    cur.execute(
        """
        with recursive up as (
            select iri as start, iri from brick_class where iri = any(%s)
            union
            select up.start, s.parent_iri from up join brick_subclass s on s.class_iri = up.iri
        )
        select up.start, b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')),
               b.definition,
               (select min(pb.curie) from brick_subclass s
                  join brick_class pb on pb.iri = s.parent_iri
                 where s.class_iri = b.iri and not pb.deprecated)
        from up join brick_class b on b.iri = up.iri
        order by b.curie
        """,
        (every,),
    )
    found = cur.fetchall()
    from plenum.s223.export import classes_of

    # each type's 223 class (0.36.0); none until a 223 release is loaded
    cur.execute(
        "select b.curie, b.iri from brick_class b where b.curie = any(%s)", ([r[1] for r in found],)
    )
    iri_of = dict(cur.fetchall())
    s223 = classes_of(cur, sorted(iri_of.values()))
    by_start: dict[str, list[dict[str, Any]]] = {}
    for start, curie, label, definition, parent in found:
        prefix = curie.split(":", 1)[0]
        by_start.setdefault(start, []).append(
            {
                "class_id": curie,
                "class_label": label,
                "definition": definition,
                "parent_class_id": parent,
                "origin": prefix if prefix in ("brick", "rec") else "owner",
                "s223_class_id": (
                    "s223:" + s223[iri_of[curie]][0].rpartition("#")[2]
                    if iri_of.get(curie) in s223
                    else None
                ),
            }
        )
    for scope, iris in zip(scopes, used, strict=True):
        rows = {r["class_id"]: r for iri in iris for r in by_start.get(iri, [])}
        scope.rows["class"] = [rows[k] for k in sorted(rows)]


def _building_list(cur: psycopg.Cursor) -> _Scope:
    """The building list: every building, and the sites above them."""
    buildings = _class_set(cur, "rec:Building")
    sites = set(_class_set(cur, "rec:Site"))
    cur.execute(
        """
        with recursive top as (
            select l.id, l.parent_id from location l join entity e on e.id = l.id
            where l.parent_id is null and e.origin <> 'operator-removed'
            union all
            select l.id, l.parent_id
            from location l
            join entity e on e.id = l.id
            join top t on l.parent_id = t.id
            join entity pe on pe.id = t.id
            where e.origin <> 'operator-removed' and pe.brick_class <> all(%(b)s)
        )
        select t.id::text, t.parent_id::text, e.name, b.curie,
               coalesce(b.label, replace(b.local_name, '_', ' ')), e.brick_class
        from top t join entity e on e.id = t.id join brick_class b on b.iri = e.brick_class
        where e.brick_class <> all(%(z)s)
        order by e.name, t.id
        """,
        {"b": buildings, "z": list(ZONE_CLASSES)},
    )
    nodes = {r[0]: _Node(*r) for r in cur.fetchall()}
    details = _details(cur, list(nodes))
    labels = _labels(cur)
    scope = _Scope(area=design.BUILDING_LIST)
    is_building = set(buildings)

    def site_of(n: _Node) -> _Node | None:
        p = nodes.get(n.parent) if n.parent else None
        while p is not None and p.iri not in sites:
            p = nodes.get(p.parent) if p.parent else None
        return p

    for n in nodes.values():
        d = details[n.id]
        parent = nodes.get(n.parent) if n.parent else None
        if n.iri in is_building:
            used: set[str] = set()
            site = site_of(n)
            line1 = _take_text(d, "address_line_1", used)
            line2 = _take_text(d, "address_line_2", used)
            gross = _take_number(d, "gross_area", used)
            year = _take_number(d, "year_built", used)
            scope.add(
                "building",
                {
                    "building_id": n.id,
                    "building_code": d.code,
                    "building_name": n.name,
                    "site_id": site.id if site else None,
                    "site_code": details[site.id].code if site else None,
                    "site_name": site.name if site else None,
                    "address": ", ".join(x for x in (line1, line2) if x) or None,
                    "city": _take_text(d, "city", used),
                    "region": _take_text(d, "region", used),
                    "postal_code": _take_text(d, "postal_code", used),
                    "country": _take_text(d, "country", used),
                    "latitude": _take_number(d, "latitude", used),
                    "longitude": _take_number(d, "longitude", used),
                    "time_zone": _take_text(d, "tz", used),
                    "primary_function": _take_text(d, "primary_function", used),
                    "gross_area": gross,
                    "area_unit": d.attrs["gross_area"][1] if gross is not None else None,
                    "year_built": int(year) if year is not None else None,
                },
            )
            _entity_row(scope, n, "building", n.id, d.code)
            _attribute_rows(scope, n.id, n.name, d, used, labels)
            _lookup_rows(scope, n.id, "building", n.name, d, n.id, d.code)
            own = (n.id, d.code)
        else:
            _entity_row(scope, n, "site", None, None)
            _attribute_rows(scope, n.id, n.name, d, set(), labels)
            _lookup_rows(scope, n.id, "site", n.name, d, None, None)
            own = (None, None)
        if parent is not None:
            scope.add(
                "relationship",
                {
                    "subject_id": n.id,
                    "subject_name": n.name,
                    "predicate": "isPartOf",
                    "object_id": parent.id,
                    "object_name": parent.name,
                    "subject_building_id": own[0],
                    "subject_building_code": own[1],
                    "object_building_id": None,
                    "object_building_code": None,
                },
            )
    _class_rows(cur, [scope], [{n.iri for n in nodes.values()}])
    return scope


def _spatial(cur: psycopg.Cursor, building_ids: list[str]) -> dict[str, _Scope]:
    """Each building's spatial area: its floors and every space below them."""
    out: dict[str, _Scope] = {}
    if not building_ids:
        return out
    levels = set(_class_set(cur, "rec:Level"))
    cur.execute(
        """
        with recursive sub as (
            select l.id, l.parent_id, l.id as building_id
            from location l where l.id = any(%(ids)s::uuid[])
            union all
            select l.id, l.parent_id, s.building_id
            from location l
            join entity e on e.id = l.id
            join sub s on l.parent_id = s.id
            where e.origin <> 'operator-removed' and e.brick_class <> all(%(z)s)
        )
        select s.building_id::text, s.id::text, s.parent_id::text, e.name, b.curie,
               coalesce(b.label, replace(b.local_name, '_', ' ')), e.brick_class
        from sub s join entity e on e.id = s.id join brick_class b on b.iri = e.brick_class
        order by e.name, s.id
        """,
        {"ids": building_ids, "z": list(ZONE_CLASSES)},
    )
    trees: dict[str, dict[str, _Node]] = {b: {} for b in building_ids}
    for bid, *rest in cur.fetchall():
        trees[bid][rest[0]] = _Node(*rest)
    details = _details(cur, [i for t in trees.values() for i in t])
    labels = _labels(cur)
    used_classes: list[set[str]] = []
    for bid in building_ids:
        nodes = trees[bid]
        scope = out[bid] = _Scope()
        used_classes.append(set())
        b = nodes.get(bid)
        if b is None:
            continue
        bcode = details[bid].code
        scope.building = (bid, bcode, b.name)

        def floor_of(n: _Node, nodes: dict[str, _Node] = nodes, bid: str = bid) -> _Node | None:
            p = nodes.get(n.parent) if n.parent else None
            while p is not None and p.id != bid and p.iri not in levels:
                p = nodes.get(p.parent) if p.parent else None
            return p if p is not None and p.id != bid else None

        for n in nodes.values():
            if n.id == bid:
                continue
            d = details[n.id]
            used_classes[-1].add(n.iri)
            used: set[str] = set()
            if n.iri in levels:
                kind = "floor"
            else:
                kind = "room"
                floor = floor_of(n)
                area = _take_number(d, "area", used)
                scope.add(
                    "room",
                    {
                        "room_id": n.id,
                        "room_code": d.code,
                        "room_name": n.name,
                        "class_id": n.curie,
                        "class_label": n.label,
                        "building_id": bid,
                        "building_code": bcode,
                        "building_name": b.name,
                        "floor_id": floor.id if floor else None,
                        "floor_code": details[floor.id].code if floor else None,
                        "floor_name": floor.name if floor else None,
                        "room_area": area,
                        "area_unit": d.attrs["area"][1] if area is not None else None,
                    },
                )
            _entity_row(scope, n, kind, bid, bcode)
            _attribute_rows(scope, n.id, n.name, d, used, labels)
            _lookup_rows(scope, n.id, kind, n.name, d, bid, bcode)
            parent = nodes.get(n.parent) if n.parent else None
            if parent is not None:
                scope.add(
                    "relationship",
                    {
                        "subject_id": n.id,
                        "subject_name": n.name,
                        "predicate": "isPartOf",
                        "object_id": parent.id,
                        "object_name": parent.name,
                        "subject_building_id": bid,
                        "subject_building_code": bcode,
                        "object_building_id": bid,
                        "object_building_code": bcode,
                    },
                )
    _class_rows(cur, [out[b] for b in building_ids], used_classes)
    return out


# --- the state of every building ------------------------------------------------


@dataclass
class AreaState:
    status: str = "never"  # never | changed | current
    publish_no: int | None = None
    published_at: dt.datetime | None = None
    published_by: str | None = None
    items: int | None = None  # what the last publish wrote
    blocked: str | None = None  # why it cannot be published yet
    count: int = 0  # what the model holds now: floors and rooms, or equipment and the like


@dataclass
class PointsState(AreaState):
    """A building's point data. `status` is the area's, as for the others:
    never (not started), current, or changed (a point bound, changed or
    removed since; it waits for a person). `count` is its bound points."""

    streaming: bool = False  # the job is copying its samples now
    started_at: dt.datetime | None = None
    started_by: str | None = None
    stopped_at: dt.datetime | None = None
    stopped_by: str | None = None
    newest_sent: dt.datetime | None = None  # the newest sample in the store (UTC)
    last_run_at: dt.datetime | None = None
    last_error: str | None = None  # why the job's last pass sent nothing
    flowing: int = 0  # points whose samples are being sent
    waiting: int = 0  # bound points that are not: new, or changed in what their numbers mean
    removed: int = 0  # published points that are gone from the model; their samples stay


@dataclass
class BuildingState:
    id: str
    name: str
    code: str | None
    site: str | None
    hidden: bool
    spatial: AreaState = field(default_factory=AreaState)
    mechanical: AreaState = field(default_factory=AreaState)
    utilities: AreaState = field(default_factory=AreaState)
    wiki: AreaState = field(default_factory=AreaState)  # its wiki page (0.15.0)
    points: PointsState = field(default_factory=PointsState)  # point data (0.19.0)


@dataclass
class LogEntry:
    publish_no: int
    published_at: dt.datetime
    published_by: str | None
    building: str | None
    area: str
    rows: int


@dataclass
class PublishStatus(Result):
    store: StoreSettings = field(default_factory=StoreSettings)
    design_version: int = design.DESIGN_VERSION
    building_list: AreaState = field(default_factory=AreaState)
    building_count: int = 0
    buildings: list[BuildingState] = field(default_factory=list)
    # equipment, zones, loops and meters that are in no building, so in no publish
    unplaced: dict[str, list[str]] = field(default_factory=dict)
    # building totals formed by adding several meters, in words: right for two
    # services, double for two meters on one line. Said before a person publishes.
    added: list[str] = field(default_factory=list)
    # buildings whose own record (name, address, gross area, aliases) the
    # store does not hold as the model has it: what "publish all" would send
    records_changed: int = 0
    log: list[LogEntry] = field(default_factory=list)


def _current(cur: psycopg.Cursor) -> dict[tuple[str | None, str], tuple]:
    cur.execute(
        "select building_id::text, area, publish_no, published_at, published_by, items, "
        "content_hash from publish where current"
    )
    return {(r[0], r[1]): r[2:] for r in cur.fetchall()}


def _state(current: tuple | None, now_hash: str | None) -> AreaState:
    if current is None:
        return AreaState()
    no, at, by, items, was = current
    return AreaState(
        status="current" if now_hash == was else "changed",
        publish_no=no,
        published_at=at,
        published_by=by,
        items=items,
    )


def _wiki(cur: psycopg.Cursor, building_ids: list[str]) -> dict[str, _Scope]:
    """The wiki area of each building that has a page: one row, the page."""
    out: dict[str, _Scope] = {}
    if not building_ids:
        return out
    cur.execute(
        "select w.building_id::text, e.name, w.text, w.revision, w.updated_at, w.updated_by "
        "from wiki_page w join entity e on e.id = w.building_id "
        "where w.building_id = any(%s::uuid[])",
        (building_ids,),
    )
    pages = cur.fetchall()
    details = _details(cur, [p[0] for p in pages])
    for bid, name, text, revision, at, by in pages:
        scope = out[bid] = _Scope(area=design.WIKI)
        code = details[bid].code
        scope.building = (bid, code, name)
        scope.items = 1
        scope.add(
            design.WIKI,
            {
                "building_id": bid,
                "building_code": code,
                "building_name": name,
                "page": text,
                "revision": revision,
                "updated_at": at.astimezone(dt.UTC).isoformat(),
                "updated_by": by,
            },
        )
    return out


def publish_status(conn: psycopg.Connection) -> PublishStatus:
    """Every building and what of it is published: never, changed since, or
    up to date. The building list has its own state.

    What depends on the model alone (every area of every building built
    again and compared with what was published) is kept until the model
    changes (0.28.2, `model_stamp`). The store's settings and how the send
    of each building's samples stands are read on every call: the send job
    writes those every few minutes."""
    r, setups = model_stamp.kept(conn, "publish_status", lambda: _model_status(conn))
    r.store = store_settings(conn)
    with conn.cursor() as cur:
        streams = _streams(cur)
        for b in r.buildings:
            _stream_state(b.points, streams.get(b.id), setups.get(b.id, {}))
    conn.rollback()
    return r


def _model_status(conn: psycopg.Connection) -> tuple[PublishStatus, dict[str, dict[str, str]]]:
    """`publish_status` without the store and the send: the part that only a
    change to the model changes. With it, each building's points as they
    would be published now, which the send's state is read against."""
    r = PublishStatus()
    with conn.cursor() as cur:
        current = _current(cur)
        listed = _building_list(cur)
        r.building_list = _state(current.get((None, design.BUILDING_LIST)), listed.hash())
        r.records_changed = _records_changed(listed, _list_in_store(cur))
        rows = listed.rows.get("building", [])
        ids = [b["building_id"] for b in rows]
        r.building_count = len(ids)
        cur.execute(
            """
            with recursive sub as (
                select l.id, l.id as building_id from location l where l.id = any(%(ids)s::uuid[])
                union all
                select l.id, s.building_id from location l
                join entity e on e.id = l.id join sub s on l.parent_id = s.id
                where e.origin <> 'operator-removed' and e.brick_class <> all(%(z)s)
            )
            select building_id::text, count(*) - 1, location_hidden(building_id)
            from sub group by building_id
            """,
            {"ids": ids, "z": list(ZONE_CLASSES)},
        )
        facts = {row[0]: (row[1], row[2]) for row in cur.fetchall()}
        now = _spatial(cur, [i for i in ids if (i, "spatial") in current])
        mech = publish_mechanical.load(cur, [i for i in ids if (i, "mechanical") in current])
        r.unplaced = {
            k: v
            for k, v in (
                ("equipment", mech.unplaced.equipment),
                ("zones", mech.unplaced.zones),
                ("loops", mech.unplaced.loops),
            )
            if v
        }
        util = publish_utilities.load(cur, [i for i in ids if (i, "utilities") in current])
        r.unplaced |= util.unplaced
        r.added = publish_utilities.added(conn)
        pages = _wiki(cur, ids)
        pts = publish_points.load(cur, [i for i in ids if (i, design.POINTS) in current])
        if pts.unplaced:
            r.unplaced["points"] = pts.unplaced
        for b in rows:
            bid = b["building_id"]
            rooms, hidden = facts.get(bid, (0, False))
            spatial = _state(current.get((bid, "spatial")), now[bid].hash() if bid in now else None)
            spatial.count = rooms
            scope = mech.scopes.get(bid)
            mechanical = _state(current.get((bid, "mechanical")), scope.hash() if scope else None)
            mechanical.count = mech.counts.get(bid, 0)
            uscope = util.scopes.get(bid)
            utilities = _state(current.get((bid, "utilities")), uscope.hash() if uscope else None)
            utilities.count = util.counts.get(bid, 0)
            mechanical.blocked = utilities.blocked = (
                "publish this building's spatial area first" if spatial.status == "never" else None
            )
            # a page taken down after it was published reads as changed: the
            # store still holds it until a person publishes the wiki area again
            page = pages.get(bid)
            wiki = _state(
                current.get((bid, design.WIKI)), (page or _Scope(area=design.WIKI)).hash()
            )
            wiki.count = 1 if page else 0
            if page is None and wiki.status == "never":
                wiki.blocked = "this building has no wiki page"
            pscope = pts.scopes.get(bid)
            points = PointsState(
                **vars(_state(current.get((bid, design.POINTS)), pscope.hash() if pscope else None))
            )
            points.count = pts.counts.get(bid, 0)
            if points.status == "never":
                # it waits for the areas its points' owners are in, and no other
                published = {
                    a for a in ("spatial", "mechanical", "utilities") if (bid, a) in current
                }
                wait = pts.waits_for(bid, published)
                if wait:
                    points.blocked = f"publish this building's {wait} area first"
            r.buildings.append(
                BuildingState(
                    id=bid,
                    name=b["building_name"],
                    code=b["building_code"],
                    site=b["site_name"],
                    hidden=bool(hidden),
                    spatial=spatial,
                    mechanical=mechanical,
                    utilities=utilities,
                    wiki=wiki,
                    points=points,
                )
            )
        cur.execute(
            "select publish_no, published_at, published_by, building_name, area, row_count "
            "from publish order by publish_no desc limit 25"
        )
        r.log = [LogEntry(*row) for row in cur.fetchall()]
    conn.rollback()
    return r, dict(pts.setups)


def _streams(cur: psycopg.Cursor) -> dict[str, tuple[tuple, dict[str, str], int]]:
    """Each started building's switch, what its current points were published
    as (point -> setup hash), and how many published points are gone."""
    cur.execute(
        "select building_id::text, streaming, started_at, started_by, stopped_at, stopped_by, "
        "newest_sent, last_run_at, last_error from point_stream_building"
    )
    out: dict[str, tuple[tuple, dict[str, str], int]] = {
        r[0]: (r[1:], {}, 0) for r in cur.fetchall()
    }
    cur.execute(
        "select building_id::text, point_id::text, setup_hash, removed_at is not null "
        "from point_stream"
    )
    for bid, pid, setup, removed in cur.fetchall():
        if bid not in out:
            continue
        switch, published, gone = out[bid]
        if removed:
            out[bid] = (switch, published, gone + 1)
        else:
            published[pid] = setup
    return out


def _stream_state(
    s: PointsState, stream: tuple[tuple, dict[str, str], int] | None, now: dict[str, str]
) -> None:
    if stream is None:
        return
    switch, published, s.removed = stream
    (
        s.streaming,
        s.started_at,
        s.started_by,
        s.stopped_at,
        s.stopped_by,
        newest,
        s.last_run_at,
        s.last_error,
    ) = switch
    s.newest_sent = newest.replace(tzinfo=dt.UTC) if newest else None
    s.flowing = sum(published.get(p) == h for p, h in now.items())
    s.waiting = len(now) - s.flowing


# --- publishing -----------------------------------------------------------------


@dataclass
class PublishResult(Result):
    action: str = "publish"
    area: str = ""
    target: Sample | None = None  # the building; none for the building list
    committed: bool = False
    publish_no: int | None = None
    changed: bool = True  # false: the model is what was last published
    items: int = 0
    rows: dict[str, int] = field(default_factory=dict)  # by table, this publish's own
    tables: dict[str, int] = field(default_factory=dict)  # by table, in the store after it
    dropped: list[str] = field(default_factory=list)  # buildings no longer in the model
    # a spatial or wiki publish that also made the building's own record current (0.14.5)
    record: bool = False
    # a wiki publish of a page that was taken down: the store no longer holds one
    withdrawn: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# What makes a row the same row, where one thing can be in two publishes (a
# meter that measures two buildings is in both; a type is used everywhere).
# The store keeps the one from the later publish.
_ONE_ROW_PER = {
    "class": ("class_id",),
    "meter": ("meter_id",),
    "meter_measures": ("meter_id", "measured_id"),
    "equipment": ("equipment_id",),
    "loop": ("loop_id",),  # a campus loop: published by each building it reaches
    "loop_member": ("loop_id", "equipment_id"),
    "entity": ("entity_id",),
    "relationship": ("subject_id", "predicate", "object_id"),
    "attribute": ("entity_id", "key"),
    "lookup": ("text_lower", "text_kind", "item_id"),
    "point": ("point_id",),
    "device": ("device_id",),  # one with points in two buildings is published by both
}


def _worked_out(cur: psycopg.Cursor, name: str) -> list[dict[str, Any]]:
    """The two tables that say what is published, from the publishes themselves."""
    if name == "publish_log":
        cur.execute(
            "select publish_no, published_at, published_by, building_id::text, building_code, "
            "area, plenum_version, design_version, row_count from publish order by publish_no"
        )
        names = design.BY_NAME[name].column_names
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]
    if name == "coverage":
        cur.execute(
            """
            select r.row->>'building_id', r.row->>'building_code', r.row->>'building_name',
                   a.area, p.publish_no, p.published_at, p.items
            from published_row r
            join publish l on l.publish_no = r.publish_no and l.current and l.area = %s
            cross join unnest(%s::text[]) with ordinality as a(area, n)
            left join publish p on p.current and p.area = a.area
                               and p.building_id::text = r.row->>'building_id'
            where r.table_name = 'building'
            order by r.row->>'building_name', r.row->>'building_id', a.n
            """,
            (design.BUILDING_LIST, list(design.AREAS)),
        )
        return [
            {
                "building_id": bid,
                "building_code": code,
                "building_name": name,
                "area": area,
                "status": "published" if no is not None else "not published",
                "publish_no": no,
                "published_at": at,
                "items": items,
            }
            for bid, code, name, area, no, at, items in cur.fetchall()
        ]
    raise KeyError(name)


def _store_tables(cur: psycopg.Cursor) -> dict[str, list[dict[str, Any]]]:
    """What every table holds in the store: from what is kept, never the model."""
    out: dict[str, list[dict[str, Any]]] = {}
    for table in design.TABLES:
        if table.name in ("serves", "building_total", "device_serves", "coverage", "publish_log"):
            continue
        rows = _kept(cur, table.name)
        if table.name == "point":
            # a point that is gone keeps its row for as long as its samples
            # are in the store; one that came back is the current row again
            cur.execute("select row from point_stream where removed_at is not null")
            rows = [r[0] for r in cur.fetchall()] + rows
        key = _ONE_ROW_PER.get(table.name)
        if key:
            rows = list({tuple(row[k] for k in key): row for row in rows}.values())
        out[table.name] = rows
    # a link is in the store when both its ends are: a loop in one building
    # with equipment in another, a meter that measures a chiller whose
    # building's mechanical area is not published yet
    things = {row["entity_id"] for row in out["entity"]}
    equipment = {row["equipment_id"] for row in out["equipment"]}
    out["loop_member"] = [r for r in out["loop_member"] if r["equipment_id"] in equipment]
    out["relationship"] = [
        r for r in out["relationship"] if r["subject_id"] in things and r["object_id"] in things
    ]
    out["meter_measures"] = [r for r in out["meter_measures"] if r["measured_id"] in things]
    out["serves"] = publish_mechanical.serves(
        _kept(cur, publish_mechanical.NODE), _kept(cur, publish_mechanical.EDGE)
    )
    out["device_serves"] = publish_devices.serves(
        out["point"], out["equipment"], out["entity"], out["serves"]
    )
    cur.execute(
        "select building_id::text, building_code, building_name, publish_no from publish "
        "where current and area = 'utilities'"
    )
    published = {r[0]: r[1:] for r in cur.fetchall()}
    out["building_total"] = publish_utilities.totals(out["meter"], out["meter_measures"], published)
    # a meter that measures a building and is not read for its total names
    # the meter that is; a row kept from before 0.14.3 has no is_building_meter,
    # one from before 0.49.1 no is_generation
    left = publish_utilities.not_counted(out["meter"], out["meter_measures"], published)
    out["meter"] = [
        {"is_building_meter": False, "is_generation": False} | row for row in out["meter"]
    ]
    out["meter_measures"] = [
        row
        | dict(
            zip(
                ("counted_in_total", "total_meter_id", "total_meter_name"),
                _counted(row, left, published),
                strict=True,
            )
        )
        for row in out["meter_measures"]
    ]
    out["coverage"] = _worked_out(cur, "coverage")
    out["publish_log"] = _worked_out(cur, "publish_log")
    return out


def _counted(
    row: dict[str, Any],
    left: dict[tuple[str, str], tuple[str | None, str | None]],
    published: dict[str, Any],
) -> tuple[bool | None, str | None, str | None]:
    """counted_in_total, total_meter_id, total_meter_name for one
    meter_measures row. Only a row for a whole building whose utilities area
    is published says yes or no; any other row is null: no total is formed
    from it here."""
    if row["measured_kind"] != "building" or row["measured_id"] not in published:
        return None, None, None
    key = (row["meter_id"], row["measured_id"])
    if key in left:
        return False, *left[key]
    return True, None, None


def _kept(cur: psycopg.Cursor, table_name: str) -> list[dict[str, Any]]:
    """The rows of every current publish for one table, each with its publish."""
    cur.execute(
        "select r.publish_no, r.row from published_row r join publish p using (publish_no) "
        "where p.current and r.table_name = %s order by r.publish_no",
        (table_name,),
    )
    return [row | {"publish_no": no} for no, row in cur.fetchall()]


def _retire(cur: psycopg.Cursor, building_id: str | None, area: str) -> None:
    cur.execute(
        "update publish set current = false where current and area = %s "
        "and building_id is not distinct from %s::uuid returning publish_no",
        (area, building_id),
    )
    old = [r[0] for r in cur.fetchall()]
    if old:
        cur.execute("delete from published_row where publish_no = any(%s)", (old,))


# Which thing a row of the building list is about: what lets one building's
# own record be made current in the list without publishing the rest of it.
_ABOUT = {
    "building": "building_id",
    "entity": "entity_id",
    "attribute": "entity_id",
    "lookup": "item_id",
    "relationship": "subject_id",
}


def _canon(rows: list[dict[str, Any]]) -> list[str]:
    return sorted(json.dumps(r, sort_keys=True, default=str) for r in rows)


def _list_in_store(cur: psycopg.Cursor) -> dict[str, list[dict[str, Any]]] | None:
    """The building list as it was last published, by table; None when never."""
    cur.execute(
        "select r.table_name, r.row from published_row r join publish p using (publish_no) "
        "where p.current and p.area = %s",
        (design.BUILDING_LIST,),
    )
    rows = cur.fetchall()
    if not rows:
        cur.execute("select 1 from publish where current and area = %s", (design.BUILDING_LIST,))
        if cur.fetchone() is None:
            return None
    kept: dict[str, list[dict[str, Any]]] = {}
    for table, row in rows:
        kept.setdefault(table, []).append(row)
    return kept


def _records(rows: dict[str, list[dict[str, Any]]]) -> dict[str, list[str]]:
    """Every row of a building list, under the building or site it is about."""
    by: dict[str, list[str]] = {}
    for table, key in _ABOUT.items():
        for row in rows.get(table, []):
            by.setdefault(row[key], []).append(table + json.dumps(row, sort_keys=True, default=str))
    return {k: sorted(v) for k, v in by.items()}


def _records_changed(listed: _Scope, kept: dict[str, list[dict[str, Any]]] | None) -> int:
    """How many buildings' own records the store does not hold as the model
    has them: new, edited, or gone from the model."""
    buildings = {r["building_id"] for r in listed.rows.get("building", [])}
    now = _records(listed.rows)
    if kept is None:
        return len(buildings)
    was = _records(kept)
    gone = {r["building_id"] for r in kept.get("building", [])} - buildings
    return sum(now.get(b) != was.get(b) for b in buildings) + len(gone)


def _with_record(
    listed: _Scope, kept: dict[str, list[dict[str, Any]]] | None, bid: str
) -> _Scope | None:
    """The building list as the store holds it, with one building's own
    record, and the sites above it, as the model has them now. None when the
    store already holds them so. The other buildings' records are left as
    they were last published: publishing one building does not publish what
    someone is still editing in another."""
    above = {r["subject_id"]: r["object_id"] for r in listed.rows.get("relationship", [])}
    ids = {bid}
    at = bid
    while at in above and above[at] not in ids:
        at = above[at]
        ids.add(at)
    fresh = {t: [r for r in listed.rows.get(t, []) if r[k] in ids] for t, k in _ABOUT.items()}
    old = kept or {}
    if kept is not None and all(
        _canon(fresh[t]) == _canon([r for r in old.get(t, []) if r[k] in ids])
        for t, k in _ABOUT.items()
    ):
        return None
    scope = _Scope(area=design.BUILDING_LIST)
    for t, k in _ABOUT.items():
        rows = [r for r in old.get(t, []) if r[k] not in ids] + fresh[t]
        if rows:
            scope.rows[t] = rows
    classes = {r["class_id"]: r for r in old.get("class", [])}
    classes |= {r["class_id"]: r for r in listed.rows.get("class", [])}
    if classes:
        scope.rows["class"] = [classes[c] for c in sorted(classes)]
    scope.items = len(scope.rows.get("entity", []))
    return scope


def _sync_stream(cur: psycopg.Cursor, bid: str, scope: _Scope, publish_no: int) -> None:
    """`point_stream` after a building's points were written: every published
    point has a row with what it was published as; a point that is no longer
    published keeps its row if any of its samples were sent, marked removed,
    and loses it otherwise. How far each point was sent is not touched."""
    setups = {r["point_id"]: r for r in scope.rows.get(publish_points.SETUP, [])}
    from plenum.ops import virtual

    # a virtual point published as something new is worked out from the start
    virtual.published(cur, {p: s["setup"] for p, s in setups.items()})
    rows = [
        (
            r["point_id"],
            bid,
            setups[r["point_id"]]["setup"],
            json.dumps(r, default=str),
            json.dumps(setups[r["point_id"]].get("keep")),  # the sampling rule; null: every sample
        )
        for r in scope.rows.get("point", [])
    ]
    cur.executemany(
        "insert into point_stream (point_id, building_id, setup_hash, row, keep) "
        "values (%s, %s, %s, %s, nullif(%s::jsonb, 'null')) on conflict (point_id) do update "
        "set building_id = excluded.building_id, setup_hash = excluded.setup_hash, "
        "row = excluded.row, keep = excluded.keep, removed_at = null",
        rows,
    )
    live = [r[0] for r in rows]
    # which adjustment each point's samples are sent under from here on,
    # so earlier ones can be put right later (ops.adjust_history)
    from plenum.ops import adjust_history

    adjust_history.record_settings(cur, bid, live)
    cur.execute(
        "delete from point_stream where building_id = %s and removed_at is null "
        "and sent_through is null and point_id <> all(%s::uuid[])",
        (bid, live),
    )
    at = dt.datetime.now(dt.UTC)
    cur.execute(
        "update point_stream set removed_at = %s, "
        "row = row || jsonb_build_object('removed_at', %s::text, 'publish_no', %s::bigint) "
        "where building_id = %s and removed_at is null and point_id <> all(%s::uuid[])",
        (at, at.isoformat(), publish_no, bid, live),
    )


def _write(cur: psycopg.Cursor, bid: str | None, area: str, scope: _Scope, by: str | None) -> int:
    """One publish into Postgres: the earlier one of the same building and
    area retired, this one's rows kept. The store is loaded by the caller."""
    _retire(cur, bid, area)
    b = scope.building or (None, None, None)
    cur.execute(
        "insert into publish (published_by, building_id, building_code, building_name, "
        "area, plenum_version, design_version, row_count, items, content_hash) "
        "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning publish_no",
        (
            by,
            b[0],
            b[1],
            b[2],
            area,
            __version__,
            design.DESIGN_VERSION,
            scope.count,
            scope.items,
            scope.hash(),
        ),
    )
    no = cur.fetchone()[0]
    with cur.copy("copy published_row (publish_no, table_name, row) from stdin") as cp:
        for table, rows in scope.rows.items():
            for row in rows:
                cp.write_row((no, table, json.dumps(row, default=str)))
    return no


def _stage(
    cur: psycopg.Cursor,
    result: PublishResult,
    area: str,
    building: str | None,
    by: str | None,
    commit: bool,
    start: bool = False,
) -> bool:
    """One publish up to the store: what it would write, and with `commit`
    its rows written to Postgres. False when it is refused (`result.problems`
    says why). The caller loads the store and commits. `start` is the points
    area published by its switch (Start streaming)."""
    current = _current(cur)
    bid = None
    record: _Scope | None = None
    if building is None:
        scope = _building_list(cur)
    else:
        try:
            bid, name, curie = _resolve(cur, building, kinds=("location",))
        except (ValueError, Ambiguous) as exc:
            result.problems.append(str(exc))
            return False
        result.target = Sample(bid, name, curie)
        if (
            cur.execute(
                "select 1 from entity where id = %s and brick_class = any(%s)",
                (bid, _class_set(cur, "rec:Building")),
            ).fetchone()
            is None
        ):
            result.problems.append(f"{name} is not a building")
        elif area in ("mechanical", "utilities") and (bid, "spatial") not in current:
            result.problems.append(f"publish {name}'s spatial area first")
        elif area == design.POINTS and (
            wait := publish_points.load(cur, [bid]).waits_for(
                bid, {a for a in ("spatial", "mechanical", "utilities") if (bid, a) in current}
            )
        ):
            result.problems.append(f"publish {name}'s {wait} area first")
        elif area == design.POINTS and not start and (bid, design.POINTS) not in current:
            result.problems.append(
                f"{name}'s point data has not been started: a person starts it on the "
                "Publish page (Start streaming), or with `plenum publish start`"
            )
        if result.problems:
            return False
        if area == design.POINTS:
            scope = publish_points.load(cur, [bid]).scopes[bid]
            if start and not scope.items:
                result.problems.append(f"{name} has no points bound to a device")
                return False
        elif area == "mechanical":
            scope = publish_mechanical.load(cur, [bid]).scopes[bid]
        elif area == "utilities":
            scope = publish_utilities.load(cur, [bid]).scopes[bid]
        elif area == design.WIKI:
            page = _wiki(cur, [bid]).get(bid)
            if page is None and (bid, design.WIKI) not in current:
                result.problems.append(f"{name} has no wiki page to publish")
                return False
            scope = page or _Scope(area=design.WIKI)
            result.withdrawn = page is None
            if page is not None:
                # a page does not wait for the spatial area: like it, it takes
                # the building's own record along, so a reader can name the building
                record = _with_record(_building_list(cur), _list_in_store(cur), bid)
                result.record = record is not None
        else:
            scope = _spatial(cur, [bid])[bid]
            # a building's spatial area carries the building's own record with
            # it (0.14.5): nobody building one building publishes a list first
            record = _with_record(_building_list(cur), _list_in_store(cur), bid)
            result.record = record is not None
    was = current.get((bid, area))
    result.changed = was is None or was[4] != scope.hash() or record is not None
    result.items = scope.items
    result.rows = scope.counts
    if not commit:
        return True
    if record is not None:
        _write(cur, None, design.BUILDING_LIST, record, by)
    if result.withdrawn:
        # nothing to hold: the building is back to having no published page
        _retire(cur, bid, area)
        return True
    result.publish_no = _write(cur, bid, area, scope, by)
    if area == design.POINTS:
        _sync_stream(cur, bid, scope, result.publish_no)
    if bid is None:
        # a building that left the model leaves the store with the list
        keep = [r["building_id"] for r in scope.rows.get("building", [])]
        cur.execute(
            "select distinct building_id::text, building_name from publish "
            "where current and building_id is not null and building_id <> all(%s::uuid[])",
            (keep,),
        )
        for gone, gone_name in cur.fetchall():
            for a in design.AREAS:
                _retire(cur, gone, a)
            result.dropped.append(gone_name or gone)
    return True


def _publish_said(r: PublishResult, asked: dict) -> dict | None:
    if not r.committed and not (asked.get("commit") and r.problems):
        return None  # a dry run
    return {
        "amount": sum(r.rows.values()),
        "unit": "rows",
        "scope": f"{r.target.name if r.target else 'the building list'}, {r.area}",
        "error": r.problems[0] if r.problems else None,
    }


@jobs.timed("publish", _publish_said)
def publish(
    conn: psycopg.Connection,
    area: str,
    building: str | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    start: bool = False,
) -> PublishResult:
    """Publish the building list (`area="buildings"`) or one building's
    area. A dry run (the default) says what would be written and whether
    anything changed; nothing reaches the store without commit=True.

    A building's spatial area takes the building's own record with it
    (`record`), so the building list is never a step that has to come first.
    Its wiki area (the building's page) does the same and waits for nothing;
    publishing it after the page was taken down takes the page out of the
    store (`withdrawn`).

    `points` publishes a change to a building's points once its point data
    was started; the first publish is the switch (`ops.stream`), which calls
    this with `start`."""
    result = PublishResult(area=area)
    if area not in (design.BUILDING_LIST, *design.AREAS):
        result.problems.append(
            f"unknown area {area!r}: use buildings, spatial, mechanical, utilities, wiki or points"
        )
        return result
    if (area == design.BUILDING_LIST) != (building is None):
        result.problems.append(
            "the building list is published whole, with no building named"
            if building
            else "name the building to publish"
        )
        return result
    opened = None
    if commit and store is None:
        # before the transaction: reading the password commits
        try:
            store = opened = open_store(conn, by)
        except StoreError as exc:
            result.problems.append(f"nothing was published: {exc}")
            return result
    try:
        with conn.cursor() as cur:
            if commit:
                cur.execute("select pg_advisory_xact_lock(%s)", (_LOCK,))
            if not _stage(cur, result, area, building, by, commit, start) or not commit:
                conn.rollback()
                return result
            if start:
                cur.execute(
                    "insert into point_stream_building (building_id, streaming, started_at, "
                    "started_by) values (%s, true, now(), %s) on conflict (building_id) do "
                    "update set streaming = true, started_at = now(), "
                    "started_by = excluded.started_by, last_error = null",
                    (result.target.id, by),
                )
            try:
                tables = _store_tables(cur)
                for table in design.TABLES:
                    result.tables[table.name] = store.replace_table(table, tables[table.name])
                if start:
                    # the table the samples go to is there before the switch is on,
                    # and a store that cannot keep it says so now, to a person
                    store.append_rows(design.POINT_DATA, [])
            except StoreError as exc:
                conn.rollback()
                result.publish_no = None
                result.tables = {}
                result.dropped = []
                result.problems.append(f"nothing was published: {exc}")
                return result
    finally:
        if opened is not None:
            opened.close()
    conn.commit()
    result.committed = True
    return result


@dataclass
class PublishChangedResult(Result):
    action: str = "publish_changed"
    committed: bool = False
    # each area that would be published: published before and not what the
    # model holds now, or (with `first`) holding something and never published
    areas: list[dict[str, Any]] = field(default_factory=list)
    tables: dict[str, int] = field(default_factory=dict)  # by table, in the store after it
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def publish_changed(
    conn: psycopg.Connection,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    first: bool = False,
) -> PublishChangedResult:
    """Publish again every building area that was published before and has
    changed since: one confirm for a change that touched many buildings.
    With `first` (0.17.7, the Publish page's Publish all) also every area
    that holds something and has never been published, a building's spatial
    area ahead of the areas that wait on it; each such area says `first` so
    the person confirming sees what goes out for the first time. An area
    with nothing in it is never published this way. All of them or none:
    one transaction, the store loaded once."""
    result = PublishChangedResult()
    state = publish_status(conn)
    todo: list[tuple[BuildingState, str]] = []
    new: set[tuple[str, str]] = set()
    for b in state.buildings:
        want = [
            area
            for area in design.AREAS
            if getattr(b, area).status == "changed"
            # point data is never started by Publish all: that is its own switch
            or (
                first
                and area != design.POINTS
                and getattr(b, area).status == "never"
                and getattr(b, area).count
            )
        ]
        # mechanical and utilities wait on the building's spatial area
        if (
            b.spatial.status == "never"
            and "spatial" not in want
            and any(a in want for a in ("mechanical", "utilities"))
        ):
            want.insert(0, "spatial")
        for area in want:
            todo.append((b, area))
            if getattr(b, area).status == "never":
                new.add((b.id, area))
    result.areas = [
        {"building": b.name, "code": b.code, "area": area, "first": (b.id, area) in new}
        for b, area in todo
    ]
    if not commit or not todo:
        return result
    opened = None
    if store is None:
        try:
            store = opened = open_store(conn, by)
        except StoreError as exc:
            result.problems.append(f"nothing was published: {exc}")
            return result
    try:
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_xact_lock(%s)", (_LOCK,))
            for b, area in todo:
                one = PublishResult(area=area)
                if not _stage(cur, one, area, b.id, by, True):
                    conn.rollback()
                    result.problems.append(
                        f"nothing was published: {b.name} {area}: {'; '.join(one.problems)}"
                    )
                    return result
            try:
                tables = _store_tables(cur)
                for table in design.TABLES:
                    result.tables[table.name] = store.replace_table(table, tables[table.name])
            except StoreError as exc:
                conn.rollback()
                result.tables = {}
                result.problems.append(f"nothing was published: {exc}")
                return result
    finally:
        if opened is not None:
            opened.close()
    conn.commit()
    result.committed = True
    return result


from plenum.ops import (  # noqa: E402 - they import this
    publish_devices,
    publish_mechanical,
    publish_points,
    publish_utilities,
)
