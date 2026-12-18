"""Haystack sources (0.34.0; docs/data-integration.md, Haystack sources).

A Haystack source is a server that already keeps history and answers the
open Haystack protocol: a building controller that runs a Haystack service,
or another historian. Plenum signs in to it and reads. It does two things
there, and nothing else:

- **Learn**, when a person asks: one read of the server's point records that
  match the source's filter. They are held where a device's learned points
  are, as a sync source's are, and a person binds the ones they want.
- **Sync**, on a pace: for each bound point, the stored history newer than
  what Plenum has, with the server's own times.

What it never does: subscribe to live values (a "watch"), which is what
makes a server work its field devices harder; read a point nobody bound; or
write. `haystack_client` has no call that writes.

The load on the server is the design's first concern, so the pace is in the
code and not left to a person to get right: one request at a time a source,
a pause between requests that grows when the server answers slowly, one day
of one point a request, and a round that takes as long as it takes: a slow
server stretches the round, it is never asked for more at once.

It is held as a sync source is (`ops.sync`): `take_points` lists what Learn
read, `take_samples` writes what a round read, and `sync_mark` is how far
each point has been taken. So the tree on Data integration, binding, the
stream, Trends and Data quality need to know nothing of it.

`haystack_reader` is the loop; this module is what a person sets up and
what the loop reads and writes.
"""

from __future__ import annotations

import datetime as dt
import re
import urllib.parse
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum import haystack_client as hc
from plenum.ops import sync
from plenum.ops.results import Result

CREDENTIAL_KIND = "haystack"  # the `source_kind` of a server login in the credential store
SENDER = "plenum haystack reader"

SLICE = dt.timedelta(days=1)  # how much of one point's history one request asks for
SETTLE = dt.timedelta(days=1)  # an empty day this recent is asked for again: it may yet fill
MAX_LEARN = 200_000  # records one Learn reads; a larger server needs a narrower filter
MAX_FILTER = 500
SILENT_AFTER = dt.timedelta(minutes=2)  # the reader reports every few seconds
DEFAULT_FILTER = "point and his"
DEFAULT_GROUP_TAG = "siteRef"
# where a point is, outermost first, on a server that says so with these tags (0.34.2)
PLACE_TAGS = ("siteRef", "buildingRef", "floorRef")
MAX_LEVELS = 6

_CODE = re.compile(r"[a-z0-9][a-z0-9-]*")
_TAG = re.compile(r"[a-z][A-Za-z0-9_]{0,60}")


# --- a record of the server as a point --------------------------------------------------

_KIND = {"number": "number", "bool": "bool", "str": "string"}
# tags that say what a record is or where it is kept, not what the point measures
_NOT_A_TAG = frozenset(
    "id dis navName point his cur writable curVal curStatus curErr writeVal writeLevel "
    "writeStatus writeErr hisStatus hisErr hisSize hisStart hisEnd hisEndVal mod tz unit kind "
    "enum precision axType axSlotPath axStatus axHistoryId axAnnotated actions disMacro "
    "hisInterpolate hisCollectInterval hisCollectCov hisMode".split()
)


def _dis(value: Any) -> str | None:
    if isinstance(value, hc.Ref):
        return value.dis or value.id
    return value if isinstance(value, str) and value.strip() else None


def _from_path(path: str) -> tuple[str, str]:
    """A point's place in a controller's own tree -> (group, equipment).
    `slot:/Drivers/Net/Floor1/VAV_101/points/Flow`: the equipment is what
    holds the points (VAV_101) and the group is where that is kept."""
    parts = [hc.unescape(p) for p in path.split(":", 1)[-1].strip("/").split("/") if p]
    parts = parts[:-1]  # the point itself
    if "points" in parts:
        parts = parts[: len(parts) - 1 - parts[::-1].index("points")]
    if not parts:
        return "", ""
    return "/".join(parts[:-1]), parts[-1]


def group_tags(group_tag: str = DEFAULT_GROUP_TAG) -> list[str]:
    """The tags that say where a point is, outermost first. One of the usual
    place tags (the default, `siteRef`) stands for itself and those inside
    it: site, building, floor, each used where a record carries it. Another
    tag stands for itself alone, and several, separated by commas, for
    exactly those in that order."""
    tags = [t.strip() for t in group_tag.split(",") if t.strip()]
    if len(tags) == 1 and tags[0] in PLACE_TAGS:
        return list(PLACE_TAGS[PLACE_TAGS.index(tags[0]) :])
    return tags


def to_point(rec: dict[str, Any], group_tag: str = DEFAULT_GROUP_TAG) -> dict[str, Any] | None:
    """One record of the server as a point of a sync source's list (the
    shape `sync.take_points` takes), or None for a record with no id.

    What it belongs to: where the server has modelled it, the record's own
    place tags (`group_tags`: site, building, floor) and `equipRef`;
    otherwise its place in the server's tree, where it says one
    (`axSlotPath`). The levels are kept as `group_path`, outermost first, so
    the source opens level by level; `group` is the same as one name."""
    ref = rec.get("id")
    if not isinstance(ref, hc.Ref) or not ref.id:
        return None
    levels = [d for d in (_dis(rec.get(t)) for t in group_tags(group_tag)) if d][:MAX_LEVELS]
    group = " / ".join(levels)
    equip = _dis(rec.get("equipRef")) or ""
    path = rec.get("axSlotPath") if isinstance(rec.get("axSlotPath"), str) else None
    if path and not (group and equip):
        by_path = _from_path(path)
        if not group and by_path[0]:
            group, levels = by_path[0], by_path[0].split("/")[-MAX_LEVELS:]
        equip = equip or by_path[1]
    kind = _KIND.get(str(rec.get("kind") or "").lower(), "number")
    if kind == "string" and rec.get("enum"):
        kind = "enum"
    unit = rec.get("unit") if isinstance(rec.get("unit"), str) else None
    if unit is None and isinstance(rec.get("curVal"), hc.Num):
        unit = rec["curVal"].unit
    attributes: dict[str, Any] = {}
    if equip:
        attributes["equip"] = equip[: sync.MAX_NAME]
    if isinstance(rec.get("tz"), str):
        attributes["tz"] = rec["tz"]
    if path:
        attributes["path"] = path[:300]
    if isinstance(rec.get("enum"), str):
        attributes["enum"] = rec["enum"][:300]
    tags = sorted(k for k, v in rec.items() if v is True and k not in _NOT_A_TAG)
    if tags:
        attributes["tags"] = tags[:40]
    name = _dis(rec.get("navName")) or _dis(rec.get("dis")) or ref.dis or ref.id
    return {
        "id": ref.id,
        "name": name,
        "group": group,
        "group_path": levels,
        "kind": kind,
        "unit": unit,
        "attributes": attributes,
    }


# --- results ----------------------------------------------------------------------------


@dataclass
class HaystackSource:
    code: str
    label: str
    uri: str
    sign_in: str
    credential: str | None  # the name of the server login in the credential store
    ca_file: str | None
    learn_filter: str
    group_tag: str
    every_s: int
    pause_ms: int
    enabled: bool
    groups: int = 0
    points: int = 0  # listed by the last Learn
    bound_points: int = 0
    samples: int = 0  # taken, in all
    refused: int = 0
    last_refusal: str | None = None
    learned_at: dt.datetime | None = None
    learn_asked_at: dt.datetime | None = None  # a Learn that has not ended
    # off | no reader (nothing is reading: the web app is not running or was
    # started with PLENUM_HAYSTACK=off, and no `plenum haystack run` is
    # either) | connected | not connected
    status: str = "no reader"
    since: dt.datetime | None = None
    last_error: str | None = None
    signed_in_as: str | None = None
    server: str | None = None
    cycle_at: dt.datetime | None = None
    cycle_s: float | None = None
    cycle_points: int | None = None
    behind: int = 0
    requests: int = 0
    failed: int = 0
    pause_in_use_ms: int | None = None
    learning: bool = False
    learn_error: str | None = None
    last_sample_at: dt.datetime | None = None


@dataclass
class HaystackSourcesResult(Result):
    sources: list[HaystackSource] = field(default_factory=list)


@dataclass
class HaystackSourceWrite(Result):
    action: str = "add-haystack-source"
    code: str = ""
    label: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class HaystackCheck(Result):
    action: str = "check-haystack-source"
    code: str = ""
    uri: str = ""
    connected: bool = False
    signed_in_as: str | None = None
    server: dict[str, Any] = field(default_factory=dict)
    points: list[dict[str, Any]] = field(default_factory=list)  # a few, as Learn would list them
    history: dict[str, Any] | None = None  # one point's last day, to show a read works
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- a person's side --------------------------------------------------------------------


def _source_row(cur: psycopg.Cursor, ref: str) -> tuple[str, str, str]:
    cur.execute(
        "select n.id::text, n.code, n.label, h.node_id is not null from acquisition_node n "
        "left join haystack_source h on h.node_id = n.id where n.code = %s or n.id::text = %s",
        (ref.strip().lower(), ref.strip()),
    )
    row = cur.fetchone()
    if row is None:
        raise LookupError(f"no Haystack source {ref!r}")
    if not row[3]:
        raise LookupError(f"{row[1]} is not a Haystack source")
    return row[0], row[1], row[2]


def _checked(
    cur: psycopg.Cursor,
    out: HaystackSourceWrite,
    uri: str | None,
    sign_in: str | None,
    credential: str | None,
    ca_file: str | None,
    learn_filter: str | None,
    group_tag: str | None,
    every_s: int | None,
    pause_ms: int | None,
) -> dict[str, Any]:
    """Check what a person gave; only what was given is in the answer."""
    got: dict[str, Any] = {}
    if uri is not None:
        uri = uri.strip().rstrip("/")
        parts = urllib.parse.urlsplit(uri)
        if parts.scheme not in ("http", "https") or not parts.hostname or len(uri) > 500:
            out.problems.append(
                "the address is where the server's Haystack service is, such as "
                "https://10.0.0.5/haystack"
            )
        elif parts.username or parts.password or parts.query or parts.fragment:
            out.problems.append(
                "the address holds no login and no ?: the login is a credential of its own"
            )
        got["uri"] = uri
    if sign_in is not None:
        if sign_in not in hc.SIGN_INS:
            out.problems.append(f"sign_in is one of {', '.join(hc.SIGN_INS)}")
        got["sign_in"] = sign_in
    if credential is not None:
        name = credential.strip().lower().removeprefix("secret://plenum/")
        if not name:
            got["credential_id"] = None
        else:
            cur.execute("select id::text, source_kind from credential where name = %s", (name,))
            row = cur.fetchone()
            if row is None:
                out.problems.append(
                    f"no login named {name!r}: add it under Haystack, Credentials, first"
                )
            elif row[1] != CREDENTIAL_KIND:
                out.problems.append(f"{name} is a {row[1]} login, not a Haystack server's")
            else:
                got["credential_id"] = row[0]
    if ca_file is not None:
        got["ca_file"] = ca_file.strip() or None
    if learn_filter is not None:
        text = " ".join(learn_filter.split())
        if not text or len(text) > MAX_FILTER:
            out.problems.append(
                f"the filter is 1 to {MAX_FILTER} characters, such as 'point and his'"
            )
        got["learn_filter"] = text
    if group_tag is not None:
        tags = [t.strip() for t in group_tag.split(",")]
        if not 1 <= len(tags) <= MAX_LEVELS or not all(_TAG.fullmatch(t) for t in tags):
            out.problems.append(
                "the group tag is one tag's name, such as siteRef, or up to "
                f"{MAX_LEVELS} separated by commas, outermost first"
            )
        got["group_tag"] = ", ".join(tags)
    if every_s is not None:
        if isinstance(every_s, bool) or not isinstance(every_s, int) or not 60 <= every_s <= 86400:
            out.problems.append("how often is 60 to 86400 seconds (a minute to a day)")
        got["every_s"] = every_s
    if pause_ms is not None:
        if (
            isinstance(pause_ms, bool)
            or not isinstance(pause_ms, int)
            or not 0 <= pause_ms <= 60000
        ):
            out.problems.append("the pause between requests is 0 to 60000 milliseconds")
        got["pause_ms"] = pause_ms
    return got


def add_haystack_source(
    conn: psycopg.Connection,
    code: str,
    uri: str,
    label: str | None = None,
    credential: str | None = None,
    sign_in: str = "auto",
    ca_file: str | None = None,
    learn_filter: str | None = None,
    group_tag: str | None = None,
    every_s: int | None = None,
    pause_ms: int | None = None,
    by: str | None = None,
    commit: bool = False,
) -> HaystackSourceWrite:
    """A Haystack server Plenum reads. `code` names the source in provenance
    and starts its points' paths. `uri` is where its Haystack operations
    are. `credential` names a server login in the credential store: give
    Plenum a user of its own that may only read. `sign_in` is `auto` (ask
    the server), `haystack` (the protocol's own), `station` (a controller's
    web sign-in) or `basic`. `learn_filter` is which records Learn lists
    (`point and his`: points that keep history). `group_tag` is the tag
    that says what a point belongs to (`siteRef`). `every_s` is how often
    bound points are read for new history (900), `pause_ms` the pause
    between two requests (250). Nothing is read until a person asks for a
    Learn, and no history until a point is bound."""
    code = (code or "").strip().lower()
    label = (label or "").strip() or code
    out = HaystackSourceWrite(code=code, label=label)
    if not _CODE.fullmatch(code):
        out.problems.append("code must be lowercase letters, digits and dashes")
        return out
    with conn.cursor() as cur:
        cur.execute("select kind from acquisition_node where code = %s", (code,))
        if cur.fetchone():
            out.problems.append(f"a data source with the code {code!r} already exists")
        got = _checked(
            cur, out, uri or "", sign_in, credential, ca_file, learn_filter, group_tag,
            every_s, pause_ms,
        )  # fmt: skip
        if out.problems or not commit:
            conn.rollback()
            return out
        cur.execute(
            "insert into acquisition_node (code, label, kind) values (%s, %s, %s) "
            "returning id::text",
            (code, label, sync.KIND),
        )
        nid = cur.fetchone()[0]
        cur.execute(
            "insert into source_system (code, label, kind) values (%s, %s, 'bms') "
            "on conflict (code) do nothing",
            (sync.SOURCE_PREFIX + code, f"Haystack source {label}"),
        )
        got["node_id"] = nid
        names = ", ".join(got)
        marks = ", ".join(["%s"] * len(got))
        cur.execute(
            f"insert into haystack_source ({names}) values ({marks})",  # noqa: S608 - fixed names
            list(got.values()),
        )
    conn.commit()
    out.committed = True
    return out


def set_haystack_source(
    conn: psycopg.Connection,
    source: str,
    label: str | None = None,
    uri: str | None = None,
    credential: str | None = None,
    sign_in: str | None = None,
    ca_file: str | None = None,
    learn_filter: str | None = None,
    group_tag: str | None = None,
    every_s: int | None = None,
    pause_ms: int | None = None,
    enabled: bool | None = None,
    by: str | None = None,
    commit: bool = False,
) -> HaystackSourceWrite:
    """Change a Haystack source; only what is given changes. `credential` ""
    takes the login away, `ca_file` "" the certificate file. `enabled`
    false: Plenum stops reading the server. The reader takes a change up
    within seconds."""
    out = HaystackSourceWrite(action="set-haystack-source")
    with conn.cursor() as cur:
        try:
            nid, out.code, out.label = _source_row(cur, source)
        except LookupError as exc:
            out.problems.append(str(exc))
            conn.rollback()
            return out
        got = _checked(
            cur, out, uri, sign_in, credential, ca_file, learn_filter, group_tag, every_s, pause_ms
        )
        if enabled is not None:
            got["enabled"] = bool(enabled)
        if label is not None and label.strip():
            out.label = label.strip()
        if out.problems or not commit:
            conn.rollback()
            return out
        if label is not None and label.strip():
            cur.execute("update acquisition_node set label = %s where id = %s", (out.label, nid))
        if got:
            sets = ", ".join(f"{name} = %s" for name in got)
            cur.execute(
                f"update haystack_source set {sets} where node_id = %s",  # noqa: S608 - fixed names
                (*got.values(), nid),
            )
    conn.commit()
    out.committed = True
    return out


def haystack_sources(conn: psycopg.Connection) -> HaystackSourcesResult:
    """The Haystack sources: the server of each, whether the reader is
    signed in to it, how its last round went and what it has taken."""
    out = HaystackSourcesResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select n.code, n.label, h.uri, h.sign_in, cr.name, h.ca_file, h.learn_filter,
                   h.group_tag, h.every_s, h.pause_ms, h.enabled,
                   (select count(*) from connection c where c.node_id = n.id),
                   (select count(*) from connection c
                      join connection_point cp on cp.connection_id = c.id
                     where c.node_id = n.id and cp.missing_since is null),
                   (select count(*) from connection c
                      join connection_point cp on cp.connection_id = c.id
                      join point p on p.connection_point_id = cp.id
                     where c.node_id = n.id),
                   coalesce(k.samples, 0), coalesce(k.refused, 0), k.last_refusal, k.points_at,
                   case when g.points_asked_at is not null
                         and (k.points_at is null or k.points_at < g.points_asked_at)
                        then g.points_asked_at end,
                   k.samples_at,
                   s.heard_at, s.connected, s.since, s.last_error, s.signed_in_as, s.server,
                   s.cycle_at, s.cycle_s, s.cycle_points, coalesce(s.behind, 0),
                   coalesce(s.requests, 0), coalesce(s.failed, 0), s.pause_ms,
                   coalesce(s.learning, false), s.learn_error, now()
            from haystack_source h
            join acquisition_node n on n.id = h.node_id
            left join credential cr on cr.id = h.credential_id
            left join sync_contact k on k.node_id = n.id
            left join sync_setting g on g.node_id = n.id
            left join haystack_status s on s.node_id = n.id
            order by n.code
            """
        )
        for row in cur.fetchall():
            s = HaystackSource(*row[:19])
            s.last_sample_at = row[19]
            heard_at, connected = row[20], row[21]
            (
                s.since, s.last_error, s.signed_in_as, s.server, s.cycle_at, s.cycle_s,
                s.cycle_points, s.behind, s.requests, s.failed, s.pause_in_use_ms, s.learning,
                s.learn_error, now,
            ) = row[22:]  # fmt: skip
            if not s.enabled:
                s.status = "off"
            elif heard_at is None or now - heard_at > SILENT_AFTER:
                s.status = "no reader"
            else:
                s.status = "connected" if connected else "not connected"
            out.sources.append(s)
    conn.rollback()
    return out


# --- the reader's side ------------------------------------------------------------------


@dataclass
class ReadConfig:
    """What the reader needs to read one source."""

    node_id: str
    code: str
    uri: str
    sign_in: str
    ca_file: str | None
    username: str | None
    password: str | None
    learn_filter: str
    group_tag: str
    every_s: int
    pause_ms: int
    problem: str | None = None  # why it cannot be read (a login that cannot be opened)

    def fingerprint(self) -> tuple:
        """What a change of means signing in anew."""
        return (self.uri, self.sign_in, self.ca_file, self.username, self.password)

    def client(self, timeout: float = hc.TIMEOUT) -> hc.Client:
        return hc.Client(
            self.uri, self.username, self.password, self.sign_in, self.ca_file, timeout=timeout
        )


def read_config(conn: psycopg.Connection, source: str | None = None) -> list[ReadConfig]:
    """The sources to read, with the server login decrypted; with `source`,
    that one whether it is on or not. For the reader and `check` on the
    Plenum host only: never return this to a caller."""
    from plenum.ops.credentials import _decrypt

    out: list[ReadConfig] = []
    with conn.cursor() as cur:
        cur.execute(
            """
            select n.id::text, n.code, h.uri, h.sign_in, h.ca_file, cr.name, h.learn_filter,
                   h.group_tag, h.every_s, h.pause_ms
            from haystack_source h
            join acquisition_node n on n.id = h.node_id
            left join credential cr on cr.id = h.credential_id
            where case when %(s)s::text is null then h.enabled else n.code = %(s)s end
            order by n.code
            """,
            {"s": source.strip().lower() if source else None},
        )
        for nid, code, uri, sign_in, ca_file, cred, flt, tag, every_s, pause_ms in cur.fetchall():
            cfg = ReadConfig(
                nid, code, uri, sign_in, ca_file, None, None, flt, tag, every_s, pause_ms
            )
            if cred:
                try:
                    secret = _decrypt(cur, cred)
                    cfg.username, cfg.password = secret.username, secret.secret
                except Exception as exc:  # noqa: BLE001 - no key, or one that does not open it
                    cfg.problem = f"its login {cred} cannot be read: {exc}"
            out.append(cfg)
    conn.rollback()
    return out


def server_name(about: dict[str, Any]) -> str | None:
    """What a server says it is, in one line."""
    product = " ".join(
        str(about[k]) for k in ("productName", "productVersion") if isinstance(about.get(k), str)
    )
    module = " ".join(
        str(about[k]) for k in ("moduleName", "moduleVersion") if isinstance(about.get(k), str)
    )
    text = ", ".join(t for t in (product, module) if t)
    return text[:200] or None


def check(conn: psycopg.Connection, source: str, timeout: float = 20.0) -> HaystackCheck:
    """Try a source's address and login, and write nothing: sign in, ask the
    server what it is, read three of the points Learn would list and the
    last day of the first one's history. Five requests."""
    out = HaystackCheck()
    try:
        with conn.cursor() as cur:
            _source_row(cur, source)
        cfg = read_config(conn, source)[0]
    except LookupError as exc:
        conn.rollback()
        out.problems.append(str(exc))
        return out
    out.code, out.uri = cfg.code, cfg.uri
    if cfg.problem:
        out.problems.append(cfg.problem)
        return out
    try:
        client = cfg.client(timeout)
        out.signed_in_as = client.login()
        about = client.about()
        out.connected = True
        out.server = {
            k: v for k, v in about.items() if isinstance(v, str) and not k.endswith("Uri")
        }
        points = [to_point(r, cfg.group_tag) for r in client.read(cfg.learn_filter, 3)]
        out.points = [p for p in points if p]
        if out.points:
            now = dt.datetime.now(dt.UTC)
            first = out.points[0]
            rows = read_history(client, first["id"], now - SLICE, now)[0]
            out.history = {
                "point": first["name"],
                "samples": len(rows),
                "first": rows[0][0].isoformat() if rows else None,
                "last": rows[-1][0].isoformat() if rows else None,
            }
        client.close()
    except hc.HaystackError as exc:
        out.problems.append(str(exc))
    return out


def read_history(
    client: hc.Client,
    point: str,
    start: dt.datetime,
    end: dt.datetime,
    by_day: bool = False,
) -> tuple[list[tuple[dt.datetime, Any]], bool]:
    """One point's history after `start` and up to `end`. A server that
    refuses a range of times is asked for whole days instead, and what is
    outside is dropped here. -> (the rows, whether days had to be used: the
    caller asks that way from then on)."""
    if not by_day:
        try:
            rows = client.his_read(point, hc.since_range(start, end))
        except hc.ServerSaid:
            by_day = True
    if by_day:
        rows = client.his_read(point, hc.day_range(start, end))
    return [(ts, v) for ts, v in rows if start < ts <= end], by_day


def learn_asked(conn: psycopg.Connection, node_id: str) -> bool:
    """Has a person asked for a Learn that has not ended?"""
    with conn.cursor() as cur:
        cur.execute(
            "select g.points_asked_at is not null and "
            "(k.points_at is null or k.points_at < g.points_asked_at) "
            "from sync_setting g left join sync_contact k on k.node_id = g.node_id "
            "where g.node_id = %s",
            (node_id,),
        )
        row = cur.fetchone()
    conn.rollback()
    return bool(row and row[0])


def take_learned(
    conn: psycopg.Connection, cfg: ReadConfig, records: list[dict[str, Any]]
) -> dict[str, int]:
    """Hold what a Learn read as the source's whole point list: a point not
    in it is marked missing, never deleted."""
    points = [p for p in (to_point(r, cfg.group_tag) for r in records) if p]
    out = {"read": len(records), "listed": len(points), "added": 0, "changed": 0, "missing": 0}
    run = "learn-" + dt.datetime.now(dt.UTC).strftime("%Y%m%d%H%M%S")
    with conn.cursor() as cur:
        sync._seen(cur, cfg.node_id, SENDER)
        parts = [points[i : i + sync.MAX_POINTS] for i in range(0, len(points), sync.MAX_POINTS)]
        for i, part in enumerate(parts or [[]]):
            got = sync.take_points(
                cur, cfg.node_id, cfg.code, part, run=run, last=i == max(len(parts) - 1, 0)
            )
            for name in ("added", "changed", "missing"):
                out[name] += got[name]
    conn.commit()
    return out


def end_learn(conn: psycopg.Connection, node_id: str) -> None:
    """A Learn the server refused has ended too: the list is left as it was."""
    with conn.cursor() as cur:
        sync._seen(cur, node_id, SENDER)
        cur.execute("update sync_contact set points_at = now() where node_id = %s", (node_id,))
    conn.commit()


@dataclass
class Due:
    """One bound point and where its history is to be read from."""

    connection_point_id: str
    group: str
    external_id: str
    start: dt.datetime  # aware, UTC: history after this is wanted


def due(conn: psycopg.Connection, node_id: str) -> list[Due]:
    """The source's bound points in enabled groups, each with how far its
    history has been taken or asked for: never further back than Postgres
    keeps (older history goes to the landing table in the store)."""
    with conn.cursor() as cur:
        keep_from = sync._keep_from(cur)
        cur.execute(
            """
            select cp.id::text, coalesce(c.driver_config ->> 'sync_group', ''), cp.external_id,
                   greatest(m.received_through, u.asked_through, %s)
            from connection c
            join connection_point cp on cp.connection_id = c.id
            join point p on p.connection_point_id = cp.id
            left join sync_mark m on m.connection_point_id = cp.id
            left join haystack_cursor u on u.connection_point_id = cp.id
            where c.node_id = %s and c.enabled and p.topic is not null
              and cp.missing_since is null
              -- not asked for: a point of equipment out of service (0.45.0)
              and not exists (select 1 from equipment q
                              where q.id = p.equipment_id and not q.in_service)
            order by 4, 1
            """,
            (keep_from, node_id),
        )
        rows = cur.fetchall()
    conn.rollback()
    return [Due(cp, g, ext, start.replace(tzinfo=dt.UTC)) for cp, g, ext, start in rows]


def store_history(
    conn: psycopg.Connection,
    node_id: str,
    point: Due,
    rows: list[tuple[dt.datetime, Any]],
    end: dt.datetime,
    now: dt.datetime,
    error: str | None = None,
) -> int:
    """Write one request's rows and say how far the point has been asked
    for. An empty answer moves the point on only when its day is old enough
    to have settled (`SETTLE`): a recent one is asked for again, since a
    server that gathers history from controllers may fill it in later.
    -> samples taken."""
    taken = 0
    with conn.cursor() as cur:
        if rows:
            samples = [[ts.isoformat(), value] for ts, value in rows]
            got, _ = sync.take_samples(
                cur, node_id, [{"group": point.group, "id": point.external_id, "samples": samples}]
            )
            taken = got["accepted"]
        through = None
        if error is None and not rows and end <= now - SETTLE:
            through = end.astimezone(dt.UTC).replace(tzinfo=None)
        if through is not None or error is not None:
            cur.execute(
                """
                insert into haystack_cursor (connection_point_id, asked_through, last_error)
                values (%s, coalesce(%s, %s), %s)
                on conflict (connection_point_id) do update set
                    asked_through = greatest(haystack_cursor.asked_through,
                                             coalesce(%s, haystack_cursor.asked_through)),
                    asked_at = now(), last_error = excluded.last_error
                """,
                (
                    point.connection_point_id,
                    through,
                    point.start.astimezone(dt.UTC).replace(tzinfo=None),
                    (error or None) and error[:500],
                    through,
                ),
            )
        elif rows:
            cur.execute(
                "update haystack_cursor set last_error = null, asked_at = now() "
                "where connection_point_id = %s and last_error is not null",
                (point.connection_point_id,),
            )
    conn.commit()
    return taken


def report(conn: psycopg.Connection, node_id: str, **said: Any) -> None:
    """Say how a source's reading stands. Only what is given changes;
    `requests` and `failed` are added to what is there."""
    fields = {
        "connected", "last_error", "signed_in_as", "server", "cycle_at", "cycle_s",
        "cycle_points", "behind", "pause_ms", "learning", "learn_error",
    }  # fmt: skip
    sets = ["heard_at = now()"]
    args: dict[str, Any] = {"n": node_id, "c": bool(said.get("connected", False))}
    if "connected" in said:  # before `connected` itself is set: it compares with what was
        sets.append(
            "since = case when haystack_status.connected is distinct from %(c)s "
            "then now() else haystack_status.since end"
        )
    for name, value in said.items():
        if name in ("requests", "failed"):
            sets.append(f"{name} = haystack_status.{name} + %({name})s")
        elif name in fields:
            sets.append(f"{name} = %({name})s")
        else:
            raise ValueError(name)
        args[name] = value[:500] if isinstance(value, str) else value
    with conn.cursor() as cur:
        cur.execute(
            "insert into haystack_status (node_id, connected, since) values (%(n)s, false, now()) "
            "on conflict (node_id) do nothing",
            args,
        )
        cur.execute(
            "update haystack_status set " + ", ".join(sets) + " where node_id = %(n)s",  # noqa: S608 - fixed names
            args,
        )
        if said.get("connected"):
            sync._seen(cur, node_id, SENDER)
    conn.commit()
