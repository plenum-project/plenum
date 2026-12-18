"""Point data: a building's samples, sent to the store and kept flowing
(docs/publish.md, Point data; decisions 2026-12-03 and 2026-12-04).

A person starts a building (`start_streaming`): its points are published to
`point`, and from then on `stream`, run every few minutes by a timer, copies
their samples to `point_data`. Nothing else here is a person's act, so the
rules that keep an unreviewed thing from a reader are in what the job sends:

- only a point that was published, and only while what its numbers mean is
  what was published (`publish_points.setup_hash`). A point bound since, or
  changed in its binding, kind, unit or decoding, is held: its samples stay
  in Postgres and go when a person publishes the building's points again;
- the value is the finished one (`sample`: scaled and decoded), made when it
  is sent, from the point's setup at that moment;
- a point under a sampling rule (`ops.sampling`, 0.19.1) has only the samples
  the rule keeps sent: the first of each interval, or one when its value or
  a status flag changes and at least every heartbeat. The rule is the one
  the point was published under, and the last sample kept is remembered
  with the point, so a batch boundary changes nothing.

How far a point has been sent is `point_stream.sent_through`: the time of
its newest sample that was dealt with, which is its newest in the store
unless a rule left the last ones out. It moves only when the store has taken the
rows, so a sample that reaches Postgres late (a node catching up after an
outage) is still ahead of the mark and is sent.

A batch is one window of time for one building, written to
`point_stream_batch` before it is sent. If the run dies after the store took
the batch and before Postgres recorded it, the next run finds the batch
still written down and asks the store what it holds of it (`sent_already`,
by the batch's `sent_at`). What is there is recorded as sent and not sent
again; a batch that never arrived is sent as it was. A reader never sees a
repeat. Behind that, the store drops a batch it is given twice, and folds
any other repeat of a point and time into one row.

A sample that is sent late may be older than what a virtual point reading
its point was worked out to. The run says so to the virtual point
(`virtual_calc.mark_late`), in the transaction that records the batch, and
the stretch is worked out again (0.22.2).

`expire` is the other half (What Postgres keeps): samples older than the
window are deleted from Postgres once they are in the store, and never
before.
"""

from __future__ import annotations

import datetime as dt
import json
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg import sql

from plenum.ops import jobs, publish_points, service
from plenum.ops import publish as core
from plenum.ops.edit import Ambiguous, _resolve
from plenum.ops.results import Result, Sample
from plenum.ops.settings import get_setting
from plenum.publish import design
from plenum.publish.clickhouse import Store, StoreError

SAMPLE_DAYS = "publish.sample_days"
DEFAULT_SAMPLE_DAYS = 90
_LOCK = 0x706C6E73  # one streaming run at a time (pg advisory lock; "plns")
TARGET_ROWS = 200_000  # about how many samples one batch carries
SETTLE_S = 60  # a sample is sent once it is this old: its status flags are in by then
_DAY = dt.timedelta(days=1)
_TICK = dt.timedelta(microseconds=1)


def sample_days(conn: psycopg.Connection) -> int:
    """How many days Postgres keeps a sample that is in the store."""
    v = get_setting(conn, SAMPLE_DAYS) or ""
    return int(v) if v.isdigit() and int(v) > 0 else DEFAULT_SAMPLE_DAYS


# --- the switch -----------------------------------------------------------------


def start_streaming(
    conn: psycopg.Connection,
    building: str,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> core.PublishResult:
    """Start a building's point data: publish its points as they are now and
    turn its stream on. The samples Postgres already holds for them are sent
    first, by the job's next runs. Starting a building that was stopped
    publishes its points again, so what flows is what the person looked at.
    A dry run (the default) says what would be published."""
    r = core.publish(conn, design.POINTS, building, by=by, commit=commit, store=store, start=True)
    r.action = "start_streaming"
    return r


@dataclass
class StartAllResult(Result):
    """Start streaming every building that can and is not (0.42.1)."""

    action: str = "start_streaming_all"
    committed: bool = False
    # each building that would start: {building, code, points, again}; `again`
    # when it streamed before and was stopped
    buildings: list[dict[str, Any]] = field(default_factory=list)
    # buildings left out, with why: {building, code, why}
    skipped: list[dict[str, Any]] = field(default_factory=list)
    started: list[str] = field(default_factory=list)  # with commit: the ones that started
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def start_streaming_all(
    conn: psycopg.Connection,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    hidden: bool = False,
) -> StartAllResult:
    """Start the point data of every building that has bound points and is
    not streaming: each one as `start_streaming` does it, one after another.
    A building whose points wait on an area not yet published is left out
    and named (Publish all first). Hidden buildings are left out unless
    `hidden`. A dry run (the default) lists them. With `commit`, a building
    that fails is named in `problems` and the others still start."""
    result = StartAllResult()
    state = core.publish_status(conn)
    todo = []
    for b in state.buildings:
        p = b.points
        if p.streaming or not p.count or (b.hidden and not hidden):
            continue
        if p.blocked:
            result.skipped.append({"building": b.name, "code": b.code, "why": p.blocked})
            continue
        todo.append(b)
        result.buildings.append(
            {
                "building": b.name,
                "code": b.code,
                "points": p.count,
                "again": p.status != "never",
            }
        )
    if not commit or not todo:
        return result
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, by)
        except StoreError as exc:
            result.problems.append(f"nothing was started: {exc}")
            return result
    try:
        for b in todo:
            r = start_streaming(conn, b.id, by=by, commit=True, store=store)
            if r.committed:
                result.started.append(b.name)
            else:
                result.problems.append(f"{b.name}: {'; '.join(r.problems) or 'not started'}")
    finally:
        if opened is not None:
            opened.close()
    result.committed = bool(result.started)
    return result


@dataclass
class SwitchResult(Result):
    action: str = "stop_streaming"
    target: Sample | None = None
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def stop_streaming(
    conn: psycopg.Connection, building: str, by: str | None = None, commit: bool = False
) -> SwitchResult:
    """Stop copying a building's samples. What is in the store stays, and so
    does what each point has had sent: starting again goes on from there."""
    result = SwitchResult()
    with conn.cursor() as cur:
        try:
            bid, name, curie = _resolve(cur, building, kinds=("location",))
        except (ValueError, Ambiguous) as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        result.target = Sample(bid, name, curie)
        cur.execute("select streaming from point_stream_building where building_id = %s", (bid,))
        row = cur.fetchone()
        if row is None or not row[0]:
            result.problems.append(f"{name}'s point data is not streaming")
        elif commit:
            cur.execute(
                "update point_stream_building set streaming = false, stopped_at = now(), "
                "stopped_by = %s where building_id = %s",
                (by, bid),
            )
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- the job --------------------------------------------------------------------


@dataclass
class Streamed:
    id: str
    name: str | None = None
    flowing: int = 0  # points whose samples are sent
    waiting: int = 0  # bound points held for a person
    rows: int = 0  # samples sent by this run
    batches: int = 0
    newest: dt.datetime | None = None  # the newest sample this run sent (UTC)
    caught_up: bool = False  # nothing older than the settle time is left to send
    late: int = 0  # virtual points to work out again: an input's samples came late
    error: str | None = None


@dataclass
class StreamResult(Result):
    action: str = "stream"
    busy: bool = False  # another run holds the lock: this one did nothing
    rows: int = 0
    buildings: list[Streamed] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and not any(b.error for b in self.buildings)


_FETCH = """
    select s.point_id, s.ts_stored, s.value_num, s.value_bool, s.value_text,
           s.in_alarm, s.fault, s.overridden, s.out_of_service
    from point_stream ps
    join sample s on s.point_id = ps.point_id
    where ps.point_id = any(%(ids)s::uuid[])
      and (ps.sent_through is null or ps.sent_through < %(through)s)
      and s.ts_stored > %(after)s and s.ts_stored <= %(through)s
      and (ps.sent_through is null or s.ts_stored > ps.sent_through)
    order by s.point_id, s.ts_stored
"""

# the earliest sample still waiting across a building's points: per point, the
# first entry of its (topic_id, ts) index after how far it has been sent
_NEXT = """
    select min(n.ts)
    from point_stream ps
    join point p on p.id = ps.point_id
    join volttron.topics t on t.topic_name = p.topic
    cross join lateral (
        select d.ts from volttron.data d
        where d.topic_id = t.topic_id
          and d.ts > coalesce(ps.sent_through, %(floor)s) and d.ts <= %(through)s
        order by d.ts limit 1
    ) n
    where ps.point_id = any(%(ids)s::uuid[])
      and (ps.sent_through is null or ps.sent_through < %(through)s)
"""


def _utc(ts: dt.datetime) -> dt.datetime:
    return ts.replace(tzinfo=dt.UTC)


def _ms(ts: dt.datetime) -> dt.datetime:
    """A time as the store keeps it: to the millisecond."""
    return ts.replace(microsecond=ts.microsecond // 1000 * 1000)


def _keeps(rule: list, ts: dt.datetime, value: list) -> bool:
    """Whether a sampling rule keeps this sample. `rule` is the rule as it was
    published, with the time and the value of the last sample kept."""
    keep, last_ts, last = rule
    if last_ts is None:
        return True  # its first
    if "every_s" in keep:
        # one per interval, on the clock: the first sample of each interval
        every = keep["every_s"]
        return int(_utc(ts).timestamp()) // every > int(_utc(last_ts).timestamp()) // every
    if keep.get("change"):
        return value != last or (ts - last_ts).total_seconds() >= keep["heartbeat_s"]
    return True


def _note(conn: psycopg.Connection, bid: str, error: str | None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "update point_stream_building set last_run_at = now(), last_error = %s "
            "where building_id = %s",
            (error, bid),
        )
    conn.commit()


def _send(
    conn: psycopg.Connection,
    store: Store,
    one: Streamed,
    ids: list[str],
    oldest: dt.datetime,
    cutoff: dt.datetime,
    deadline: float,
) -> None:
    """Send one building's waiting samples, a window at a time, oldest first."""
    table = design.POINT_DATA
    mine = set(ids)
    at: dt.datetime | None = None  # how far this run has walked
    late: set[str] = set()  # the virtual points told that an input's samples came late
    while True:
        with conn.cursor() as cur:
            cur.execute(
                "select after_ts, through_ts, sent_at from point_stream_batch "
                "where building_id = %s",
                (one.id,),
            )
            batch = cur.fetchone()
            retry = batch is not None
            if batch is None:
                cur.execute(
                    "select min(coalesce(sent_through, %s)) from point_stream "
                    "where point_id = any(%s::uuid[]) "
                    "and (sent_through is null or sent_through < %s)",
                    (oldest - _TICK, ids, cutoff),
                )
                behind = cur.fetchone()[0]
                if behind is not None:
                    # go straight to the earliest sample that is waiting: a point
                    # that has never had a sample (or has been quiet for days)
                    # holds the mark back, and walking the empty days a window at
                    # a time can take longer than a run has (0.43.1)
                    cur.execute(_NEXT, {"ids": ids, "floor": oldest - _TICK, "through": cutoff})
                    nxt = cur.fetchone()[0]
                    behind = None if nxt is None else max(behind, nxt - _TICK)
                start = max(behind, at) if behind and at else behind
                if start is None or start >= cutoff:
                    conn.rollback()
                    one.caught_up = True
                    return
                # the window is sized for the points that are this far back: a
                # building catching up takes an hour or so at a time, one point
                # that has been quiet for a month is walked a day at a time
                cur.execute(
                    "select count(*) from point_stream where point_id = any(%s::uuid[]) "
                    "and (sent_through is null or sent_through < %s)",
                    (ids, start + _DAY),
                )
                minutes = min(max(TARGET_ROWS // max(cur.fetchone()[0], 1), 1), 1440)
                batch = (
                    start,
                    min(cutoff, start + dt.timedelta(minutes=minutes)),
                    _ms(dt.datetime.now(dt.UTC)),
                )
                cur.execute(
                    "insert into point_stream_batch (building_id, after_ts, through_ts, sent_at) "
                    "values (%s, %s, %s, %s)",
                    (one.id, *batch),
                )
                conn.commit()
            after, through, sent_at = batch
            # a batch that was already written down is one a run did not finish:
            # the store may hold it
            held = store.sent_already(table, sent_at, after, through) if retry else {}
            held = {p: v for p, v in held.items() if p in mine}
            # the points under a sampling rule, with the last sample of each that was kept
            cur.execute(
                "select point_id, keep, last_kept_ts, last_kept from point_stream "
                "where point_id = any(%s::uuid[]) and keep is not null",
                (ids,),
            )
            rules = {pid: [keep, at_, val] for pid, keep, at_, val in cur.fetchall()}
            # the points a sync source sends (0.30.0): their rows say so
            cur.execute(
                "select point_id from point_stream where point_id = any(%s::uuid[]) "
                "and row ->> 'origin' = 'sync'",
                (ids,),
            )
            synced = {r[0] for r in cur.fetchall()}
            # the points of equipment out of service (0.45.0): what they send from
            # the day it went out is looked at and not sent; what came before is
            out = {
                uuid.UUID(p): dt.datetime.combine(day, dt.time.min)
                for p, day in service.out_points(cur, ids).items()
            }
            touched: set[uuid.UUID] = set()
            cur.execute(_FETCH, {"ids": ids, "after": after, "through": through})
            rows: list[tuple] = []
            marks: dict[uuid.UUID, tuple[dt.datetime, int]] = {}
            kept_newest: dt.datetime | None = None
            span: dict[uuid.UUID, list[dt.datetime]] = {}  # each point's first and last kept
            for pid, ts, num, flag, text, *flags in cur:
                if held:
                    # recorded, not sent again: up to the newest the store has of it
                    # (the store keeps milliseconds)
                    top = held.get(str(pid))
                    if top is None or _ms(ts) > top[0].replace(tzinfo=None):
                        continue
                keep = True
                if pid in out and ts >= out[pid]:
                    keep = False
                elif pid in rules:
                    value = [float(num) if num is not None else None, flag, text, *flags]
                    keep = _keeps(rules[pid], ts, value)
                    if keep:
                        rules[pid][1:] = [ts, value]
                        touched.add(pid)
                if keep:
                    if not held:
                        rows.append(
                            (
                                pid,
                                _utc(ts),
                                num,
                                flag,
                                text,
                                *flags,
                                None,
                                "sync" if pid in synced else "device",
                                sent_at,
                            )
                        )
                    kept_newest = ts if kept_newest is None or ts > kept_newest else kept_newest
                    if pid in span:
                        span[pid][1] = ts
                    else:
                        span[pid] = [ts, ts]
                # looked at, kept or not: the point is done up to here
                marks[pid] = (ts, (marks[pid][1] if pid in marks else 0) + keep)
            store.append_rows(table, rows)  # a StoreError leaves the batch to be sent again
            sent = sum(m[1] for m in marks.values())
            if marks:
                cur.execute(
                    "update point_stream ps set sent_through = v.ts, "
                    "rows_sent = ps.rows_sent + v.n "
                    "from unnest(%s::uuid[], %s::timestamp[], %s::bigint[]) as v(id, ts, n) "
                    "where ps.point_id = v.id",
                    (
                        list(marks),
                        [m[0] for m in marks.values()],
                        [m[1] for m in marks.values()],
                    ),
                )
            if touched:
                cur.execute(
                    "update point_stream ps set last_kept_ts = v.ts, last_kept = v.val::jsonb "
                    "from unnest(%s::uuid[], %s::timestamp[], %s::text[]) as v(id, ts, val) "
                    "where ps.point_id = v.id",
                    (
                        list(touched),
                        [rules[p][1] for p in touched],
                        [json.dumps(rules[p][2]) for p in touched],
                    ),
                )
            if span:
                # samples older than what a virtual point is worked out to: it
                # works that stretch out again (0.22.2)
                from plenum.ops import virtual_calc

                late.update(virtual_calc.mark_late(cur, span))
                one.late = len(late)
            if kept_newest is not None:
                cur.execute(
                    "update point_stream_building set newest_sent = "
                    "greatest(coalesce(newest_sent, %s), %s) where building_id = %s",
                    (kept_newest, kept_newest, one.id),
                )
                one.newest = max(one.newest or _utc(kept_newest), _utc(kept_newest))
            cur.execute("delete from point_stream_batch where building_id = %s", (one.id,))
        conn.commit()
        one.rows += sent
        one.batches += 1
        at = through
        if time.monotonic() > deadline:
            return


def _run_said(r: StreamResult, _: dict) -> dict | None:
    if r.busy or not (r.buildings or r.problems):
        return None  # another run did the work, or no building is streaming
    return {
        "amount": r.rows,
        "unit": "samples",
        "error": jobs.first_error(r.problems, r.buildings),
    }


@jobs.timed("send", _run_said)
def stream(
    conn: psycopg.Connection,
    store: Store | None = None,
    budget_s: float = 240.0,
    now: dt.datetime | None = None,
) -> StreamResult:
    """Copy the waiting samples of every building whose point data is
    streaming to the store. Run every few minutes (a systemd timer on the
    host); a run works for about `budget_s` seconds and the next goes on
    from where it stopped, so a building catching up on weeks of samples
    never holds the others back for long. Safe to run twice at once: the
    second does nothing."""
    result = StreamResult()
    cutoff = (now or dt.datetime.now(dt.UTC)).astimezone(dt.UTC).replace(tzinfo=None)
    cutoff -= dt.timedelta(seconds=SETTLE_S)
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (_LOCK,))
        locked = cur.fetchone()[0]
    conn.commit()
    if not locked:
        result.busy = True
        return result
    opened = None
    try:
        with conn.cursor() as cur:
            cur.execute(
                "select b.building_id::text, e.name from point_stream_building b "
                "join entity e on e.id = b.building_id where b.streaming order by e.name"
            )
            buildings = cur.fetchall()
        conn.rollback()
        if not buildings:
            return result
        if store is None:
            try:
                store = opened = core.open_store(conn, "stream")
                store.append_rows(design.POINT_DATA, [])  # the table is there
            except StoreError as exc:
                result.problems.append(f"nothing was sent: {exc}")
                for bid, _ in buildings:
                    _note(conn, bid, str(exc))
                return result
        with conn.cursor() as cur:
            model = publish_points.load(cur, [])
            cur.execute(
                "select building_id::text, point_id::text, setup_hash from point_stream "
                "where removed_at is null"
            )
            published: dict[str, dict[str, str]] = {}
            for bid, pid, setup in cur.fetchall():
                published.setdefault(bid, {})[pid] = setup
            cur.execute("select min(ts) from volttron.data")
            oldest = cur.fetchone()[0]
        conn.rollback()
        deadline = time.monotonic() + budget_s / max(len(buildings), 1)
        for bid, name in buildings:
            one = Streamed(id=bid, name=name)
            result.buildings.append(one)
            live, was = model.setups.get(bid, {}), published.get(bid, {})
            # a virtual point has no samples to send: it is worked out in the
            # store after the run (ops.virtual_calc)
            ids = [p for p, h in live.items() if was.get(p) == h and p not in model.virtual]
            one.flowing = len(ids)
            one.waiting = sum(1 for p, h in live.items() if was.get(p) != h)
            if not ids or oldest is None:
                one.caught_up = True
                _note(conn, bid, None)
                continue
            try:
                _send(conn, store, one, ids, oldest, cutoff, deadline)
            except StoreError as exc:
                conn.rollback()
                one.error = str(exc)
            _note(conn, bid, one.error)
            result.rows += one.rows
            deadline += budget_s / len(buildings)
    finally:
        if opened is not None:
            opened.close()
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_unlock(%s)", (_LOCK,))
        conn.commit()
    return result


# --- what Postgres keeps --------------------------------------------------------


@dataclass
class Expired:
    keep_days: int = DEFAULT_SAMPLE_DAYS
    keep_from: str = ""
    dropped: int = 0  # days dropped whole: every sample in them was in the store
    trimmed: int = 0  # days that still hold samples not sent: only the sent ones were deleted
    rows_deleted: int = 0  # samples deleted from the trimmed days
    by_age: bool = False  # no analytics store is set up: days are dropped by age alone


# every topic a point's samples are filed under (its own, and its status
# flags'), with how far that point has been sent
_LIVE = """
    with live as (
        select t.topic_id, ps.sent_through
        from point p
        join volttron.topics t on t.topic_name = p.topic
        left join point_stream ps on ps.point_id = p.id and ps.removed_at is null
        union all
        select t.topic_id, ps.sent_through
        from point p
        join volttron.topics t on t.topic_name = p.topic || '.statusFlags'
        left join point_stream ps on ps.point_id = p.id and ps.removed_at is null
    )
"""


# `{}` is one day's partition, by name
_UNSENT = (
    _LIVE  # noqa: S608 - constants; the partition's name goes in as an identifier
    + """
    select exists (
        select 1 from {} d join live l on l.topic_id = d.topic_id
        where l.sent_through is null or d.ts > l.sent_through)
"""
)
_DELETE_SENT = (
    _LIVE  # noqa: S608 - constants; the partition's name goes in as an identifier
    + """
    delete from {} d where not exists (
        select 1 from live l where l.topic_id = d.topic_id
        and (l.sent_through is null or d.ts > l.sent_through))
"""
)


def expire(conn: psycopg.Connection, keep_days: int | None = None) -> Expired:
    """Delete the samples Postgres no longer needs to keep: those older than
    `keep_days` (the admin's setting when not given) that are in the store.
    A sample that has not been sent, because its building was not started,
    was stopped, or its point waits for a person, is never deleted by age.
    A sample filed under a topic no point has (its point was unbound) can
    never be sent, and goes with the days it is in. A sample a sampling rule
    did not keep was dealt with, and goes like one that was sent.

    Where no analytics store is set up there is nowhere to send a sample,
    and a day is dropped when it is older than `keep_days`, as before 0.19.0.

    The caller commits."""
    out = Expired(keep_days=keep_days or sample_days(conn))
    by_age = not core.store_settings(conn).configured
    with conn.cursor() as cur:
        cur.execute("select (current_date - %s::int)::date", (out.keep_days,))
        keep_from = cur.fetchone()[0]
        out.keep_from = keep_from.isoformat()
        if by_age:
            out.by_age = True
            cur.execute("select volttron_drop_partitions_before(%s)", (keep_from,))
            out.dropped = cur.fetchone()[0]
            return out
        cur.execute(
            """
            select c.relname
            from pg_inherits i
            join pg_class c on c.oid = i.inhrelid
            join pg_class p on p.oid = i.inhparent
            join pg_namespace ns on ns.oid = p.relnamespace
            where ns.nspname = 'volttron' and p.relname = 'data'
              and c.relname ~ '^data_\\d{8}$'
              and to_date(substr(c.relname, 6), 'YYYYMMDD') < %s
            order by c.relname
            """,
            (keep_from,),
        )
        for (name,) in cur.fetchall():
            part = sql.Identifier("volttron", name)
            cur.execute(sql.SQL(_UNSENT).format(part))
            if not cur.fetchone()[0]:
                cur.execute(sql.SQL("drop table {}").format(part))
                out.dropped += 1
                continue
            cur.execute(sql.SQL(_DELETE_SENT).format(part))
            out.trimmed += 1
            out.rows_deleted += cur.rowcount
    return out
