"""Diagnostics (0.24.0, docs/diagnostics.md): how the install is keeping up.

Three things happen here.

- **Collect.** Once a minute `plenum-web` reads its own host, both stores,
  what the nodes last reported and the size of the model, and writes each
  figure to `diag_sample` and into the week's row of `diag_week`.
- **Report.** The page, the command line and the MCP tool all read one
  answer: sections of figures, each with the series for its chart, in the
  recent view (24 hours) or the long-term one (a value a week).
- **Warn.** Each kind of figure has one line an admin can move. What is
  over its line now is a warning; it goes away by itself.

Nothing here changes the model or the store, and none of it needs the
data foundation: an install with only Postgres has a page, and the page
still answers when the store is the thing that is down.
"""

from __future__ import annotations

import datetime as dt
import json
import statistics
import threading
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum import __version__, machine
from plenum.ops import jobs, model_stamp, node_watch
from plenum.ops import publish as publish_ops
from plenum.ops.mechanical import _BUILDINGS
from plenum.ops.results import Result
from plenum.ops.settings import get_setting, set_setting
from plenum.publish.clickhouse import Store, StoreError

# --- what is kept, and for how long ----------------------------------------------

SAMPLE_DAYS = 30
JOB_DAYS = 90
PAGE_DAYS = 30
RECENT = dt.timedelta(hours=24)
RECENT_STEP_MIN = 5  # the recent chart: one value for every five minutes
NODE_FRESH = dt.timedelta(minutes=3)  # a node's figures older than this are not collected
_LOCK = 0x706C6E6D64696167  # "plnmdiag": one collector at a time
COLLECT_EVERY_S = 60.0
MIN_GAP_S = 50  # a second plenum-web on the same database adds nothing

# The web app's routes are timed into these buckets: a count for every
# request that took up to this many milliseconds, and one for the rest.
PAGE_BUCKETS = (5, 10, 25, 50, 100, 250, 500, 1000, 2500, 5000, 10000)

# --- the warning lines ---------------------------------------------------------------


@dataclass(frozen=True)
class LineDef:
    key: str
    label: str
    default: float
    unit: str
    low: float
    high: float


LINES = (
    LineDef("disk", "A disk is this full", 80, "%", 1, 100),
    LineDef("mem", "Memory in use, for ten minutes", 90, "%", 1, 100),
    LineDef("cpu", "Processor in use, for ten minutes", 90, "%", 1, 100),
    LineDef("stale_min", "A machine has not reported for", 10, "minutes", 2, 1440),
    LineDef(
        "fresh_min",
        "A streaming building, or a group of devices, has sent nothing for",
        15,
        "minutes",
        1,
        10080,
    ),
    LineDef("connections", "Postgres connections in use", 80, "%", 1, 100),
    LineDef("late", "Polls late or missed at a node, over an hour", 10, "%", 1, 100),
    LineDef(
        "restarts",
        "Restarts and stalls at a node in 24 hours, besides Plenum's own, more than",
        2,
        "times",
        0,
        1000,
    ),
)
_LINE = {d.key: d for d in LINES}
_SETTING = "diagnostics.line."
SUSTAINED = dt.timedelta(minutes=10)
SUSTAINED_MIN_SAMPLES = 5


def lines(conn: psycopg.Connection) -> dict[str, float]:
    """Every warning line as it is set."""
    out = {d.key: d.default for d in LINES}
    with conn.cursor() as cur:
        cur.execute("select key, value from setting where key like %s", (_SETTING + "%",))
        for key, value in cur.fetchall():
            name = key[len(_SETTING) :]
            try:
                if name in out and value is not None:
                    out[name] = float(value)
            except ValueError:
                pass
    conn.rollback()
    return out


@dataclass
class LineResult(Result):
    action: str = "set_diagnostics_line"
    key: str = ""
    value: float | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def set_line(conn: psycopg.Connection, key: str, value: float | None) -> LineResult:
    """Move a warning line; None puts it back where Plenum had it."""
    r = LineResult(key=key)
    d = _LINE.get(key)
    if d is None:
        r.problems.append(f"no warning line named {key!r}; they are: {', '.join(_LINE)}")
        return r
    if value is None:
        set_setting(conn, _SETTING + key, None)
        r.value = d.default
        return r
    if not d.low <= value <= d.high:
        r.problems.append(f"{d.label.lower()}: a number from {d.low:g} to {d.high:g} {d.unit}")
        return r
    set_setting(conn, _SETTING + key, f"{value:g}")
    r.value = value
    return r


# --- collecting -----------------------------------------------------------------------

Figure = tuple[str, str, float]  # machine, key, value


def _pct(used: float, total: float) -> float:
    return round(used / total * 100, 1) if total else 0.0


def _machine_figures(name: str, got: dict) -> list[Figure]:
    """A machine's own reading (`plenum.machine.read`) as figures."""
    out: list[Figure] = []
    if isinstance(got.get("cpu"), (int, float)):
        out.append((name, "cpu", float(got["cpu"])))
    total, used = got.get("mem_total"), got.get("mem_used")
    if isinstance(total, (int, float)) and isinstance(used, (int, float)) and total:
        out.append((name, "mem", _pct(used, total)))
    disks = got.get("disks")
    if isinstance(disks, dict):
        for mount, d in list(disks.items())[: machine.MAX_DISKS]:
            if isinstance(d, dict) and d.get("total"):
                out.append((name, f"disk:{mount}", _pct(d.get("used", 0), d["total"])))
    return out


def _postgres_figures(cur: psycopg.Cursor, now: dt.datetime) -> list[Figure]:
    out: list[Figure] = []
    cur.execute("select pg_database_size(current_database())")
    out.append(("postgres", "db_bytes", float(cur.fetchone()[0])))
    cur.execute(
        "select coalesce(sum(pg_total_relation_size(i.inhrelid)), 0) from pg_inherits i "
        "where i.inhparent = 'volttron.data'::regclass"
    )
    out.append(("postgres", "sample_bytes", float(cur.fetchone()[0])))
    cur.execute("select min(ts) from volttron.data")
    oldest = cur.fetchone()[0]
    if oldest is not None:
        held = now.replace(tzinfo=None) - oldest
        out.append(("postgres", "sample_days", round(max(0.0, held.total_seconds()) / 86400, 2)))
    cur.execute(
        "select count(*) filter (where backend_type = 'client backend'), "
        "current_setting('max_connections')::int, "
        "coalesce(max(extract(epoch from now() - query_start)) filter ("
        "  where state = 'active' and backend_type = 'client backend' "
        "  and pid <> pg_backend_pid()), 0) "
        "from pg_stat_activity"
    )
    used, most, longest = cur.fetchone()
    out.append(("postgres", "connections_n", float(used)))
    out.append(("postgres", "connections", _pct(used, most)))
    out.append(("postgres", "longest_query_s", round(float(longest), 1)))
    return out


# The newest sample in the store of each streaming building, from the points
# Plenum reads itself: a device a node polls, or an MQTT source it listens to
# (Plenum's own broker is one). A point a sync source or a Haystack source
# sends carries the source's own times and can arrive a day or two behind by
# nature: Home judges those by when their source was last in touch (0.44.2),
# and so does this page (0.45.2). A building whose points all come from such
# sources has no row here. -> (building, its name, newest sent), oldest first.
_STORE_BEHIND = """
    select ps.building_id::text, e.name, max(ps.sent_through)
    from point_stream ps
    join point_stream_building b on b.building_id = ps.building_id and b.streaming
    join entity e on e.id = ps.building_id
    join point p on p.id = ps.point_id
    left join connection_point cp on cp.id = p.connection_point_id
    left join connection k on k.id = cp.connection_id
    left join acquisition_node n on n.id = k.node_id
    where ps.removed_at is null and ps.sent_through is not null
      and k.id is not null
      and (n.kind <> 'sync' or exists (select 1 from mqtt_source m where m.node_id = n.id))
    group by 1, 2
    order by 3, 2
"""

# The sources that send history at their own pace (a sync source's sender, a
# Haystack source) with points in a streaming building, and when each was last
# in touch: the sender asking what to send, the Haystack reader reading.
_SYNC_TOUCH = """
    select n.code, coalesce(greatest(sc.seen_at, hs.heard_at), sc.seen_at, hs.heard_at)
    from acquisition_node n
    left join sync_contact sc on sc.node_id = n.id
    left join haystack_status hs on hs.node_id = n.id
    where n.kind = 'sync'
      and not exists (select 1 from mqtt_source m where m.node_id = n.id)
      and exists (
          select 1 from connection k
          join connection_point cp on cp.connection_id = k.id
          join point p on p.connection_point_id = cp.id
          join point_stream ps on ps.point_id = p.id and ps.removed_at is null
          join point_stream_building b on b.building_id = ps.building_id and b.streaming
          where k.node_id = n.id and k.enabled)
    order by 2 nulls first, 1
"""


# --- devices that went quiet (0.47.0) ---
#
# A building's newest sample says nothing about the devices that stopped while
# others in it still send: a whole protocol can go quiet and the building stay
# fresh. So devices are also judged as groups (what one node reads in one
# building over one protocol), and after a node takes new settings, by whether
# each device that was sending has sent since.
#
# Only devices a node polls: they have an interval to be late against. One
# device that stops is Device health's to show, not a warning here.

QUIET_LEAST = 3  # devices of a group quiet together before it is a warning
QUIET_SHARE = 0.5
BEFORE_CHANGE = dt.timedelta(hours=1)  # "was sending" when its node took new settings
_KIND_WORDS = {"bacnet": "BACnet", "distech-rest": "Distech", "modbus": "Modbus"}

_DEVICES = """
    select n.code, n.config_applied_at, ps.building_id::text, e.name, k.kind, k.label,
           t.interval_s, max(ps.sent_through)
    from point_stream ps
    join point_stream_building b on b.building_id = ps.building_id and b.streaming
    join entity e on e.id = ps.building_id
    join point p on p.id = ps.point_id
    join connection_point cp on cp.id = p.connection_point_id
    join connection k on k.id = cp.connection_id and k.enabled
    join tuning_profile t on t.id = k.tuning_id
    join acquisition_node n on n.id = k.node_id and n.kind = 'volttron'
    where ps.removed_at is null and ps.sent_through is not null
    group by n.code, n.config_applied_at, ps.building_id, e.name, k.kind, k.label, t.interval_s
    order by e.name, n.code, k.kind, k.label
"""


@dataclass
class _Device:
    node: str
    applied: dt.datetime | None  # when its node last took new settings
    building: str
    building_name: str
    kind: str
    label: str
    newest: dt.datetime
    quiet: bool

    @property
    def group(self) -> tuple[str, str, str]:
        return (self.building, self.node, self.kind)


def _devices(cur: psycopg.Cursor, now: dt.datetime, fresh_min: float) -> list[_Device]:
    cur.execute(_DEVICES)
    out = []
    for node, applied, building, name, kind, label, interval, newest in cur.fetchall():
        newest = newest.replace(tzinfo=dt.UTC)
        late = max(fresh_min * 60, 3 * interval)  # a device read once an hour is not late at 15
        quiet = (now - newest).total_seconds() > late
        out.append(_Device(node, applied, building, name, kind, label, newest, quiet))
    return out


def _quiet_groups(devices: list[_Device]) -> list[list[_Device]]:
    """The groups gone quiet while other devices of their building still send
    (a whole building behind is its own warning), each as its quiet devices."""
    sending = {d.building for d in devices if not d.quiet}
    groups: dict[tuple, list[_Device]] = {}
    for d in devices:
        groups.setdefault(d.group, []).append(d)
    out = []
    for g in groups.values():
        quiet = [d for d in g if d.quiet]
        if (
            g[0].building in sending
            and len(quiet) >= QUIET_LEAST
            and len(quiet) >= QUIET_SHARE * len(g)
        ):
            out.append(quiet)
    return out


def _not_back(devices: list[_Device]) -> dict[str, list[_Device]]:
    """node -> its devices that were sending when it last took new settings and
    have sent nothing since, once they are late. Nothing while no device of
    any node is sending: then it is the send that stopped."""
    out: dict[str, list[_Device]] = {}
    if all(d.quiet for d in devices):
        return out
    for d in devices:
        if d.applied and d.quiet and d.applied - BEFORE_CHANGE <= d.newest <= d.applied:
            out.setdefault(d.node, []).append(d)
    return out


def _named(devices: list[_Device], most: int = 5) -> str:
    names = [d.label for d in devices]
    more = len(names) - most
    return ", ".join(names[:most]) + (f" and {more} more" if more > 0 else "")


def _device_warnings(cur: psycopg.Cursor, now: dt.datetime, fresh_min: float) -> list[Warning]:
    devices = _devices(cur, now, fresh_min)
    out: list[Warning] = []
    told: set[tuple[str, str]] = set()
    for quiet in _quiet_groups(devices):
        d = quiet[0]
        of = sum(1 for x in devices if x.group == d.group)
        told |= {(x.node, x.label) for x in quiet}
        since = _ago((now - max(x.newest for x in quiet)).total_seconds())
        out.append(
            Warning(
                f"quiet:{d.node}/{d.kind}/{d.building}",
                f"{len(quiet)} of {of} {_KIND_WORDS.get(d.kind, d.kind)} devices in "
                f"{d.building_name} went quiet: nothing from them for {since}, while other "
                f"devices there still send (node {d.node})",
            )
        )
    for node, lost in _not_back(devices).items():
        lost = [d for d in lost if (d.node, d.label) not in told]
        if lost:
            when = _ago((now - lost[0].applied).total_seconds())
            n = len(lost)
            out.append(
                Warning(
                    f"node:{node}/not_back",
                    f"{n} device{'s have' if n != 1 else ' has'} not sent since node {node} "
                    f"took new settings {when} ago: {_named(lost)}",
                )
            )
    return out


def _model_figures(cur: psycopg.Cursor, now: dt.datetime, fresh_min: float) -> list[Figure]:
    out: list[Figure] = []
    cur.execute(
        f"""
        select
          (select count(*) from entity e join location l on l.id = e.id
            where e.brick_class in ({_BUILDINGS}) and e.origin <> 'operator-removed'
              and not location_hidden(l.id)),
          (select count(*) from equipment),
          (select count(*) from point),
          (select count(*) from point where connection_point_id is not null),
          (select count(*) from virtual_point),
          (select count(*) from connection),
          (select count(*) from acquisition_node where kind = 'volttron'),
          (select coalesce(sum(amount), 0) from job_run
            where job = 'send' and started_at > %s)
        """,  # noqa: S608
        (now - dt.timedelta(hours=24),),
    )
    names = (
        "buildings",
        "equipment",
        "points",
        "bound",
        "virtual",
        "devices",
        "nodes",
        "samples_day",
    )
    out += [("plenum", k, float(v)) for k, v in zip(names, cur.fetchone(), strict=True)]
    # freshness: how far the store is behind now for each streaming building,
    # and how far Postgres is, so a node that stopped and a send that
    # stopped can be told apart
    utc = now.astimezone(dt.UTC).replace(tzinfo=None)
    cur.execute(_STORE_BEHIND)
    behind = sorted(max(0.0, (utc - r[2]).total_seconds()) for r in cur.fetchall())
    if behind:
        out.append(("plenum", "fresh_store_worst_s", round(behind[-1])))
        out.append(("plenum", "fresh_store_median_s", round(statistics.median(behind))))
    devices = _devices(cur, now, fresh_min)
    if devices:
        out.append(("plenum", "polled_devices", float(len(devices))))
        out.append(("plenum", "quiet_devices", float(sum(d.quiet for d in devices))))
    # the sources judged by their last contact, as Home judges them (0.45.2)
    cur.execute(_SYNC_TOUCH)
    touch = cur.fetchall()
    if touch:
        out.append(("plenum", "sync_sources", float(len(touch))))
        heard = [(now - at).total_seconds() for _, at in touch if at is not None]
        if heard:
            out.append(("plenum", "fresh_sync_worst_s", round(max(0.0, max(heard)))))
    cur.execute("select max(ts) from volttron.data where ts > %s", (utc - dt.timedelta(days=2),))
    newest = cur.fetchone()[0]
    if newest is not None:
        out.append(("plenum", "fresh_pg_s", round(max(0.0, (utc - newest).total_seconds()))))
    return out


_ASYNC = (
    "OSIdleTimeNormalized",
    "OSMemoryTotal",
    "OSMemoryAvailable",
    "LoadAverage1",
)


def store_figures(store: Store, database: str) -> tuple[list[Figure], dict[str, Any]]:
    """What the data foundation says about its own host and about what Plenum
    keeps in it: figures to keep, and a few facts for the page (version).
    A store that will not show its system tables gives the sizes it can."""
    out: list[Figure] = []
    facts: dict[str, Any] = {}
    try:
        facts["version"] = store.query("SELECT version()")[0][0]
    except (StoreError, IndexError):
        pass
    try:
        got = dict(
            store.query(
                "SELECT metric, value FROM system.asynchronous_metrics "
                "WHERE metric IN {m:Array(String)}",
                {"m": list(_ASYNC)},
            )
        )
    except StoreError as exc:
        got = {}
        facts["machine_hidden"] = True
        facts["machine_error"] = _reason(exc)
    if "OSIdleTimeNormalized" in got:
        out.append(("store", "cpu", round((1 - float(got["OSIdleTimeNormalized"])) * 100, 1)))
    total, free = got.get("OSMemoryTotal"), got.get("OSMemoryAvailable")
    if total and free is not None:
        out.append(("store", "mem", _pct(float(total) - float(free), float(total))))
        facts["mem_total"] = float(total)
    try:
        seen: set[tuple[float, float]] = set()
        for name, free_b, total_b in store.query(
            "SELECT name, free_space, total_space FROM system.disks ORDER BY name"
        ):
            # several of the store's disks can be one file system: count it once
            if not total_b or (float(free_b), float(total_b)) in seen:
                continue
            seen.add((float(free_b), float(total_b)))
            out.append(
                ("store", f"disk:{name}", _pct(float(total_b) - float(free_b), float(total_b)))
            )
            facts.setdefault("disks", {})[str(name)] = float(total_b)
    except StoreError as exc:
        facts["machine_hidden"] = True
        facts.setdefault("machine_error", _reason(exc))
    try:
        sizes = store.query(
            "SELECT table, sum(bytes_on_disk), sum(rows) FROM system.parts "
            "WHERE database = {d:String} AND active GROUP BY table",
            {"d": database},
        )
        data = [(b, r) for t, b, r in sizes if t in ("point_data", "point_data_measured")]
        out.append(("store", "point_data_bytes", float(sum(b for b, _ in data))))
        out.append(
            ("store", "point_data_rows", float(sum(r for t, _, r in sizes if t == "point_data")))
        )
        out.append(("store", "published_bytes", float(sum(b for _, b, _ in sizes))))
        most = store.query(
            "SELECT max(c) FROM (SELECT count() AS c FROM system.parts "
            "WHERE database = {d:String} AND table = 'point_data' AND active GROUP BY partition)",
            {"d": database},
        )
        if most and most[0][0] is not None:
            out.append(("store", "parts_max", float(most[0][0])))
    except StoreError as exc:
        facts["sizes_error"] = _reason(exc)
    return out, facts


# What the store answered the last time it would not show Plenum its system
# tables (0.24.1): kept so the page can say why a section is empty, and what
# to grant. One setting, written only when it changes.
STORE_REFUSED = "diagnostics.store_refused"
STORE_GRANT = (
    "GRANT SELECT ON system.asynchronous_metrics, SELECT ON system.disks, "
    "SELECT ON system.parts TO {account}"
)


def _reason(exc: Exception) -> str:
    """The store's own words, short enough for a page: its first line."""
    text = " ".join(str(exc).split("\n", 1)[0].split())
    return text if len(text) <= 300 else text[:297] + "..."


def _keep_refusal(conn: psycopg.Connection, facts: dict[str, Any]) -> None:
    now = {k: facts[k] for k in ("machine_error", "sizes_error") if facts.get(k)}
    new = json.dumps(now, sort_keys=True) if now else None
    if get_setting(conn, STORE_REFUSED) != new:
        set_setting(conn, STORE_REFUSED, new)


def _refusal_help(said: str | None, account: str | None) -> str:
    """What to add to a note about figures the store would not give: its own
    words and the grant that usually answers them."""
    grant = STORE_GRANT.format(account=account or "<Plenum's store account>")
    out = f" The store said: {said}" if said else ""
    if out and not out.endswith("."):
        out += "."
    return (
        out + " An account that may grant on the store usually settles it with: "
        f"{grant} (runbook 10). Plenum asks again within a minute."
    )


def store_refusal(conn: psycopg.Connection) -> dict[str, str]:
    """`machine` and `sizes`: what the store said when it refused each, if it
    did the last time figures were taken."""
    try:
        got = json.loads(get_setting(conn, STORE_REFUSED) or "{}")
    except ValueError:
        return {}
    if not isinstance(got, dict):
        return {}
    return {k: str(got[f"{k}_error"]) for k in ("machine", "sizes") if got.get(f"{k}_error")}


def _write(cur: psycopg.Cursor, now: dt.datetime, figures: list[Figure]) -> None:
    if not figures:
        return
    week = now.astimezone(dt.UTC).date() - dt.timedelta(days=now.astimezone(dt.UTC).weekday())
    cur.executemany(
        "insert into diag_sample (machine, key, at, value) values (%s, %s, %s, %s) "
        "on conflict do nothing",
        [(m, k, now, v) for m, k, v in figures],
    )
    cur.executemany(
        "insert into diag_week (machine, key, week, total, n, highest) "
        "values (%s, %s, %s, %s, 1, %s) on conflict (machine, key, week) do update set "
        "total = diag_week.total + excluded.total, n = diag_week.n + 1, "
        "highest = greatest(diag_week.highest, excluded.highest)",
        [(m, k, week, v, v) for m, k, v in figures],
    )


@dataclass
class Collected(Result):
    action: str = "collect_diagnostics"
    busy: bool = False  # another collector did this minute
    figures: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def collect(
    conn: psycopg.Connection,
    store: Store | None = None,
    now: dt.datetime | None = None,
    host: dict | None = None,
) -> Collected:
    """Take this minute's figures and keep them. `store` and `host` are for
    tests; otherwise the store is the one in Settings, if any, and the host
    is read here."""
    now = (now or dt.datetime.now(dt.UTC)).replace(microsecond=0)
    result = Collected()
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (_LOCK,))
        locked = cur.fetchone()[0]
        cur.execute("select max(at) from diag_sample where machine = 'plenum' and key = 'points'")
        last = cur.fetchone()[0]
    conn.rollback()
    if not locked:
        result.busy = True
        return result
    try:
        if last is not None and (now - last).total_seconds() < MIN_GAP_S:
            result.busy = True
            return result
        fresh_min = lines(conn)["fresh_min"]
        figures = _machine_figures("host", host if host is not None else machine.read())
        with conn.cursor() as cur:
            cur.execute(
                "select n.code, r.figures from node_report r "
                "join acquisition_node n on n.id = r.node_id where r.reported_at > %s",
                (now - NODE_FRESH,),
            )
            for code, got in cur.fetchall():
                figures += _machine_figures(f"node:{code}", got if isinstance(got, dict) else {})
            figures += _postgres_figures(cur, now)
            figures += _model_figures(cur, now, fresh_min)
        conn.rollback()
        with conn.cursor() as cur:
            figures += node_watch.count(cur, now)
        conn.commit()
        configured = store is not None or publish_ops.store_settings(conn).configured
        if configured:
            opened = None
            try:
                if store is None:
                    store = opened = publish_ops.open_store(conn, "diagnostics")
                store.query("SELECT 1")  # does it answer at all
                got, facts = store_figures(store, _database(conn, store))
                figures += got
                figures.append(("store", "up", 1.0))
                _keep_refusal(conn, facts)
            except StoreError as exc:
                figures.append(("store", "up", 0.0))
                result.problems.append(f"the data foundation: {exc}")
            finally:
                if opened is not None:
                    opened.close()
        with conn.cursor() as cur:
            _write(cur, now, figures)
            if now.minute == 7:  # once an hour: what is past its keeping goes
                cur.execute(
                    "delete from diag_sample where at < %s",
                    (now - dt.timedelta(days=SAMPLE_DAYS),),
                )
                cur.execute(
                    "delete from job_run where started_at < %s",
                    (now - dt.timedelta(days=JOB_DAYS),),
                )
                cur.execute(
                    "delete from page_time where hour < %s", (now - dt.timedelta(days=PAGE_DAYS),)
                )
                node_watch.forget(cur, now)
        conn.commit()
        result.figures = len(figures)
        return result
    finally:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_unlock(%s)", (_LOCK,))
        conn.commit()


def _database(conn: psycopg.Connection, store: Store) -> str:
    return getattr(store, "database", None) or publish_ops.store_settings(conn).database


# --- the web app's pages time themselves -------------------------------------------------


class PageTimes:
    """Counts of how long each route took, held in memory between two
    collections and then added to `page_time`. One per web app."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._counts: dict[str, list] = {}  # route -> [n, total_ms, buckets]

    def add(self, route: str, ms: float) -> None:
        slot = len(PAGE_BUCKETS)
        for i, top in enumerate(PAGE_BUCKETS):
            if ms <= top:
                slot = i
                break
        with self._lock:
            c = self._counts.setdefault(route[:200], [0, 0.0, [0] * (len(PAGE_BUCKETS) + 1)])
            c[0] += 1
            c[1] += ms
            c[2][slot] += 1

    def flush(self, conn: psycopg.Connection, now: dt.datetime | None = None) -> int:
        with self._lock:
            counts, self._counts = self._counts, {}
        if not counts:
            return 0
        hour = (now or dt.datetime.now(dt.UTC)).replace(minute=0, second=0, microsecond=0)
        with conn.cursor() as cur:
            cur.executemany(
                "insert into page_time (hour, route, n, total_ms, buckets) "
                "values (%s, %s, %s, %s, %s) on conflict (hour, route) do update set "
                "n = page_time.n + excluded.n, total_ms = page_time.total_ms + excluded.total_ms, "
                "buckets = (select array_agg(a + b order by i) from unnest("
                "page_time.buckets, excluded.buckets) with ordinality as t(a, b, i))",
                [(hour, route, c[0], c[1], c[2]) for route, c in counts.items()],
            )
        conn.commit()
        return len(counts)


def _percentile(buckets: list[int], share: float) -> float | None:
    """The top of the bucket the `share` of requests fall within, in ms."""
    total = sum(buckets)
    if not total:
        return None
    seen = 0
    for i, n in enumerate(buckets):
        seen += n
        if seen >= total * share:
            return float(PAGE_BUCKETS[i]) if i < len(PAGE_BUCKETS) else float("inf")
    return None


# --- a node says how its machine is --------------------------------------------------------

MAX_NODE_VERSION = 40


def report_from_node(
    conn: psycopg.Connection, token: str, report: dict, peer: str | None = None
) -> dict:
    """What `plenum-node-sync` sends about its own machine each minute: the
    version of the Plenum packages on it and `plenum.machine.read()`'s
    figures, and from 0.48.2 what its VOLTTRON is doing (`node_watch`). A node
    reports on itself only, by its token."""
    from plenum.ops import credentials as credential_ops
    from plenum.ops.node_sync import _refused

    if not isinstance(report, dict):
        raise ValueError("a report is an object")
    version = report.get("version")
    version = str(version)[:MAX_NODE_VERSION] if version else None
    got = report.get("machine")
    kept: dict[str, Any] = {}
    if isinstance(got, dict):
        for key in ("host", "os"):
            if isinstance(got.get(key), str):
                kept[key] = got[key][:120]
        for key in ("cpu", "mem_total", "mem_used", "cores"):
            if isinstance(got.get(key), (int, float)) and not isinstance(got.get(key), bool):
                kept[key] = got[key]
        disks = got.get("disks")
        if isinstance(disks, dict):
            kept["disks"] = {
                str(m)[:200]: {"total": d["total"], "used": d.get("used", 0)}
                for m, d in list(disks.items())[: machine.MAX_DISKS]
                if isinstance(d, dict)
                and isinstance(d.get("total"), (int, float))
                and isinstance(d.get("used", 0), (int, float))
            }
    with conn.cursor() as cur:
        try:
            _tid, nid, code = credential_ops.node_for_token(cur, token)
        except credential_ops.Denied:
            _refused(conn, peer)
            raise
        if isinstance(report.get("volttron"), dict):
            now = dt.datetime.now(dt.UTC)
            said = kept["volttron"] = node_watch.record(cur, nid, report["volttron"], now)
            if "skipped" in said:
                _write(cur, now, [(f"node:{code}", "polls_skipped", said["skipped"])])
        cur.execute(
            "insert into node_report (node_id, reported_at, version, figures) "
            "values (%s, now(), %s, %s) on conflict (node_id) do update set "
            "reported_at = now(), version = excluded.version, figures = excluded.figures",
            (nid, version, psycopg.types.json.Jsonb(kept)),
        )
    conn.commit()
    return {"ok": True}


# --- warnings ---------------------------------------------------------------------------------


@dataclass
class Warning:
    id: str  # which figure: "host/disk:/", "job/send", "node:node-1/stale"
    text: str


def _machine_name(m: str) -> str:
    if m == "host":
        return "the Plenum host"
    if m == "store":
        return "the data foundation's host"
    if m.startswith("node:"):
        return f"node {m[5:]}"
    return m


def _ago(seconds: float) -> str:
    s = max(0, int(seconds))
    if s < 90:
        return f"{s} seconds"
    if s < 5400:
        return f"{round(s / 60)} minutes"
    if s < 129600:
        return f"{round(s / 3600)} hours"
    return f"{round(s / 86400)} days"


@dataclass
class _JobState:
    job: str
    runs: int = 0
    last_at: dt.datetime | None = None
    last_seconds: float | None = None
    last_amount: int | None = None
    last_unit: str | None = None
    last_scope: str | None = None
    last_error: str | None = None
    gap_s: float | None = None  # the usual time between its runs


def _job_states(cur: psycopg.Cursor) -> dict[str, _JobState]:
    out = {j: _JobState(j) for j in jobs.JOBS}
    cur.execute(
        "select job, started_at, seconds, amount, unit, scope, error from ("
        "  select *, row_number() over (partition by job order by started_at desc) as i "
        "  from job_run) r where i <= 20 order by job, started_at desc"
    )
    starts: dict[str, list[dt.datetime]] = {}
    for job, at, seconds, amount, unit, scope, error in cur.fetchall():
        st = out.get(job)
        if st is None:
            continue
        if st.runs == 0:
            st.last_at, st.last_seconds, st.last_amount = at, seconds, amount
            st.last_unit, st.last_scope, st.last_error = unit, scope, error
        st.runs += 1
        starts.setdefault(job, []).append(at)
    for job, at in starts.items():
        gaps = [(a - b).total_seconds() for a, b in zip(at, at[1:], strict=False)]
        if len(gaps) >= 2 and job != "publish":  # a person's publish has no schedule
            out[job].gap_s = statistics.median(gaps)
            if job == "backup":  # a few by hand in an hour are not a schedule
                out[job].gap_s = max(out[job].gap_s, 86400.0)
    return out


def _node_warnings(
    nodes: list[node_watch.NodeState],
    on_time: dict[str, float],
    now: dt.datetime,
    line: dict[str, float],
) -> list[Warning]:
    """What is wrong with VOLTTRON itself on each node. A node that has
    stopped reporting has its own warning, and what it said last is old."""
    out: list[Warning] = []
    for n in nodes:
        m = f"node:{n.code}"
        fresh = n.fresh(now, line["stale_min"])
        down = [s for s in n.down() if now - s.missing_since >= node_watch.DOWN] if fresh else []
        for s in down:
            out.append(
                Warning(
                    f"{m}/down:{s.name}",
                    f"the {node_watch.service_name(s.name)} on node {n.code} has not been "
                    f"running for {_ago((now - s.missing_since).total_seconds())}",
                )
            )
        if n.stalled_since and fresh:
            out.append(
                Warning(
                    f"{m}/stalled",
                    f"node {n.code} is stalled: its driver is running, and no reading has come "
                    f"from any of its devices for {_ago((now - n.stalled_since).total_seconds())}",
                )
            )
        late = 100 - on_time.get(m, 100.0)
        # stopped or stalled says it already
        if late > line["late"] and not down and not n.stalled_since:
            out.append(
                Warning(
                    f"{m}/late",
                    f"{late:.0f}% of the polls on node {n.code} were late or missed "
                    "in the last hour",
                )
            )
        _mine, others, stalls = n.restarts()
        if others + stalls > line["restarts"]:
            out.append(
                Warning(
                    f"{m}/restarts",
                    f"VOLTTRON on node {n.code} restarted or stalled {others + stalls} times in "
                    "24 hours, besides the restarts Plenum made for new settings",
                )
            )
    return out


def _warnings(
    cur: psycopg.Cursor, now: dt.datetime, line: dict[str, float], states: dict[str, _JobState]
) -> list[Warning]:
    out: list[Warning] = []
    on_time: dict[str, float] = {}  # node -> the share of its polls on time
    cur.execute(
        "select machine, key, min(value), max(value), count(*), "
        "(array_agg(value order by at desc))[1] from diag_sample "
        "where at > %s group by machine, key order by machine, key",
        (now - SUSTAINED,),
    )
    for m, key, low, high, n, latest in cur.fetchall():
        where = _machine_name(m)
        if key.startswith("disk:") and latest > line["disk"]:
            out.append(Warning(f"{m}/{key}", f"disk {key[5:]} on {where} is {latest:.0f}% full"))
        elif key in ("cpu", "mem") and n >= SUSTAINED_MIN_SAMPLES and low > line[key]:
            what = "processor" if key == "cpu" else "memory"
            out.append(
                Warning(
                    f"{m}/{key}",
                    f"{what} on {where} has been over {line[key]:g}% for ten minutes "
                    f"(now {latest:.0f}%)",
                )
            )
        elif m == "store" and key == "up" and n >= SUSTAINED_MIN_SAMPLES and high == 0:
            out.append(Warning("store/up", "the data foundation has not answered for ten minutes"))
        elif m == "postgres" and key == "connections" and latest > line["connections"]:
            out.append(
                Warning(
                    "postgres/connections",
                    f"Postgres has {latest:.0f}% of its connections in use",
                )
            )
        elif m == "plenum" and key == "fresh_store_worst_s" and latest > line["fresh_min"] * 60:
            cur.execute(_STORE_BEHIND)
            row = cur.fetchone()
            name = row[1] if row else "a building"
            out.append(
                Warning(
                    "plenum/fresh_store",
                    f"the newest sample in the data foundation for {name} is {_ago(latest)} old",
                )
            )
        elif m == "plenum" and key == "quiet_devices" and latest > 0:
            out += _device_warnings(cur, now, line["fresh_min"])
        elif m.startswith("node:") and key == "on_time":
            on_time[m] = latest
    out += _node_warnings(node_watch.states(cur, now), on_time, now, line)
    cur.execute(
        "select n.code, r.reported_at from node_report r "
        "join acquisition_node n on n.id = r.node_id where r.reported_at < %s order by n.code",
        (now - dt.timedelta(minutes=line["stale_min"]),),
    )
    for code, at in cur.fetchall():
        out.append(
            Warning(
                f"node:{code}/stale",
                f"node {code} has not reported for {_ago((now - at).total_seconds())}",
            )
        )
    cur.execute("select exists (select 1 from point_stream_building where streaming)")
    streaming = cur.fetchone()[0]
    for st in states.values():
        label = jobs.JOBS[st.job].lower()
        if st.last_at is None:
            continue
        age = (now - st.last_at).total_seconds()
        if st.last_error and (st.job != "publish" or age < 86400):
            out.append(Warning(f"job/{st.job}", f"{label} failed: {st.last_error}"))
        elif st.gap_s and st.last_seconds is not None and st.last_seconds > st.gap_s:
            out.append(
                Warning(
                    f"job/{st.job}",
                    f"{label} took {_ago(st.last_seconds)}, longer than the "
                    f"{_ago(st.gap_s)} between its runs",
                )
            )
        elif (
            st.gap_s and age > 3 * st.gap_s + 60 and (st.job in ("maintain", "backup") or streaming)
        ):
            out.append(
                Warning(
                    f"job/{st.job}",
                    f"{label} has not run for {_ago(age)}; it usually runs every {_ago(st.gap_s)}",
                )
            )
    return out


@dataclass
class Warnings(Result):
    action: str = "diagnostics_warnings"
    warnings: list[Warning] = field(default_factory=list)


def warnings(conn: psycopg.Connection, now: dt.datetime | None = None) -> Warnings:
    """What is over its line now. For Home and the menu: cheap."""
    now = now or dt.datetime.now(dt.UTC)
    line = lines(conn)
    with conn.cursor() as cur:
        got = _warnings(cur, now, line, _job_states(cur))
    conn.rollback()
    return Warnings(warnings=got)


# --- the report -----------------------------------------------------------------------------------


def _bytes(n: float | None) -> str:
    if n is None:
        return "not known"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} TB"


def _count(n: float | None) -> str:
    return "not known" if n is None else f"{n:,.0f}"


def _secs(s: float | None) -> str:
    if s is None:
        return "not known"
    if s < 1:
        return f"{s * 1000:.0f} ms"
    if s < 120:
        return f"{s:.1f} s"
    return _ago(s)


def _when(at: dt.datetime | None, now: dt.datetime) -> str:
    return "never" if at is None else f"{_ago((now - at).total_seconds())} ago"


@dataclass
class Row:
    label: str
    text: str
    warn: bool = False


@dataclass
class Chart:
    label: str
    unit: str  # "%", "bytes", "seconds", "count", "ms"
    points: list[list] = field(default_factory=list)  # [time, value]
    line: float | None = None  # the warning line, in the chart's unit
    top: float | None = None  # the chart's fixed top (100 for a share), else it fits


@dataclass
class Table:
    columns: list[str]
    rows: list[list[str]]


@dataclass
class Block:
    title: str | None = None
    rows: list[Row] = field(default_factory=list)
    chart: Chart | None = None
    table: Table | None = None
    note: str | None = None


@dataclass
class Group:
    title: str | None = None
    note: str | None = None
    warn: bool = False
    blocks: list[Block] = field(default_factory=list)


@dataclass
class Section:
    id: str
    title: str
    groups: list[Group] = field(default_factory=list)
    note: str | None = None


@dataclass
class LineState:
    key: str
    label: str
    value: float
    default: float
    unit: str


@dataclass
class Report(Result):
    action: str = "diagnostics"
    version: str = __version__
    view: str = "recent"
    at: dt.datetime | None = None
    collected_at: dt.datetime | None = None  # the last minute's figures; None: none yet
    warnings: list[Warning] = field(default_factory=list)
    lines: list[LineState] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)
    # the long-term view: the number of points each week, drawn behind every chart
    size: list[list] = field(default_factory=list)


class _Series:
    """Every kept figure of the view, read once: latest values and series."""

    def __init__(self, cur: psycopg.Cursor, now: dt.datetime, view: str):
        self.latest: dict[tuple[str, str], float] = {}
        self.at: dict[tuple[str, str], dt.datetime] = {}
        self.points: dict[tuple[str, str], list[list]] = {}
        cur.execute(
            "select distinct on (machine, key) machine, key, at, value from diag_sample "
            "where at > %s order by machine, key, at desc",
            (now - dt.timedelta(minutes=5),),
        )
        for m, k, at, v in cur.fetchall():
            self.latest[(m, k)] = v
            self.at[(m, k)] = at
        if view == "long":
            cur.execute(
                "select machine, key, week, total / n from diag_week order by machine, key, week"
            )
            for m, k, week, v in cur.fetchall():
                self.points.setdefault((m, k), []).append([week.isoformat(), round(v, 2)])
        else:
            cur.execute(
                "select machine, key, date_bin(%s, at, timestamptz '2000-01-01') as b, avg(value) "
                "from diag_sample where at > %s group by machine, key, b order by machine, key, b",
                (dt.timedelta(minutes=RECENT_STEP_MIN), now - RECENT),
            )
            for m, k, b, v in cur.fetchall():
                self.points.setdefault((m, k), []).append([b.isoformat(), round(v, 2)])

    def get(self, m: str, k: str) -> float | None:
        return self.latest.get((m, k))

    def chart(
        self,
        m: str,
        k: str,
        label: str,
        unit: str,
        line: float | None = None,
        top: float | None = None,
    ) -> Chart:
        return Chart(label, unit, self.points.get((m, k), []), line, top)

    def machines(self, prefix: str) -> list[str]:
        return sorted({m for m, _ in list(self.latest) + list(self.points) if m.startswith(prefix)})

    def keys(self, m: str, prefix: str) -> list[str]:
        return sorted(
            {
                k
                for mm, k in list(self.latest) + list(self.points)
                if mm == m and k.startswith(prefix)
            }
        )


def _devices_block(
    cur: psycopg.Cursor, s: _Series, now: dt.datetime, fresh_min: float, warned: set[str]
) -> Block:
    """The devices nodes poll: how many send, and whether each came back after
    its node last took new settings."""
    devices = _devices(cur, now, fresh_min)
    quiet = [d for d in devices if d.quiet]
    rows = [
        Row(
            "Sending now",
            f"{len(devices) - len(quiet)} of {len(devices)}",
            any(w.startswith("quiet:") for w in warned),
        )
    ]
    lost = _not_back(devices)
    applied = {d.node: d.applied for d in devices if d.applied}
    for node, at in sorted(applied.items()):
        if node in lost:
            n = len(lost[node])
            said = (
                f"{n} device{'s have' if n != 1 else ' has'} not sent since: {_named(lost[node])}"
            )
        elif (now - at).total_seconds() <= fresh_min * 60:
            said = "waiting for the devices to send again"
        else:
            said = "every device that was sending has sent since"
        rows.append(
            Row(
                f"Node {node}, new settings {_when(at, now)}",
                said,
                f"node:{node}/not_back" in warned,
            )
        )
    return Block(
        "Devices",
        rows,
        s.chart("plenum", "quiet_devices", "Devices not sending", "count"),
        note="The devices a node polls that have sent before. A warning when half or more of "
        "one kind in a building go quiet together, or a device does not send again after its "
        "node took new settings. One device alone is shown by Device health.",
    )


def _volttron_group(
    cur: psycopg.Cursor,
    s: _Series,
    n: node_watch.NodeState,
    now: dt.datetime,
    line: dict[str, float],
    warned: set[str],
) -> Group:
    """One node's VOLTTRON: its polls, its processes, its last restarts."""
    m = f"node:{n.code}"
    g = Group(f"Node {n.code}" + (f" ({n.label})" if n.label and n.label != n.code else ""))
    said = n.said or {}
    if n.said is None:
        g.note = (
            "This node does not say how its VOLTTRON is doing yet, so polls its driver "
            "skipped, restarts and stalls are not known. It does once its "
            "plenum-node-credentials package is 0.48.2 or later and plenum-node-sync has "
            "been restarted."
        )
    elif not n.fresh(now, line["stale_min"]):
        g.note = f"This node last reported {_when(n.reported_at, now)}; what is below is from then."
    g.warn = any(w.startswith((f"{m}/down:", f"{m}/stalled", f"{m}/restarts")) for w in warned)
    h = node_watch.hour(cur, m, now)
    share = s.get(m, "on_time")
    if h.skipped is not None:
        skipped = _count(h.skipped)
    else:
        skipped = "not known" + (f": {said['log_error']}" if said.get("log_error") else "")
    note = (
        "A poll is on time when the driver did not skip it and its readings were stored within "
        "two minutes. Storing new settings stops the driver for a moment, which costs a poll "
        "or two. A device silent for an hour is not counted: Device health shows it."
    )
    driver = said.get("driver_version")
    if driver and driver not in node_watch.CHECKED_DRIVERS and h.skipped is not None:
        note += (
            f" Plenum has not been checked against platform driver {driver}: "
            "it may log skipped polls in other words, and they would not be counted."
        )
    g.blocks.append(
        Block(
            "Polls",
            [
                Row(
                    "On time, the last hour",
                    "not known yet" if share is None else f"{share:.1f}%",
                    f"{m}/late" in warned,
                ),
                Row(
                    "Rounds of readings, the last hour",
                    f"{_count(h.got)} came of {_count(h.due)} due" if h.due else "none due",
                ),
                Row("Polls the driver skipped, the last hour", skipped),
            ],
            s.chart(m, "on_time", "Polls on time", "%", 100 - line["late"], 100),
            note=note,
        )
    )
    if n.said is None:
        return g
    rows = []
    if said.get("version") or driver:
        rows.append(
            Row("Version", f"{said.get('version') or 'not known'}, driver {driver or 'not known'}")
        )
    if said.get("services_error"):
        rows.append(Row("Processes", said["services_error"]))
    elif not n.services:
        rows.append(Row("Processes", "no VOLTTRON is running here as plenum-node-sync's user"))
    down = {x.name for x in n.down()}
    for x in n.services:
        if x.missing_since is None:
            text = f"running for {_ago((now - x.started_at).total_seconds())}"
        elif x.name.startswith(node_watch.PROXY) and x.name not in down:
            continue  # nothing is read through it, or its driver is down
        else:
            text = f"not running for {_ago((now - x.missing_since).total_seconds())}"
        rows.append(Row(node_watch.service_name(x.name), text, f"{m}/down:{x.name}" in warned))
    mine, others, stalls = n.restarts()
    rows += [
        Row("Restarts in 24 hours", str(others), f"{m}/restarts" in warned),
        Row("Restarts by Plenum, for new settings", str(mine)),
        Row("Stalls in 24 hours", str(stalls), f"{m}/stalled" in warned),
    ]
    g.blocks.append(
        Block(
            "Processes",
            rows,
            s.chart(m, "restarts", "Restarts and stalls in 24 hours", "count"),
            note="A stall is the driver running while nothing comes from any device. Plenum "
            "cannot tell a restart someone made by hand from one VOLTTRON made itself. "
            "Restarts within one minute count once.",
        )
    )
    if n.latest:
        g.blocks.append(
            Block(
                "Latest restarts and stalls",
                [
                    Row(
                        _when(e.at, now),
                        f"{node_watch.service_name(e.service)} "
                        + ("stalled" if e.kind == "stall" else "restarted")
                        + (" by Plenum, for new settings" if e.by_plenum else ""),
                    )
                    for e in n.latest
                ],
            )
        )
    return g


def _machine_blocks(
    s: _Series, m: str, line: dict[str, float], warned: set[str], detail: dict | None = None
) -> list[Block]:
    """Processor, memory and each disk of one machine."""
    detail = detail or {}
    blocks: list[Block] = []
    cpu = s.get(m, "cpu")
    if cpu is not None or s.points.get((m, "cpu")):
        rows = [Row("In use", "not known" if cpu is None else f"{cpu:.0f}%", f"{m}/cpu" in warned)]
        if detail.get("cores"):
            rows.insert(0, Row("Processors", str(detail["cores"])))
        blocks.append(
            Block("Processor", rows, s.chart(m, "cpu", "Processor in use", "%", line["cpu"], 100))
        )
    mem = s.get(m, "mem")
    if mem is not None or s.points.get((m, "mem")):
        rows = [Row("In use", "not known" if mem is None else f"{mem:.0f}%", f"{m}/mem" in warned)]
        if detail.get("mem_total"):
            rows.insert(0, Row("Total", _bytes(detail["mem_total"])))
        blocks.append(
            Block("Memory", rows, s.chart(m, "mem", "Memory in use", "%", line["mem"], 100))
        )
    for key in s.keys(m, "disk:"):
        full = s.get(m, key)
        name = key[5:]
        rows = [
            Row("Full", "not known" if full is None else f"{full:.0f}%", f"{m}/{key}" in warned)
        ]
        total = (detail.get("disks") or {}).get(name)
        if isinstance(total, dict):
            total = total.get("total")
        if total:
            rows.insert(0, Row("Size", _bytes(total)))
        blocks.append(
            Block(f"Disk {name}", rows, s.chart(m, key, f"Disk {name}", "%", line["disk"], 100))
        )
    return blocks


def _job_charts(cur: psycopg.Cursor, now: dt.datetime, view: str) -> dict[str, list[list]]:
    out: dict[str, list[list]] = {}
    if view == "long":
        cur.execute(
            "select key, week, total / n from diag_week where machine = 'job' "
            "and key not like '%%:amount' order by key, week"
        )
        for job, week, v in cur.fetchall():
            out.setdefault(job, []).append([week.isoformat(), round(v, 2)])
    else:
        cur.execute(
            "select job, started_at, seconds from job_run where started_at > %s "
            "order by job, started_at",
            (now - RECENT,),
        )
        for job, at, v in cur.fetchall():
            out.setdefault(job, []).append([at.isoformat(), round(v, 2)])
    return out


def _pages(cur: psycopg.Cursor, now: dt.datetime, view: str) -> Table:
    since = now - (dt.timedelta(days=PAGE_DAYS) if view == "long" else RECENT)
    cur.execute("select route, n, total_ms, buckets from page_time where hour > %s", (since,))
    by_route: dict[str, list] = {}
    for route, n, total, buckets in cur.fetchall():
        c = by_route.setdefault(route, [0, 0.0, [0] * (len(PAGE_BUCKETS) + 1)])
        c[0] += n
        c[1] += total
        for i, b in enumerate(buckets[: len(c[2])]):
            c[2][i] += b

    def ms(v: float | None) -> str:
        if v is None:
            return ""
        return f"over {PAGE_BUCKETS[-1]:,} ms" if v == float("inf") else f"up to {v:,.0f} ms"

    ranked = sorted(
        by_route.items(),
        key=lambda kv: (_percentile(kv[1][2], 0.5) or 0, kv[1][1] / kv[1][0]),
        reverse=True,
    )[:10]
    return Table(
        ["Route", "Requests", "Mean", "Half within", "19 in 20 within"],
        [
            [
                route,
                f"{c[0]:,}",
                f"{c[1] / c[0]:,.0f} ms",
                ms(_percentile(c[2], 0.5)),
                ms(_percentile(c[2], 0.95)),
            ]
            for route, c in ranked
        ],
    )


def report(
    conn: psycopg.Connection, view: str = "recent", now: dt.datetime | None = None
) -> Report:
    """Everything the page shows. `view` is `recent` (24 hours, a value
    every five minutes) or `long` (a value a week, since the first)."""
    if view not in ("recent", "long"):
        raise ValueError("view is recent or long")
    now = now or dt.datetime.now(dt.UTC)
    line = lines(conn)
    r = Report(view=view, at=now)
    r.lines = [LineState(d.key, d.label, line[d.key], d.default, d.unit) for d in LINES]
    store_set = publish_ops.store_settings(conn)
    with conn.cursor() as cur:
        s = _Series(cur, now, view)
        states = _job_states(cur)
        r.warnings = _warnings(cur, now, line, states)
        warned = {w.id for w in r.warnings}
        r.collected_at = s.at.get(("plenum", "points"))
        if view == "long":
            r.size = s.points.get(("plenum", "points"), [])

        # --- System
        cur.execute("show server_version")
        pg_version = cur.fetchone()[0]
        cur.execute("select max(version) from schema_migration")
        migration = cur.fetchone()[0]
        cur.execute(
            "select n.code, n.label, n.host, r.reported_at, r.version, r.figures "
            "from acquisition_node n left join node_report r on r.node_id = n.id "
            # an acquisition node, as the nodes list has it: a sync, MQTT or Haystack
            # source is a row of acquisition_node too, and has no machine to report (0.45.2)
            "where n.kind = 'volttron' order by n.code"
        )
        nodes = cur.fetchall()
        here = machine.read()
        system = Block(
            rows=[
                Row("Plenum", __version__),
                Row("Host", f"{here.get('host', 'not known')} ({here.get('os', 'not known')})"),
                Row("Postgres", pg_version),
                Row(
                    "Data foundation",
                    f"ClickHouse at {store_set.host}" if store_set.configured else "not set up",
                ),
                Row("Database migration", str(migration) if migration is not None else "none"),
            ]
        )
        # what Home and Publish keep is kept until this moves (0.28.2). On an
        # install nobody is editing it should be hours old: when it is always
        # minutes, the table named here is written all the time and is why
        # those pages work everything out again on every load
        changed = model_stamp.last_change(conn)
        if changed:
            system.rows.append(
                Row("Model last changed", f"{_when(changed[0], now)} (table {changed[1]})")
            )
        for code, _label, _host, _at, version, _figures in nodes:
            differs = bool(version) and version != __version__
            system.rows.append(
                Row(
                    f"Node {code}",
                    (version or "not reported: its packages are older than 0.24.0")
                    + (f", not the host's {__version__}" if differs else ""),
                    differs,
                )
            )
        r.sections.append(Section("system", "System", [Group(blocks=[system])]))

        # --- Machines
        machines = Section("machines", "Machines")
        machines.groups.append(
            Group("The Plenum host", blocks=_machine_blocks(s, "host", line, warned, here))
        )
        for code, label, host, at, _version, figures in nodes:
            m = f"node:{code}"
            g = Group(f"Node {code}" + (f" ({label})" if label and label != code else ""))
            if at is None:
                g.note = (
                    "This node has not reported. A node reports its machine once its "
                    "plenum-node-credentials package is 0.24.0 or later and plenum-node-sync "
                    "has been restarted."
                )
            else:
                g.warn = f"{m}/stale" in warned
                g.note = (
                    f"Last reported {_when(at, now)}" + (f", from {host}" if host else "") + "."
                )
                g.blocks = _machine_blocks(
                    s, m, line, warned, figures if isinstance(figures, dict) else {}
                )
            machines.groups.append(g)
        refused = store_refusal(conn) if store_set.configured else {}
        if store_set.configured:
            g = Group(
                "The data foundation's host", blocks=_machine_blocks(s, "store", line, warned)
            )
            up = s.get("store", "up")
            if up == 0:
                g.note = "The store did not answer the last time it was asked."
                g.warn = "store/up" in warned
            elif up is not None and not g.blocks:
                g.note = (
                    "The store does not show Plenum's account its system tables, so its "
                    "machine's figures are not available."
                ) + _refusal_help(refused.get("machine"), store_set.username)
            machines.groups.append(g)
        machines.note = (
            "Postgres on another host than Plenum's is not covered: Postgres answers for "
            "the database, not for the machine under it."
        )
        r.sections.append(machines)

        # --- VOLTTRON nodes (0.48.2)
        watched = node_watch.states(cur, now)
        if watched:
            r.sections.append(
                Section(
                    "nodes",
                    "VOLTTRON nodes",
                    [_volttron_group(cur, s, n, now, line, warned) for n in watched],
                    note="Whether the VOLTTRON that polls the devices is keeping up, and "
                    "whether it stays up.",
                )
            )

        # --- Stores
        stores = Section("stores", "Stores")
        pg = Group("Postgres")
        pg.blocks.append(
            Block(
                "Database",
                [Row("Size", _bytes(s.get("postgres", "db_bytes")))],
                s.chart("postgres", "db_bytes", "Database size", "bytes"),
            )
        )
        days = s.get("postgres", "sample_days")
        pg.blocks.append(
            Block(
                "Samples held",
                [
                    Row("Size", _bytes(s.get("postgres", "sample_bytes"))),
                    Row("Oldest", "none" if days is None else f"{days:.1f} days old"),
                ],
                s.chart("postgres", "sample_bytes", "Samples held", "bytes"),
            )
        )
        used = s.get("postgres", "connections_n")
        share = s.get("postgres", "connections")
        pg.blocks.append(
            Block(
                "Connections",
                [
                    Row(
                        "In use",
                        "not known"
                        if used is None
                        else f"{used:.0f} ({share:.0f}% of the most allowed)",
                        "postgres/connections" in warned,
                    ),
                    Row("Longest query running", _secs(s.get("postgres", "longest_query_s"))),
                ],
                s.chart(
                    "postgres", "connections", "Connections in use", "%", line["connections"], 100
                ),
            )
        )
        stores.groups.append(pg)
        if store_set.configured:
            ch = Group("The data foundation")
            ch.blocks.append(
                Block(
                    "Point data",
                    [
                        Row("Size", _bytes(s.get("store", "point_data_bytes"))),
                        Row("Samples", _count(s.get("store", "point_data_rows"))),
                        Row("Most parts in a partition", _count(s.get("store", "parts_max"))),
                    ],
                    s.chart("store", "point_data_bytes", "Point data size", "bytes"),
                )
            )
            ch.blocks.append(
                Block(
                    "Everything Plenum published",
                    [Row("Size", _bytes(s.get("store", "published_bytes")))],
                    s.chart("store", "published_bytes", "Published size", "bytes"),
                )
            )
            if refused.get("sizes"):
                ch.note = "The store would not give its sizes." + _refusal_help(
                    refused["sizes"], store_set.username
                )
            stores.groups.append(ch)
        r.sections.append(stores)

        # --- Size of the model
        model = Section(
            "model",
            "Size of the model",
            note="Read every other chart against these: work that grows in step with the "
            "points is healthy; work that grows faster is the early warning.",
        )
        g = Group()
        g.blocks.append(
            Block(
                "Points",
                [
                    Row("Points", _count(s.get("plenum", "points"))),
                    Row("Bound to a device", _count(s.get("plenum", "bound"))),
                    Row("Virtual", _count(s.get("plenum", "virtual"))),
                ],
                s.chart("plenum", "points", "Points", "count"),
            )
        )
        g.blocks.append(
            Block(
                "Model",
                [
                    Row("Buildings shown", _count(s.get("plenum", "buildings"))),
                    Row("Equipment", _count(s.get("plenum", "equipment"))),
                    Row("Devices", _count(s.get("plenum", "devices"))),
                    Row("Nodes", _count(s.get("plenum", "nodes"))),
                ],
                s.chart("plenum", "equipment", "Equipment", "count"),
            )
        )
        g.blocks.append(
            Block(
                "Samples",
                [Row("Sent to the store in 24 hours", _count(s.get("plenum", "samples_day")))],
                s.chart("plenum", "samples_day", "Samples sent in 24 hours", "count"),
            )
        )
        model.groups.append(g)
        r.sections.append(model)

        # --- Freshness
        fresh = Section("freshness", "Freshness")
        g = Group()
        worst = s.get("plenum", "fresh_store_worst_s")
        g.blocks.append(
            Block(
                "The data foundation",
                [
                    Row(
                        "Newest sample, the building furthest behind",
                        "no building streams points Plenum reads"
                        if worst is None
                        else f"{_ago(worst)} old",
                        "plenum/fresh_store" in warned,
                    ),
                    Row(
                        "Newest sample, the middle building",
                        "no building streams points Plenum reads"
                        if s.get("plenum", "fresh_store_median_s") is None
                        else f"{_ago(s.get('plenum', 'fresh_store_median_s'))} old",
                    ),
                ],
                s.chart(
                    "plenum",
                    "fresh_store_worst_s",
                    "Store behind now",
                    "seconds",
                    line["fresh_min"] * 60,
                ),
                note="From the points Plenum reads itself: devices its nodes poll and MQTT "
                "sources it listens to. Points a sync or Haystack source sends are judged "
                "below, by when the source was last in touch.",
            )
        )
        polled = s.get("plenum", "polled_devices")
        if polled:
            g.blocks.append(_devices_block(cur, s, now, line["fresh_min"], warned))
        sources = s.get("plenum", "sync_sources")
        if sources:
            touch = s.get("plenum", "fresh_sync_worst_s")
            g.blocks.append(
                Block(
                    "Sync sources",
                    [
                        Row("Sources with streaming points", _count(sources)),
                        Row(
                            "Longest since one was last in touch",
                            "none has been in touch yet" if touch is None else f"{_ago(touch)} ago",
                        ),
                    ],
                    s.chart("plenum", "fresh_sync_worst_s", "Out of touch now", "seconds"),
                    note="A sync or Haystack source's samples carry the source's own times "
                    "and can arrive hours or days late, so they are not judged by the "
                    "newest sample: as on Home, by when the source last asked what to send "
                    "or was read.",
                )
            )
        newest = s.get("plenum", "fresh_pg_s")
        g.blocks.append(
            Block(
                "Postgres",
                [
                    Row(
                        "Newest sample from any node",
                        "none in two days" if newest is None else f"{_ago(newest)} old",
                    )
                ],
                s.chart("plenum", "fresh_pg_s", "Postgres behind now", "seconds"),
                note="When Postgres is fresh and the store is not, the send has stopped. "
                "When neither is, the nodes have.",
            )
        )
        fresh.groups.append(g)
        r.sections.append(fresh)

        # --- Jobs
        section = Section("jobs", "Jobs")
        g = Group()
        charts = _job_charts(cur, now, view)
        for job, label in jobs.JOBS.items():
            st = states[job]
            rows = [
                Row(
                    "Last ran", _when(st.last_at, now), f"job/{job}" in warned and not st.last_error
                )
            ]
            if st.last_at is not None:
                rows.append(
                    Row(
                        "Took",
                        _secs(st.last_seconds),
                        bool(st.gap_s and st.last_seconds > st.gap_s),
                    )
                )
                if st.last_amount is not None:
                    handled = (
                        _bytes(st.last_amount)
                        if st.last_unit == "bytes"
                        else f"{st.last_amount:,} {st.last_unit or ''}".strip()
                    )
                    rows.append(Row("Handled", handled))
                if st.last_scope:
                    rows.append(Row("Of", st.last_scope))
                if st.gap_s:
                    rows.append(Row("Runs every", _ago(st.gap_s)))
                # a checks run that ended on its time worked, with more to do (0.45.3)
                more = (st.last_scope or "").startswith(jobs.MORE_TO_DO)
                rows.append(
                    Row(
                        "Result",
                        f"failed: {st.last_error}"
                        if st.last_error
                        else "worked, more to do"
                        if more
                        else "worked",
                        bool(st.last_error),
                    )
                )
            g.blocks.append(
                Block(
                    label,
                    rows,
                    Chart(f"{label}: run time", "seconds", charts.get(job, []), st.gap_s),
                )
            )
        section.groups.append(g)
        r.sections.append(section)

        # --- Pages
        table = _pages(cur, now, view)
        r.sections.append(
            Section(
                "pages",
                "Pages",
                [Group(blocks=[Block(table=table)])],
                note="The web app's ten slowest routes, "
                + ("over the last 30 days" if view == "long" else "over the last 24 hours")
                + ", as the server timed them. A browser's own time is not in it.",
            )
        )
    conn.rollback()
    return r
