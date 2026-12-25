"""Is the VOLTTRON on each node keeping up (0.48.2, docs/diagnostics.md).

A node's service, `plenum-node-sync`, says each minute which VOLTTRON
processes run on it and how many polls its driver skipped since it last
said so (`record`). Each minute Plenum counts the rounds of readings that
came against the rounds the devices' poll intervals make due (`count`).
From the two come one figure a node, the share of its polls on time over
the last hour, and a list of restarts and stalls.

Why both. The platform driver publishes a device's last values on time for
three poll intervals after it last read the device, so readings that come
on time do not prove a poll was made: the driver's own count of skipped
polls does. And a driver that is down, or a historian that does not write,
skips no poll: the readings that did not come say that.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import psycopg

DRIVER = "platform.driver"
PLATFORM = "platform"
PROXY = "proxy:"
# the driver versions whose log Plenum has been checked against: the count of
# skipped polls goes by the driver's own words
CHECKED_DRIVERS = ("2.0.0rc9",)

EVENT_DAYS = 90
NODE_FRESH = dt.timedelta(minutes=3)
WINDOW = dt.timedelta(hours=1)  # on time is judged over this long
LEAST = dt.timedelta(minutes=10)  # and not before this much of it is known
SILENT = dt.timedelta(hours=1)  # a device silent this long is not counted as due
LAG = dt.timedelta(minutes=2)  # a reading is late when it is not stored by then
CATCH_UP = dt.timedelta(minutes=10)
STALL = dt.timedelta(minutes=5)
SETTLE = dt.timedelta(minutes=10)  # a driver just started has not had time to stall
DOWN = dt.timedelta(minutes=5)

MAX_SERVICES = 40

_NAMES = {
    PLATFORM: "VOLTTRON platform",
    DRIVER: "Platform driver",
    "platform.historian": "Historian",
}
_PROTOCOLS = {"bacnet": "BACnet", "modbus": "Modbus"}


def service_name(name: str) -> str:
    if name.startswith(PROXY):
        kind = name[len(PROXY) :]
        return f"{_PROTOCOLS.get(kind, kind)} proxy"
    return _NAMES.get(name, name)


# --- what a node says ---------------------------------------------------------------------


def _number(v: object) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _services(doc: dict) -> list[tuple[str, str, float, bool]]:
    out = []
    for s in (doc.get("services") or [])[:MAX_SERVICES]:
        if not isinstance(s, dict):
            continue
        name, process, up = s.get("name"), s.get("id"), _number(s.get("up_s"))
        if isinstance(name, str) and name and isinstance(process, str) and up is not None:
            up = min(max(up, 0.0), 10 * 365 * 86400.0)
            out.append((name[:200], process[:60], up, s.get("by_plenum") is True))
    return out


def record(cur: psycopg.Cursor, node_id: str, doc: object, now: dt.datetime) -> dict[str, Any]:
    """Keep what a node said about its VOLTTRON. Returns the part to keep
    with its machine's figures (`node_report`); `skipped` is in it, for the
    caller to keep as a figure."""
    kept: dict[str, Any] = {}
    if not isinstance(doc, dict):
        return kept
    for key, most in (("version", 40), ("driver_version", 40)):
        if isinstance(doc.get(key), str):
            kept[key] = doc[key][:most]
    for key in ("log_error", "services_error"):
        if isinstance(doc.get(key), str):
            kept[key] = doc[key][:300]
    skipped = _number(doc.get("skipped"))
    if skipped is not None and skipped >= 0:
        kept["skipped"] = skipped
    if isinstance(doc.get("services"), list):
        installed = doc.get("installed")
        installed = {x for x in installed if isinstance(x, str)} if installed else set()
        _keep_services(cur, node_id, _services(doc), installed, now)
    return kept


def _keep_services(
    cur: psycopg.Cursor,
    node_id: str,
    services: list[tuple[str, str, float, bool]],
    installed: set[str],
    now: dt.datetime,
) -> None:
    cur.execute(
        "select name, process, started_at from node_service where node_id = %s for update",
        (node_id,),
    )
    before = {name: (process, at) for name, process, at in cur.fetchall()}
    running = {name: now - dt.timedelta(seconds=up) for name, _, up, _ in services}
    for name, process, up, by_plenum in services:
        started = now - dt.timedelta(seconds=up)
        was, was_started = before.get(name, (process, started))
        # an agent restarts with the platform and a proxy with the driver: one
        # restart, not one each. The process there was before is then older
        # than what started this one, also when it is a report later.
        parents = [PLATFORM, DRIVER] if name.startswith(PROXY) else [PLATFORM]
        with_another = any(name != p and p in running and was_started < running[p] for p in parents)
        if was != process and not with_another:
            cur.execute(
                "insert into node_event (node_id, service, kind, at, by_plenum) "
                "values (%s, %s, 'restart', %s, %s)",
                (node_id, name, started, by_plenum),
            )
        cur.execute(
            "insert into node_service (node_id, name, process, started_at, seen_at) "
            "values (%s, %s, %s, %s, %s) on conflict (node_id, name) do update set "
            "process = excluded.process, seen_at = excluded.seen_at, missing_since = null, "
            # the same process: its start does not move with the clocks
            "started_at = case when node_service.process = excluded.process "
            "then node_service.started_at else excluded.started_at end",
            (node_id, name, process, started, now),
        )
    for name in before.keys() - running.keys():
        if name != PLATFORM and not name.startswith(PROXY) and name not in installed:
            # an agent someone removed is not one that stopped
            cur.execute(
                "delete from node_service where node_id = %s and name = %s", (node_id, name)
            )
        else:
            cur.execute(
                "update node_service set missing_since = coalesce(missing_since, %s) "
                "where node_id = %s and name = %s",
                (now, node_id, name),
            )


# --- counting the readings, each minute ------------------------------------------------------

_ROUNDS = """
    select k.node_id::text, k.id::text, count(distinct d.ts), max(d.ts)
    from volttron.data d
    join volttron.topics t on t.topic_id = d.topic_id
    join point p on p.topic = t.topic_name
    join connection_point cp on cp.id = p.connection_point_id
    join connection k on k.id = cp.connection_id
    join acquisition_node n on n.id = k.node_id and n.kind = 'volttron'
    where d.ts > %s and d.ts <= %s and n.id = any(%s::uuid[])
    group by 1, 2
"""

_DUE = """
    select k.node_id::text, sum(1.0 / t.interval_s) filter (
               where dp.last_at > %s - greatest(%s, make_interval(secs => 3 * t.interval_s))),
           max(dp.last_at), min(t.interval_s)
    from device_poll dp
    join connection k on k.id = dp.connection_id and k.enabled and k.pushed_at is not null
    join tuning_profile t on t.id = k.tuning_id
    group by 1
"""


def _window_end(now: dt.datetime) -> dt.datetime:
    """Half past the last minute that is `LAG` old. The driver publishes on
    the minute, so the cut falls between two rounds and never in one."""
    m = (now - LAG).replace(second=0, microsecond=0)
    return m + dt.timedelta(seconds=30)


def count(cur: psycopg.Cursor, now: dt.datetime) -> list[tuple[str, str, float]]:
    """This minute's figures of every node that polls devices."""
    out: list[tuple[str, str, float]] = []
    end = _window_end(now)
    cur.execute(
        "select n.id::text, n.code, w.counted_through, w.stalled_since from acquisition_node n "
        "left join node_watch w on w.node_id = n.id where n.kind = 'volttron' order by n.code"
    )
    nodes = cur.fetchall()
    # nodes counted to the same time are read together: on most installs, all
    groups: dict[dt.datetime, list[str]] = {}
    for nid, _code, through, _since in nodes:
        if through is None or not end - CATCH_UP <= through <= end:
            through = end - dt.timedelta(minutes=1)
        groups.setdefault(through, []).append(nid)
    got: dict[str, int] = {}
    span: dict[str, float] = {}
    for start, ids in groups.items():
        for nid in ids:
            span[nid] = (end - start).total_seconds()
        utc = [x.astimezone(dt.UTC).replace(tzinfo=None) for x in (start, end)]
        cur.execute(_ROUNDS, (*utc, ids))
        rounds = cur.fetchall()
        for nid, _cid, n, _newest in rounds:
            got[nid] = got.get(nid, 0) + n
        cur.executemany(
            "insert into device_poll (connection_id, last_at) values (%s, %s) "
            "on conflict (connection_id) do update set "
            "last_at = greatest(device_poll.last_at, excluded.last_at)",
            [(cid, newest.replace(tzinfo=dt.UTC)) for _, cid, _, newest in rounds],
        )
    cur.execute(_DUE, (end, SILENT))
    due = {nid: (float(rate or 0), newest, least) for nid, rate, newest, least in cur.fetchall()}
    for nid, code, _through, stalled in nodes:
        m = f"node:{code}"
        rate, newest, least = due.get(nid, (0.0, None, None))
        expected = rate * span[nid]
        if span[nid] > 0 and (expected or got.get(nid)):
            out.append((m, "polls_due", round(expected, 3)))
            out.append((m, "polls_got", float(got.get(nid, 0))))
        since = _stalled(cur, nid, newest, least, end, now)
        if since is not None and stalled is None:
            cur.execute(
                "insert into node_event (node_id, service, kind, at) values (%s, %s, 'stall', %s)",
                (nid, DRIVER, since),
            )
        cur.execute(
            "insert into node_watch (node_id, counted_through, stalled_since) values (%s, %s, %s) "
            "on conflict (node_id) do update set counted_through = excluded.counted_through, "
            "stalled_since = excluded.stalled_since",
            (nid, end, (stalled or since) if since is not None else None),
        )
        share = _on_time(cur, m, now, expected, got.get(nid, 0))
        if share is not None:
            out.append((m, "on_time", share))
        cur.execute(
            "select count(*) from node_event where node_id = %s and not by_plenum and at > %s",
            (nid, now - dt.timedelta(hours=24)),
        )
        events = cur.fetchone()[0]
        cur.execute("select exists (select 1 from node_service where node_id = %s)", (nid,))
        if cur.fetchone()[0]:
            out.append((m, "restarts", float(events)))
    return out


def _stalled(
    cur: psycopg.Cursor,
    node_id: str,
    newest: dt.datetime | None,
    least: int | None,
    end: dt.datetime,
    now: dt.datetime,
) -> dt.datetime | None:
    """Since when nothing comes from a node whose driver runs, if so."""
    if newest is None or least is None:
        return None
    if end - newest <= max(STALL, dt.timedelta(seconds=3 * least)):
        return None
    cur.execute(
        "select 1 from node_service where node_id = %s and name = %s and missing_since is null "
        "and seen_at > %s and started_at < %s",
        (node_id, DRIVER, now - NODE_FRESH, now - SETTLE),
    )
    return newest if cur.fetchone() else None


@dataclass
class Hour:
    """A node's polls over the last hour."""

    due: float = 0.0
    got: float = 0.0
    skipped: float | None = None  # None: the node could not say
    minutes: int = 0

    @property
    def on_time(self) -> float | None:
        """The share on time, in %. A poll the driver skipped can also be a
        reading that did not come, so the larger of the two counts, not both."""
        if self.due <= 0 or self.minutes < LEAST.total_seconds() / 60:
            return None
        late = max(self.due - self.got, self.skipped or 0.0, 0.0)
        return round(max(0.0, 1 - late / self.due) * 100, 2)


def hour(cur: psycopg.Cursor, machine: str, now: dt.datetime) -> Hour:
    cur.execute(
        "select key, sum(value), count(*) from diag_sample where machine = %s and at > %s "
        "and at <= %s and key in ('polls_due', 'polls_got', 'polls_skipped') group by key",
        (machine, now - WINDOW, now),
    )
    h = Hour()
    for key, total, n in cur.fetchall():
        if key == "polls_due":
            h.due, h.minutes = total, n
        elif key == "polls_got":
            h.got = total
        else:
            h.skipped = total
    return h


def _on_time(
    cur: psycopg.Cursor, machine: str, now: dt.datetime, due: float, got: int
) -> float | None:
    h = hour(cur, machine, now)  # this minute's are not written yet
    h.due, h.got, h.minutes = h.due + due, h.got + got, h.minutes + 1
    return h.on_time


def forget(cur: psycopg.Cursor, now: dt.datetime) -> None:
    cur.execute("delete from node_event where at < %s", (now - dt.timedelta(days=EVENT_DAYS),))


# --- what the page and the warnings read --------------------------------------------------------


@dataclass
class Service:
    name: str
    started_at: dt.datetime
    missing_since: dt.datetime | None


@dataclass
class Event:
    service: str
    kind: str
    at: dt.datetime
    by_plenum: bool


@dataclass
class NodeState:
    code: str
    label: str | None
    reported_at: dt.datetime | None
    said: dict[str, Any] | None  # what the node last said; None: its package is older
    stalled_since: dt.datetime | None
    services: list[Service] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)  # the last 24 hours, newest first
    latest: list[Event] = field(default_factory=list)  # the last few, however old
    kinds: set[str] = field(default_factory=set)  # the protocols it polls over

    def fresh(self, now: dt.datetime, stale_min: float) -> bool:
        return self.reported_at is not None and now - self.reported_at < dt.timedelta(
            minutes=stale_min
        )

    def down(self) -> list[Service]:
        """The processes it had that are not running. With the platform down
        everything is: that is one thing to say. A proxy matters only while
        devices are read through it."""
        gone = [s for s in self.services if s.missing_since is not None]
        for first in (PLATFORM, DRIVER):
            top = [s for s in gone if s.name == first]
            if top:
                below = [s for s in gone if s.name.startswith(PROXY)]
                gone = top if first == PLATFORM else [s for s in gone if s not in below]
                break
        return [
            s for s in gone if not s.name.startswith(PROXY) or s.name[len(PROXY) :] in self.kinds
        ]

    def restarts(self) -> tuple[int, int, int]:
        """In 24 hours: restarts by Plenum, other restarts, stalls."""
        again = [e for e in self.events if e.kind == "restart"]
        mine = sum(e.by_plenum for e in again)
        return mine, len(again) - mine, len(self.events) - len(again)


def _order(name: str) -> tuple[int, str]:
    first = (PLATFORM, DRIVER)
    return (first.index(name) if name in first else 3 if name.startswith(PROXY) else 2, name)


def states(cur: psycopg.Cursor, now: dt.datetime) -> list[NodeState]:
    cur.execute(
        "select n.id::text, n.code, n.label, r.reported_at, r.figures -> 'volttron', "
        "w.stalled_since from acquisition_node n "
        "left join node_report r on r.node_id = n.id left join node_watch w on w.node_id = n.id "
        "where n.kind = 'volttron' order by n.code"
    )
    rows = cur.fetchall()
    out = {}
    for nid, code, label, at, said, stalled in rows:
        out[nid] = NodeState(code, label, at, said if isinstance(said, dict) else None, stalled)
    cur.execute("select node_id::text, name, started_at, missing_since from node_service")
    for nid, name, started, missing in cur.fetchall():
        if nid in out:
            out[nid].services.append(Service(name, started, missing))
    for s in out.values():
        s.services.sort(key=lambda x: _order(x.name))
    cur.execute(
        "select node_id::text, service, kind, at, by_plenum from ("
        "  select *, row_number() over (partition by node_id order by at desc, id desc) as i "
        "  from node_event) e where at > %s or i <= 5 order by at desc, id desc",
        (now - dt.timedelta(hours=24),),
    )
    for nid, service, kind, at, by_plenum in cur.fetchall():
        if nid in out:
            e = Event(service, kind, at, by_plenum)
            if at > now - dt.timedelta(hours=24):
                out[nid].events.append(e)
            if len(out[nid].latest) < 5:
                out[nid].latest.append(e)
    cur.execute(
        "select distinct node_id::text, kind from connection "
        "where enabled and pushed_at is not null"
    )
    for nid, kind in cur.fetchall():
        if nid in out:
            out[nid].kinds.add(kind)
    return list(out.values())
