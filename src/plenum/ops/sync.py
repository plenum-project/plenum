"""Sync sources (0.30.0; docs/data-integration.md, Sync sources).

Plenum has two kinds of data source. A device is read by a node, and Plenum
stamps the sample when it is read. A **sync source** is a system that
already holds samples with their own times, such as another historian. It is
not read: it sends. This module is what it sends to.

A person adds the source (`add_sync_source`) and gives the token to whatever
sends: a program on the source's side, written for that source. Nothing here
knows which system it is. The sender then does three things, each with the
token and nothing else:

- `receive_points`: its point list. The points are held where a device's
  learned points are, grouped the way the sender groups them, and a person
  binds the ones they want on the Data integration page like any other.
  Nothing reaches the model by this.
- `wanted`: which of its points are bound, and how far each has been
  received. Plenum holds those marks (`sync_mark`), so the sender keeps no
  memory of its own and can be reinstalled without losing or repeating
  anything.
- `receive_samples`: the samples newer than the marks, with the times the
  source holds. They are written where a node's historian writes, so
  `sample`, the stream to the store, trends, data quality, virtual points
  and alerts read them like samples of a device.

The rules, which are in what is taken and not in what the sender is trusted
to do:

- only a bound point takes samples. A point nobody bound is counted and
  dropped, so nothing unapproved lands;
- a sample older than what Postgres keeps (`publish.sample_days`) is not
  taken: years of history do not go through the web service, they go to the
  landing table in the store (`ops.history`);
- a sample from the future (a wrong clock) is not taken;
- a sample sent twice is kept once.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.credentials import Denied, _event, issue_token, node_for_token
from plenum.ops.results import Result
from plenum.ops.units import resolve as resolve_unit

KIND = "sync"
SOURCE_PREFIX = "sync:"  # a sync source in provenance: sync:<code>

# what one call may carry: a sender sends a long list or a long catch-up in parts
MAX_POINTS = 5000
MAX_SAMPLES = 50_000
MAX_GROUPS = 2000
MAX_LEVELS = 6  # how deep a group's place at the source may be said (`group_path`)
PLACE = "equip_path"  # the attribute that holds an equipment's place inside its group
MAX_ID = 300
MAX_NAME = 300
MAX_TEXT = 200  # a text value
MAX_ATTRIBUTES = 4000  # one point's attributes, as JSON
AHEAD = dt.timedelta(minutes=5)  # how far ahead of Plenum's clock a sample may be
KINDS = ("number", "bool", "enum", "string")
_SLUG = re.compile(r"[^A-Za-z0-9_.\-]+")
_RUN = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")


# --- results ------------------------------------------------------------------


@dataclass
class SyncSource:
    code: str
    label: str
    groups: int = 0  # the groups of points it sent: one "device" each on Data sources
    points: int = 0  # the points it lists now
    bound_points: int = 0
    seen_at: dt.datetime | None = None  # its last call of any kind
    sender: str | None = None  # what it says it is
    points_at: dt.datetime | None = None  # its last whole point list
    samples_at: dt.datetime | None = None
    samples: int = 0  # taken, in all
    refused: int = 0  # not taken, in all
    last_refusal: str | None = None
    token: str | None = None  # the active token's first characters; never the token
    # never (it has not called) | ok | quiet (nothing heard for three of its intervals)
    status: str = "never"
    interval_s: int | None = None  # how often it is asked to send
    # the one project (database, tenant) at the source this is for; None: any
    scope: str | None = None
    # a person asked for the point list (Learn) and no whole list has ended since
    points_asked_at: dt.datetime | None = None
    listed: int | None = None  # how many points its last whole list had
    # who sends: "sender" (a sender outside Plenum, with a token) or "mqtt"
    # (Plenum's own listener on a broker: ops.mqtt, 0.31.0)
    via: str = "sender"


@dataclass
class SyncSourcesResult(Result):
    sources: list[SyncSource] = field(default_factory=list)


@dataclass
class SyncSourceWrite(Result):
    action: str = "add-sync-source"
    code: str = ""
    label: str = ""
    scope: str | None = None
    # the token, once, when the source was added or the token renewed for real
    token: str = ""
    prefix: str = ""
    revoked: int = 0
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class SyncTreeResult(Result):
    """One level of a source's points, as a tree: its sites, a site's
    equipment, or an equipment's points."""

    source: str = ""
    label: str = ""
    level: str = "sites"  # sites | equips | points
    # {"id": the group's connection id, "name", "enabled", "points", "bound", "equips",
    #  "path": its levels at the source, outermost first; [name] where it said none}
    sites: list[dict[str, Any]] = field(default_factory=list)
    # {"name" ("" for points on no equipment), "points", "bound"}
    equips: list[dict[str, Any]] = field(default_factory=list)
    points: list[Any] = field(default_factory=list)  # acquisition.LearnedPoint
    truncated: bool = False  # more points than are shown: narrow with `find`


@dataclass
class SyncBoundPoint:
    id: str  # the point in the model
    name: str  # its name in the model
    on: str | None  # the equipment, space, or loop it is on
    source_name: str  # what the source calls it
    site: str
    equip: str
    kind: str | None
    unit: str | None
    received_through: dt.datetime | None  # the time of its newest sample
    samples: int = 0
    missing: bool = False  # the source no longer lists it


@dataclass
class SyncPointsResult(Result):
    source: str = ""
    label: str = ""
    points: list[SyncBoundPoint] = field(default_factory=list)


# --- a person's side ------------------------------------------------------------


def _source_row(cur: psycopg.Cursor, ref: str) -> tuple[str, str, str]:
    cur.execute(
        "select id::text, code, label, kind from acquisition_node where code = %s or id::text = %s",
        (ref.strip().lower(), ref.strip()),
    )
    row = cur.fetchone()
    if row is None:
        raise LookupError(f"no sync source {ref!r}")
    if row[3] != KIND:
        raise LookupError(f"{row[1]} is a node that reads devices, not a sync source")
    return row[0], row[1], row[2]


def _sender_only(cur: psycopg.Cursor, nid: str, code: str, learn: bool = False) -> None:
    """A token, a project and Learn are a sender's. An MQTT source has no
    sender outside Plenum (ops.mqtt). A Haystack source has none either
    (ops.haystack), but it can be asked for its point list: Plenum's own
    reader does the Learn (`learn` true)."""
    cur.execute("select 1 from mqtt_source where node_id = %s", (nid,))
    if cur.fetchone():
        raise LookupError(
            f"{code} is an MQTT source: Plenum listens to its broker itself, so it has "
            "no token, project or Learn. Change it under Data sources, MQTT"
        )
    cur.execute("select 1 from haystack_source where node_id = %s", (nid,))
    if cur.fetchone() and not learn:
        raise LookupError(
            f"{code} is a Haystack source: Plenum reads its server itself, so it has "
            "no token or project. Change it under Data sources, Haystack"
        )


def add_sync_source(
    conn: psycopg.Connection,
    code: str,
    label: str | None = None,
    by: str | None = None,
    commit: bool = False,
) -> SyncSourceWrite:
    """A system that will send Plenum its points and their samples. `code`
    names it in provenance (`sync:<code>`) and starts its points' paths.
    When it is added for real the result carries its token, once: Plenum
    keeps only the token's hash. Give the token and Plenum's address to the
    sender."""
    code = (code or "").strip().lower()
    label = (label or "").strip() or code
    out = SyncSourceWrite(code=code, label=label)
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", code):
        out.problems.append("code must be lowercase letters, digits and dashes")
        return out
    with conn.cursor() as cur:
        cur.execute("select kind from acquisition_node where code = %s", (code,))
        row = cur.fetchone()
        if row:
            what = "sync source" if row[0] == KIND else "node"
            out.problems.append(f"a {what} with the code {code!r} already exists")
            conn.rollback()
            return out
        if not commit:
            conn.rollback()
            return out
        cur.execute(
            "insert into acquisition_node (code, label, kind) values (%s, %s, %s)",
            (code, label, KIND),
        )
        cur.execute(
            "insert into source_system (code, label, kind) values (%s, %s, 'bms') "
            "on conflict (code) do nothing",
            (SOURCE_PREFIX + code, f"Sync source {label}"),
        )
    issued = issue_token(conn, code, actor=by, commit=True)
    out.problems += issued.problems
    out.token, out.prefix, out.committed = issued.token, issued.prefix, issued.committed
    return out


def renew_sync_token(
    conn: psycopg.Connection, source: str, by: str | None = None, commit: bool = False
) -> SyncSourceWrite:
    """A new token for a sync source. Its earlier token stops working at
    once, so the sender has to be given the new one."""
    out = SyncSourceWrite(action="renew-sync-token")
    with conn.cursor() as cur:
        try:
            _nid, out.code, out.label = _source_row(cur, source)
            _sender_only(cur, _nid, out.code)
        except LookupError as exc:
            out.problems.append(str(exc))
            conn.rollback()
            return out
    conn.rollback()
    if not commit:
        return out
    issued = issue_token(conn, out.code, actor=by, commit=True)
    out.problems += issued.problems
    out.token, out.prefix, out.revoked = issued.token, issued.prefix, issued.revoked
    out.committed = issued.committed
    return out


MAX_SCOPE = 200


def set_sync_source(
    conn: psycopg.Connection,
    source: str,
    scope: str | None,
    by: str | None = None,
    commit: bool = False,
) -> SyncSourceWrite:
    """Say which one project (database, tenant) at the source system this
    sync source is for; empty or None for any. A system may hold several,
    and one sender installed there can run in each: with this set, Plenum
    takes a point list and samples only from a sender that says it runs in
    this one, and refuses the rest. The name is compared exactly."""
    out = SyncSourceWrite(action="set-sync-source")
    scope = (scope or "").strip() or None
    out.scope = scope
    if scope and len(scope) > MAX_SCOPE:
        out.problems.append(f"a project name is at most {MAX_SCOPE} characters")
    with conn.cursor() as cur:
        try:
            nid, out.code, out.label = _source_row(cur, source)
            _sender_only(cur, nid, out.code)
        except LookupError as exc:
            out.problems.append(str(exc))
        if out.problems or not commit:
            conn.rollback()
            return out
        cur.execute(
            "insert into sync_setting (node_id, scope) values (%s, %s) "
            "on conflict (node_id) do update set scope = excluded.scope",
            (nid, scope),
        )
    conn.commit()
    out.committed = True
    return out


def ask_points(
    conn: psycopg.Connection, source: str, by: str | None = None, commit: bool = False
) -> SyncSourceWrite:
    """Learn: ask a sync source for its point list. Plenum does not reach
    into the source, so the ask waits for the sender's next call (`wanted`
    says `send_points`); the list then arrives as it always does. The
    source's `points_asked_at` stays set until a whole list has ended. For
    a Haystack source the ask is taken up by Plenum's own reader, within
    seconds."""
    out = SyncSourceWrite(action="learn-sync-source")
    with conn.cursor() as cur:
        try:
            nid, out.code, out.label = _source_row(cur, source)
            _sender_only(cur, nid, out.code, learn=True)
        except LookupError as exc:
            out.problems.append(str(exc))
            conn.rollback()
            return out
        if not commit:
            conn.rollback()
            return out
        cur.execute(
            "insert into sync_setting (node_id, points_asked_at, points_asked_by) "
            "values (%s, now(), %s) on conflict (node_id) do update set "
            "points_asked_at = now(), points_asked_by = excluded.points_asked_by",
            (nid, by),
        )
    conn.commit()
    out.committed = True
    return out


QUIET_AFTER_INTERVALS = 3  # a source this many of its intervals quiet is not sending


def sync_sources(conn: psycopg.Connection) -> SyncSourcesResult:
    """The sync sources, with what each last said and sent."""
    out = SyncSourcesResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select n.code, n.label,
                   (select count(*) from connection c where c.node_id = n.id),
                   (select count(*) from connection c
                      join connection_point cp on cp.connection_id = c.id
                     where c.node_id = n.id and cp.missing_since is null),
                   (select count(*) from connection c
                      join connection_point cp on cp.connection_id = c.id
                      join point p on p.connection_point_id = cp.id
                     where c.node_id = n.id),
                   k.seen_at, k.sender, k.points_at, k.samples_at,
                   coalesce(k.samples, 0), coalesce(k.refused, 0), k.last_refusal,
                   (select t.prefix from node_token t
                     where t.node_id = n.id and t.revoked_at is null
                     order by t.created_at desc limit 1),
                   (select min(t.interval_s) from connection c
                      join tuning_profile t on t.id = c.tuning_id
                     where c.node_id = n.id and c.enabled),
                   g.scope,
                   case when g.points_asked_at is not null
                         and (k.points_at is null or k.points_at < g.points_asked_at)
                        then g.points_asked_at end,
                   k.points,
                   case when exists (select 1 from mqtt_source m where m.node_id = n.id)
                        then 'mqtt'
                        when exists (select 1 from haystack_source h where h.node_id = n.id)
                        then 'haystack' else 'sender' end,
                   now()
            from acquisition_node n
            left join sync_contact k on k.node_id = n.id
            left join sync_setting g on g.node_id = n.id
            where n.kind = %s
            order by n.code
            """,
            (KIND,),
        )
        for *row, interval_s, scope, asked, listed, via, now in cur.fetchall():
            s = SyncSource(*row)
            s.via = via
            s.interval_s = interval_s or _default_interval(cur)
            s.scope, s.points_asked_at, s.listed = scope, asked, listed
            if s.seen_at is not None:
                quiet = (now - s.seen_at).total_seconds() > QUIET_AFTER_INTERVALS * s.interval_s
                s.status = "quiet" if quiet else "ok"
            out.sources.append(s)
    conn.rollback()
    return out


TREE_POINTS = 2000  # points shown under one equipment before `find` is needed


def _like(find: str) -> str:
    text = find.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{text}%"


def _place(place: list[str] | None) -> str | None:
    """An equipment's place as the tree's own answer gave it, to compare."""
    return None if place is None else json.dumps([str(x) for x in place][:MAX_LEVELS])


def sync_tree(
    conn: psycopg.Connection,
    source: str,
    site: str | None = None,
    equip: str | None = None,
    find: str | None = None,
    unbound: bool = False,
    place: list[str] | None = None,
) -> SyncTreeResult:
    """A source's points as a tree, one level a call, so that a source with a
    hundred thousand points opens at once. With nothing: its sites (the
    groups the sender keeps its points in), each with how many points it
    lists, how many are bound and how many equipment it has. With `site` (a
    site's id from the first call): that site's equipment, as the sender
    named it for each point; "" is the points on no equipment. With `site`
    and `equip`: the points, as `learned_points` gives a device's, ready for
    `bind_points`. `find` keeps the points whose name, id or equipment
    contains the text, at every level; `unbound` keeps those not yet in the
    model. Points the source no longer lists are left out. An equipment
    comes with its `path`: where it is inside the site as the source
    arranges it (a floor, a room, the equipment it is part of), empty when
    the source does not say. Two equipment of one name at two places are two
    entries; `place` (an entry's path) with `equip` gives the points of that
    one only."""
    out = SyncTreeResult()
    where = ["cp.missing_since is null"]
    args: list[Any] = []
    if find and find.strip():
        where.append(
            "(cp.name ilike %s or cp.external_id ilike %s "
            "or coalesce(cp.attributes ->> 'equip', '') ilike %s "
            f"or coalesce(cp.attributes ->> '{PLACE}', '') ilike %s)"
        )
        args += [_like(find)] * 4
    if unbound:
        where.append("p.id is null")
    cond = " and ".join(where)
    narrowed = len(where) > 1
    with conn.cursor() as cur:
        nid, out.source, out.label = _source_row(cur, source)
        if site is None:
            cur.execute(
                f"""
                select c.id::text, c.label, c.enabled, count(cp.id), count(p.id),
                       count(distinct coalesce(cp.attributes ->> 'equip', ''))
                         filter (where cp.id is not null),
                       c.driver_config -> 'sync_path'
                from connection c
                left join (connection_point cp
                           left join point p on p.connection_point_id = cp.id)
                       on cp.connection_id = c.id and {cond}
                where c.node_id = %s
                group by c.id
                order by c.label
                """,  # noqa: S608 - `cond` is built from constants above
                (*args, nid),
            )
            out.sites = [
                {
                    "id": i,
                    "name": n,
                    "enabled": on,
                    "points": pts,
                    "bound": b,
                    "equips": eq,
                    "path": path if isinstance(path, list) and path else [n],
                }
                for i, n, on, pts, b, eq, path in cur.fetchall()
                if pts or not narrowed
            ]
        else:
            cur.execute(
                "select id::text from connection where node_id = %s and id::text = %s",
                (nid, site),
            )
            if cur.fetchone() is None:
                raise LookupError(f"{out.source} has no site {site!r}")
            if equip is None:
                out.level = "equips"
                cur.execute(
                    f"""
                    select coalesce(cp.attributes ->> 'equip', ''), count(*), count(p.id),
                           coalesce(cp.attributes -> '{PLACE}', '[]'::jsonb)
                    from connection_point cp
                    left join point p on p.connection_point_id = cp.id
                    where cp.connection_id = %s and {cond}
                    group by 1, 4
                    order by 4, 1
                    """,  # noqa: S608
                    (site, *args),
                )
                out.equips = [
                    {
                        "name": n,
                        "points": pts,
                        "bound": b,
                        "path": [str(x) for x in path] if isinstance(path, list) else [],
                    }
                    for n, pts, b, path in cur.fetchall()
                ]
            else:
                from plenum.ops.acquisition import LearnedPoint

                out.level = "points"
                cur.execute(
                    f"""
                    select cp.id::text, cp.external_id, cp.name, cp.kind, cp.unit, cp.writable,
                           cp.description, p.id::text, false, cp.unit_raw
                    from connection_point cp
                    left join point p on p.connection_point_id = cp.id
                    where cp.connection_id = %s and {cond}
                      and coalesce(cp.attributes ->> 'equip', '') = %s
                      and (%s::jsonb is null
                           or coalesce(cp.attributes -> '{PLACE}', '[]'::jsonb) = %s::jsonb)
                    order by cp.name, cp.external_id
                    limit %s
                    """,  # noqa: S608
                    (site, *args, equip, *[_place(place)] * 2, TREE_POINTS + 1),
                )
                rows = cur.fetchall()
                out.truncated = len(rows) > TREE_POINTS
                out.points = [LearnedPoint(*row) for row in rows[:TREE_POINTS]]
    conn.rollback()
    return out


def sync_points(conn: psycopg.Connection, source: str) -> SyncPointsResult:
    """The points of a source that are in the model: each with its name
    there and what it is on, what the source calls it, its site and
    equipment at the source, and how far its samples have been received."""
    out = SyncPointsResult()
    with conn.cursor() as cur:
        nid, out.source, out.label = _source_row(cur, source)
        cur.execute(
            """
            select p.id::text, e.name, o.name, cp.name, c.label,
                   coalesce(cp.attributes ->> 'equip', ''), p.kind, p.unit,
                   m.received_through at time zone 'UTC', coalesce(m.samples, 0),
                   cp.missing_since is not null
            from connection c
            join connection_point cp on cp.connection_id = c.id
            join point p on p.connection_point_id = cp.id
            join entity e on e.id = p.id
            left join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id)
            left join sync_mark m on m.connection_point_id = cp.id
            where c.node_id = %s
            order by c.label, 6, cp.name
            """,
            (nid,),
        )
        out.points = [SyncBoundPoint(*row) for row in cur.fetchall()]
    conn.rollback()
    return out


def _default_interval(cur: psycopg.Cursor) -> int:
    cur.execute("select min(interval_s) from tuning_profile where kind = %s", (KIND,))
    return cur.fetchone()[0] or 900


# --- the sender's side ----------------------------------------------------------


def _refused(conn: psycopg.Connection, peer: str | None, what: str) -> None:
    """A call with an unknown or revoked token goes on the trail a refused
    login fetch goes on (`plenum secrets events`)."""
    conn.rollback()
    with conn.cursor() as cur:
        _event(cur, "denied", actor=peer, detail=f"sync {what}: unknown or revoked token")
    conn.commit()


def _sender(cur: psycopg.Cursor, token: str) -> tuple[str, str]:
    """The sync source a token belongs to -> (node id, code). `Denied` for an
    unknown or revoked token, and for the token of a node that reads devices:
    that token is for a node's own configs and logins, not for sending."""
    _tid, nid, code = node_for_token(cur, token)
    cur.execute("select kind from acquisition_node where id = %s", (nid,))
    if cur.fetchone()[0] != KIND:
        raise Denied("not allowed")
    return nid, code


class WrongScope(Exception):
    """The sender runs in another project than the one its sync source is for."""


def _check_scope(conn: psycopg.Connection, cur: psycopg.Cursor, nid: str, scope: Any) -> None:
    """Refuse a sender that is not in the project its source is for. A
    source with no project set takes any. What was refused is counted on
    the source, so a person sees it."""
    cur.execute("select scope from sync_setting where node_id = %s", (nid,))
    row = cur.fetchone()
    want = row[0] if row else None
    if not want:
        return
    said = scope.strip() if isinstance(scope, str) else ""
    if said == want:
        return
    why = f"this sync source is for the project {want!r}; the sender " + (
        f"runs in {said[:MAX_SCOPE]!r}" if said else "did not say which project it runs in"
    )
    conn.rollback()
    cur.execute(
        "insert into sync_contact (node_id, last_refusal) values (%s, %s) "
        "on conflict (node_id) do update set seen_at = now(), last_refusal = excluded.last_refusal",
        (nid, why),
    )
    conn.commit()
    raise WrongScope(why)


def _seen(cur: psycopg.Cursor, nid: str, sender: Any) -> None:
    name = str(sender)[:200] if isinstance(sender, str) and sender.strip() else None
    cur.execute(
        "insert into sync_contact (node_id, sender) values (%s, %s) "
        "on conflict (node_id) do update set seen_at = now(), "
        "sender = coalesce(excluded.sender, sync_contact.sender)",
        (nid, name),
    )


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        return None
    text = str(value).strip()
    return text[:limit] if text else None


def _slug(text: str) -> str:
    return _SLUG.sub("_", text.strip()).strip("_") or "points"


def _levels(value: Any) -> list[str] | None:
    """A group's place at the source, outermost first, as a sender may give
    it (`group_path`): a short list of names, or nothing."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_LEVELS:
        return None
    names = [_text(v, MAX_NAME) for v in value]
    return names if all(names) else None  # type: ignore[return-value]


def _group(
    cur: psycopg.Cursor,
    nid: str,
    code: str,
    node_label: str,
    group: str,
    levels: list[str] | None = None,
) -> str:
    """The connection that holds one group of a source's points, made when
    the group is first named. A point sent with no group is in one named for
    the source. The group is known by the name the sender gave it
    (`driver_config.sync_group`), so a person may rename the entry on Data
    sources without the sender's next list making a second one."""
    cur.execute(
        "select id::text, driver_config -> 'sync_path' from connection where node_id = %s "
        "and driver_config ->> 'sync_group' = %s",
        (nid, group),
    )
    row = cur.fetchone()
    if row:
        if levels and row[1] != levels:
            cur.execute(
                "update connection set driver_config = driver_config || %s::jsonb where id = %s",
                (json.dumps({"sync_path": levels}), row[0]),
            )
        return row[0]
    label = group or node_label
    cur.execute("select 1 from connection where node_id = %s and label = %s", (nid, label))
    if cur.fetchone():
        label = f"{label} ({group or 'no group'})"
    cur.execute("select count(*) from connection where node_id = %s", (nid,))
    if cur.fetchone()[0] >= MAX_GROUPS:
        raise ValueError(f"a source has at most {MAX_GROUPS} groups of points")
    from plenum.ops.acquisition import _default_tuning

    base = f"{code}/{_slug(label)}"
    path = base
    for i in range(2, 1000):
        cur.execute("select 1 from connection where device_path = %s", (path,))
        if not cur.fetchone():
            break
        path = f"{base}_{i}"
    cur.execute(
        "insert into connection (node_id, kind, label, address, device_path, tuning_id, "
        "driver_config) values (%s, %s, %s, %s, %s, %s, %s::jsonb) returning id::text",
        (
            nid,
            KIND,
            label,
            f"sync://{path}",
            path,
            _default_tuning(cur, KIND),
            json.dumps({"sync_group": group, **({"sync_path": levels} if levels else {})}),
        ),
    )
    return cur.fetchone()[0]


_UPSERT = """
    insert into connection_point (connection_id, external_id, name, description, kind,
        unit, unit_raw, attributes)
    select %(cid)s::uuid, r.external_id, r.name, r.description, r.kind, r.unit, r.unit_raw,
           coalesce(r.attributes, '{}'::jsonb)
    from jsonb_to_recordset(%(rows)s::jsonb) as r(
        external_id text, name text, description text, kind text, unit text, unit_raw text,
        attributes jsonb)
    on conflict (connection_id, external_id) do update set
        name = excluded.name, description = excluded.description, kind = excluded.kind,
        unit = excluded.unit, unit_raw = excluded.unit_raw, attributes = excluded.attributes,
        last_seen = now(), missing_since = null
    -- a list sent again with nothing changed writes nothing, so it is not on Activity
    where (connection_point.name, connection_point.description, connection_point.kind,
           connection_point.unit, connection_point.unit_raw, connection_point.attributes)
          is distinct from
          (excluded.name, excluded.description, excluded.kind,
           excluded.unit, excluded.unit_raw, excluded.attributes)
       or connection_point.missing_since is not null
    returning (xmax = 0)
"""


def receive_points(
    conn: psycopg.Connection,
    token: str,
    body: Any,
    peer: str | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """A sender's point list, or a part of it.

        {"sender": "name and version", "run": "any-id", "last": true,
         "points": [{"id": "...", "name": "...", "group": "...", "kind": "number",
                     "unit": "kW", "description": "...", "attributes": {...}}]}

    `id` is the point's id in the source, and with its group it is what
    samples are sent under. `group` is how the source groups its points (a
    site, a folder); each becomes one entry on Data sources. A long list is
    sent in parts under one `run`, the last with `"last": true`: then a
    point of the source that was in no part is marked missing (never
    deleted: a bound point may refer to it). A list sent whole in one call
    needs no `run`. A point may also say where its group is at the source
    (`group_path`) and where its equipment is inside the group
    (`equip_path`: a floor, a room, the equipment it is part of), each a
    list of up to six names, outermost first.

    Raises `Denied` for a token that is not a sync source's, `ValueError`
    for a body that is not this shape."""
    if not isinstance(body, dict) or not isinstance(body.get("points"), list):
        raise ValueError('a point list is {"points": [...]}')
    points = body["points"]
    if len(points) > MAX_POINTS:
        raise ValueError(f"at most {MAX_POINTS} points a call: send the list in parts")
    run = body.get("run")
    last = bool(body.get("last", run is None))
    if run is None:
        run = "whole"
    if not isinstance(run, str) or not _RUN.match(run):
        raise ValueError("run is up to 64 letters, digits, _ . -")
    with conn.cursor() as cur:
        try:
            nid, code = _sender(cur, token)
        except Denied:
            _refused(conn, peer, "points")
            raise
        _check_scope(conn, cur, nid, scope)
        _seen(cur, nid, body.get("sender"))
        out = take_points(cur, nid, code, points, run=run, last=last)
    conn.commit()
    return {"source": code, "complete": last, **out}


def take_points(
    cur: psycopg.Cursor,
    nid: str,
    code: str,
    points: list[Any],
    run: str = "whole",
    last: bool = True,
    listing: bool = True,
) -> dict[str, Any]:
    """Hold a source's points where a device's learned points are held: what
    `receive_points` does once it knows who is sending. Also what a source
    that Plenum itself listens to (`ops.mqtt`) calls with the points it has
    seen. `listing` false: the points are added to, never a whole list, so
    nothing is marked missing and no list is kept. The caller commits."""
    out = {"added": 0, "changed": 0, "invalid": 0, "missing": 0, "unmapped_units": []}
    cur.execute("select label from acquisition_node where id = %s", (nid,))
    node_label = cur.fetchone()[0]
    if listing:
        # a list that never ended is forgotten when another begins
        cur.execute("delete from sync_list where node_id = %s and run <> %s", (nid, run))
    groups: dict[str, list[dict]] = {}
    places: dict[str, list[str]] = {}  # a group's levels at the source, where it gave them
    units: dict[str | None, tuple[str | None, str | None]] = {}
    unmapped: set[str] = set()
    for p in points:
        ext = _text(p.get("id"), MAX_ID) if isinstance(p, dict) else None
        if ext is None:
            out["invalid"] += 1
            continue
        raw_unit = _text(p.get("unit"), 60)
        if raw_unit not in units:
            units[raw_unit] = resolve_unit(cur, raw_unit)
            if units[raw_unit][0] is None and units[raw_unit][1]:
                unmapped.add(units[raw_unit][1])
        attributes = p.get("attributes") if isinstance(p.get("attributes"), dict) else {}
        if len(json.dumps(attributes)) > MAX_ATTRIBUTES:
            attributes = {}
        # where its equipment is inside its group, as the source arranges it
        # (0.40.1): kept with the point, under a name a sender cannot set by hand
        attributes = {k: v for k, v in attributes.items() if k != PLACE}
        if place := _levels(p.get("equip_path")):
            attributes[PLACE] = place
        kind = p.get("kind") if p.get("kind") in KINDS else "number"
        group = _text(p.get("group"), MAX_NAME) or ""
        if group not in places and (levels := _levels(p.get("group_path"))):
            places[group] = levels
        groups.setdefault(group, []).append(
            {
                "external_id": ext,
                "name": _text(p.get("name"), MAX_NAME) or ext,
                "description": _text(p.get("description"), 1000),
                "kind": kind,
                "unit": units[raw_unit][0],
                "unit_raw": units[raw_unit][1],
                "attributes": attributes,
            }
        )
    for group, rows in groups.items():
        cid = _group(cur, nid, code, node_label, group, places.get(group))
        # the same id twice in one part: the last one said is the point
        rows = list({r["external_id"]: r for r in rows}.values())
        cur.execute(_UPSERT, {"cid": cid, "rows": json.dumps(rows)})
        for (new,) in cur.fetchall():
            out["added" if new else "changed"] += 1
        if listing:
            cur.execute(
                "insert into sync_list (node_id, run, connection_id, external_id) "
                "select %s, %s, %s, x from unnest(%s::text[]) as x on conflict do nothing",
                (nid, run, cid, [r["external_id"] for r in rows]),
            )
        # a bound point follows its source point's unit, unless a person set it
        cur.execute(
            "update point p set unit = cp.unit from connection_point cp "
            "where cp.id = p.connection_point_id and cp.connection_id = %s "
            "and p.unit_origin = 'source' and p.unit is distinct from cp.unit",
            (cid,),
        )
    if last and listing:
        cur.execute(
            """
            update connection_point cp set missing_since = now()
            from connection c
            where c.id = cp.connection_id and c.node_id = %s and cp.missing_since is null
              and not exists (select 1 from sync_list l where l.node_id = c.node_id
                    and l.run = %s and l.connection_id = cp.connection_id
                    and l.external_id = cp.external_id)
            """,
            (nid, run),
        )
        out["missing"] = cur.rowcount
        cur.execute("select count(*) from sync_list where node_id = %s and run = %s", (nid, run))
        listed = cur.fetchone()[0]
        cur.execute("delete from sync_list where node_id = %s", (nid,))
        cur.execute(
            "update sync_contact set points_at = now(), points = %s where node_id = %s",
            (listed, nid),
        )
        cur.execute(
            "update connection set learned_at = now() where node_id = %s "
            "and (learned_at is null or learned_at < now() - interval '1 day')",
            (nid,),
        )
    out["unmapped_units"] = sorted(unmapped)
    return out


def _iso(ts: dt.datetime | None) -> str | None:
    """A stored time (UTC, no zone) as the sender reads it."""
    return ts.isoformat(timespec="milliseconds") + "Z" if ts is not None else None


def _keep_from(cur: psycopg.Cursor) -> dt.datetime:
    """The oldest sample that is taken: the start of the first day Postgres
    still keeps (`stream.expire` drops the days before it)."""
    from plenum.ops.stream import DEFAULT_SAMPLE_DAYS, SAMPLE_DAYS

    # Read here, on this cursor: `sample_days` ends the transaction it is called in,
    # which threw away what the call had already written (0.30.0: a source that
    # only asked what was wanted, or sent samples, was not marked as seen).
    cur.execute("select value from setting where key = %s", (SAMPLE_DAYS,))
    row = cur.fetchone()
    text = (row[0] if row else None) or ""
    days = int(text) if text.isdigit() and int(text) > 0 else DEFAULT_SAMPLE_DAYS
    cur.execute("select (current_date - %s::int)::timestamp", (days,))
    return cur.fetchone()[0]


def wanted(
    conn: psycopg.Connection, token: str, peer: str | None = None, scope: str | None = None
) -> dict[str, Any]:
    """What a sender should send now: the points of its that a person bound,
    and how far each has been received (`received_through`, null when
    nothing has). It sends each point's samples that are newer, oldest
    first, and none older than `keep_from`: those go to the landing table
    in the store, not here. `interval_s` is how long to wait before asking
    again. A point's `group` is the name the sender gave it, empty for a
    point it sent with none, whatever the group is called in Plenum now.
    `past` is set when a person asked for past data and a month of it waits
    (`ops.past`).
    Raises `Denied` for a token that is not a sync source's."""
    with conn.cursor() as cur:
        try:
            nid, code = _sender(cur, token)
        except Denied:
            _refused(conn, peer, "wanted")
            raise
        _check_scope(conn, cur, nid, scope)
        _seen(cur, nid, None)
        cur.execute(
            "select g.scope, g.points_asked_at is not null and "
            "(k.points_at is null or k.points_at < g.points_asked_at) "
            "from sync_setting g left join sync_contact k on k.node_id = g.node_id "
            "where g.node_id = %s",
            (nid,),
        )
        set_scope, send_points = cur.fetchone() or (None, False)
        cur.execute(
            """
            select coalesce(c.driver_config ->> 'sync_group', ''), cp.external_id, p.kind,
                   cp.unit_raw, m.received_through
            from connection c
            join connection_point cp on cp.connection_id = c.id
            join point p on p.connection_point_id = cp.id
            left join sync_mark m on m.connection_point_id = cp.id
            where c.node_id = %s and c.enabled
            order by 1, cp.external_id
            """,
            (nid,),
        )
        points = [
            {"group": g, "id": ext, "kind": kind, "unit": unit, "received_through": _iso(mark)}
            for g, ext, kind, unit, mark in cur.fetchall()
        ]
        cur.execute(
            "select min(t.interval_s) from connection c join tuning_profile t "
            "on t.id = c.tuning_id where c.node_id = %s and c.enabled",
            (nid,),
        )
        interval_s = cur.fetchone()[0] or _default_interval(cur)
        keep_from = _keep_from(cur)
        cur.execute("select now() at time zone 'UTC'")
        now = cur.fetchone()[0]
        from plenum.ops import past

        waiting = past.pending(cur, nid)
    conn.commit()
    return {
        "source": code,
        "now": _iso(now),
        "interval_s": interval_s,
        "keep_from": _iso(keep_from),
        "max_samples": MAX_SAMPLES,
        # the project this source is for (null: any), and whether a person
        # has asked for the point list since the last whole one
        "scope": set_scope,
        "send_points": bool(send_points),
        # a person asked for past data and a month of it waits for the sender
        # (0.41.0, ops.past): {"request", "group", "month"}, or null. The sender
        # then asks `past_next` what to send
        "past": waiting,
        "points": points,
    }


def _when(value: Any) -> dt.datetime | None:
    """A sample's time as UTC with no zone, the way the samples are stored.
    A text time says its zone (`2026-12-09T14:00:00Z`, `...-08:00`); a number
    is milliseconds since 1970 UTC. A time with no zone is not guessed at."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return None
        try:
            return dt.datetime.fromtimestamp(value / 1000, dt.UTC).replace(tzinfo=None)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    try:
        ts = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if ts.tzinfo is None:
        return None
    return ts.astimezone(dt.UTC).replace(tzinfo=None)


def _value(value: Any) -> str | None:
    """A value as the historian's table holds one: JSON. A number, true or
    false, or a short text; nothing else is a sample."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return json.dumps(value) if math.isfinite(value) else None
    if isinstance(value, str) and value and len(value) <= MAX_TEXT:
        return json.dumps(value)
    return None


def receive_samples(
    conn: psycopg.Connection,
    token: str,
    body: Any,
    peer: str | None = None,
    scope: str | None = None,
) -> dict[str, Any]:
    """Samples of a sender's bound points, with the source's own times.

        {"points": [{"group": "...", "id": "...",
                     "samples": [["2026-12-09T14:00:00Z", 71.5], ...]}]}

    Taken: a sample of a bound point, no older than `keep_from` and not
    ahead of Plenum's clock. The answer counts the rest by reason, and a
    sender that sees `too_old` sends those to the landing table instead.
    A sample sent twice is kept once.

    Raises `Denied` for a token that is not a sync source's, `ValueError`
    for a body that is not this shape."""
    if not isinstance(body, dict) or not isinstance(body.get("points"), list):
        raise ValueError('samples are {"points": [{"group", "id", "samples": [[time, value]]}]}')
    total = sum(
        len(p["samples"])
        for p in body["points"]
        if isinstance(p, dict) and isinstance(p.get("samples"), list)
    )
    if total > MAX_SAMPLES:
        raise ValueError(f"at most {MAX_SAMPLES} samples a call: send them in parts")
    with conn.cursor() as cur:
        try:
            nid, code = _sender(cur, token)
        except Denied:
            _refused(conn, peer, "samples")
            raise
        _check_scope(conn, cur, nid, scope)
        _seen(cur, nid, body.get("sender"))
        out, keep_from = take_samples(cur, nid, body["points"])
    conn.commit()
    return {"source": code, **out, "keep_from": _iso(keep_from)}


def store_samples(cur: psycopg.Cursor, rows: dict[tuple[str, dt.datetime], str]) -> None:
    """Write samples where a node's historian writes them: (topic, time, as
    UTC with no zone) -> the value as JSON. A sample already there is
    replaced. The caller commits."""
    topics = sorted({t for t, _ in rows})
    cur.execute(
        "insert into volttron.topics (topic_name) select x from unnest(%s::text[]) as x "
        "on conflict (topic_name) do nothing",
        (topics,),
    )
    for day in sorted({ts.date() for _, ts in rows}):
        cur.execute("select volttron_ensure_day(%s)", (day,))
    cur.execute(
        """
        insert into volttron.data (ts, topic_id, value_string)
        select v.ts, t.topic_id, v.value
        from unnest(%s::text[], %s::timestamp[], %s::text[]) as v(topic, ts, value)
        join volttron.topics t on t.topic_name = v.topic
        on conflict (topic_id, ts) do update set value_string = excluded.value_string
        """,
        ([t for t, _ in rows], [ts for _, ts in rows], list(rows.values())),
    )


def take_samples(
    cur: psycopg.Cursor, nid: str, points: list[Any]
) -> tuple[dict[str, int], dt.datetime]:
    """Write a source's samples where a node's historian writes: what
    `receive_samples` does once it knows who is sending, and what a source
    Plenum listens to (`ops.mqtt`) calls. -> (the counts, the oldest time
    taken). The caller commits."""
    out = {"accepted": 0, "unbound": 0, "too_old": 0, "too_new": 0, "invalid": 0}
    cur.execute(
        """
        select coalesce(c.driver_config ->> 'sync_group', ''), cp.external_id,
               cp.id::text, p.topic
        from connection c
        join connection_point cp on cp.connection_id = c.id
        join point p on p.connection_point_id = cp.id
        where c.node_id = %s and c.enabled and p.topic is not null
        """,
        (nid,),
    )
    bound = {(g, ext): (cp, topic) for g, ext, cp, topic in cur.fetchall()}
    keep_from = _keep_from(cur)
    cur.execute("select now() at time zone 'UTC'")
    newest = cur.fetchone()[0] + AHEAD
    rows: dict[tuple[str, dt.datetime], str] = {}  # (topic, time) -> value
    marks: dict[str, list] = {}  # learned point -> [newest time, samples]
    for p in points:
        if not isinstance(p, dict) or not isinstance(p.get("samples"), list):
            out["invalid"] += 1
            continue
        key = (_text(p.get("group"), MAX_NAME) or "", _text(p.get("id"), MAX_ID))
        if key not in bound:
            out["unbound"] += len(p["samples"])
            continue
        cp, topic = bound[key]
        for s in p["samples"]:
            ts = _when(s[0]) if isinstance(s, (list, tuple)) and len(s) == 2 else None
            value = _value(s[1]) if ts is not None else None
            if value is None:
                out["invalid"] += 1
            elif ts < keep_from:
                out["too_old"] += 1
            elif ts > newest:
                out["too_new"] += 1
            else:
                if (topic, ts) not in rows:
                    mark = marks.setdefault(cp, [ts, 0])
                    mark[0] = max(mark[0], ts)
                    mark[1] += 1
                rows[(topic, ts)] = value
    if rows:
        store_samples(cur, rows)
        out["accepted"] = len(rows)
        cur.execute(
            """
            insert into sync_mark (connection_point_id, received_through, samples)
            select * from unnest(%s::uuid[], %s::timestamp[], %s::bigint[])
            on conflict (connection_point_id) do update set
                received_through = greatest(sync_mark.received_through,
                                            excluded.received_through),
                samples = sync_mark.samples + excluded.samples, received_at = now()
            """,
            (list(marks), [m[0] for m in marks.values()], [m[1] for m in marks.values()]),
        )
    refused = sum(out[k] for k in ("unbound", "too_old", "too_new", "invalid"))
    why = ", ".join(
        f"{out[k]:,} {label}"
        for k, label in (
            ("unbound", "of points nobody bound"),
            ("too_old", "older than Plenum keeps"),
            ("too_new", "ahead of Plenum's clock"),
            ("invalid", "not a time and a value"),
        )
        if out[k]
    )
    cur.execute(
        "update sync_contact set samples = samples + %s, refused = refused + %s, "
        "samples_at = case when %s > 0 then now() else samples_at end, "
        "last_refusal = case when %s > 0 then %s else last_refusal end where node_id = %s",
        (out["accepted"], refused, out["accepted"], refused, why or None, nid),
    )
    return out, keep_from
