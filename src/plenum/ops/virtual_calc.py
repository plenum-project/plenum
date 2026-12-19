"""Virtual points, worked out in the store (0.21.0;
docs/data-integration.md, When it is calculated, Lining the inputs up,
What it carries from its inputs).

The calculation is done by the store, on the store's samples: a formula
becomes one statement that reads `point_data` and writes `point_data`.
Samples are not brought back to Plenum.

    the grid      one time every `step_s` seconds, on the clock
    an input      at each time, its latest sample at or before it, if that
                  is no older than the input's limit: three steps, or
                  longer for an input that is sampled less often or sent
                  on change (its heartbeat). For a point set to leave a
                  gap (`missing` = 'gap', 0.45.2: a quantity used in an
                  interval) the limit is the step itself: a sample of its
                  own with `ts - step < sample <= ts`, nothing carried
    the row       all inputs measured: a value, `quality` empty
                  any estimated: a value, `quality` = 'estimated'
                  any excluded, or with nothing inside its limit: no row
                  `source` is 'calculated'

A virtual point is worked out

- after each run of the stream (`run`, called by `plenum store stream`),
  up to what the stream has sent of its building;
- over its whole history when it is first published, or published with
  another formula, step or unit (`restart`): in pieces, oldest first, a run
  carrying on where the last stopped;
- again over a stretch where an input was filled, excluded, corrected or
  had that undone (`mark`);
- again from the oldest sample of an input that reached the store after
  the point had passed its time (`mark_late`, called by the stream; 0.22.2):
  a node catching up after an outage, a point that was held and published
  again, a sample that was slow on its way.

Every piece is added under one `sent_at` and whatever the point had there
before is then deleted, so a piece can be done again and a reader never
keeps two rows for one time.

Not done: a sample older than its own point's newest in the store (out of
order within one point) is not sent by the stream at all, so it is not
picked up here either. And the late mark trusts that the stream and this
run do not overlap, which the timer's one service sees to: a `plenum
virtual run` by hand in the second a late batch is being sent could pass
those samples by.
"""

from __future__ import annotations

import datetime as dt
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum import formula as fx
from plenum.ops import jobs, quality, virtual
from plenum.ops import publish as core
from plenum.ops.quality_checks import _VALUE
from plenum.ops.results import Result
from plenum.publish import design
from plenum.publish.clickhouse import Store, StoreError

MAX_STEPS = 50_000  # one statement works out at most this many times
PREVIEW_STEPS = 20_000  # a preview covers at most this many
_DRAWN = 400  # a preview draws about this many values a line
_COLS = design.POINT_DATA.column_names
_T = "toDateTime64({%s:String}, 3, 'UTC')"
_EPOCH = dt.datetime(1970, 1, 1)  # noqa: DTZ001  UTC, as the store keeps it


def _text(t: dt.datetime) -> str:
    return quality._naive(t).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _floor(t: dt.datetime, step: int) -> dt.datetime:
    """The grid time at or before `t`."""
    s = int((quality._naive(t) - _EPOCH).total_seconds())
    return _EPOCH + dt.timedelta(seconds=s - s % step)


def _id(point: str) -> str:
    """A point id as the store is given it: nothing but a uuid gets in."""
    return f"toUUID('{uuid.UUID(point)}')"


@dataclass
class _In:
    id: str
    limit_s: int


def limit_s(step: int, interval: int | None, heartbeat: int | None) -> int:
    """How old an input's latest sample may be and still count."""
    return max(
        3 * step, 2 * (interval or 0), int(1.1 * (heartbeat or 0)) + (180 if heartbeat else 0)
    )


def _select(f: fx.Formula, inputs: list[_In], step: int, steps: int, gap: bool = False) -> str:
    """(ts, v, est) for `steps` grid times after {a}; inputs are read from
    {b} to {t}. Everything in it is from here: ids are uuids, numbers are
    numbers, the expression is `formula.store_sql`'s. `gap`: an input
    counts only with a sample inside the step itself (0.45.2)."""
    n = len(inputs)
    keys = "".join(f", materialize({_id(p.id)}) AS k{i}" for i, p in enumerate(inputs))
    q = (
        f"SELECT addSeconds({_T % 'a'}, toInt64((number + 1) * {int(step)})) AS ts{keys} "  # noqa: S608
        f"FROM numbers({int(steps)})"
    )
    for i, p in enumerate(inputs):
        q = (
            f"SELECT a.*, b.rv AS r{i}, b.rq AS q{i}, b.rts AS t{i} FROM ({q}) AS a "  # noqa: S608
            "ASOF LEFT JOIN (SELECT d.point_id AS k, d.ts AS rts, "
            f"toNullable({_VALUE}) AS rv, d.quality AS rq FROM {{db}}.point_data AS d "
            f"WHERE d.point_id = {_id(p.id)} AND d.ts > {_T % 'b'} AND d.ts <= {_T % 't'}"
            f") AS b ON a.k{i} = b.k AND a.ts >= b.rts"
        )
    if gap:
        here = " AND ".join(
            f"r{i} IS NOT NULL AND t{i} > addSeconds(ts, -{int(step)})" for i in range(n)
        )
    else:
        here = " AND ".join(
            f"r{i} IS NOT NULL AND dateDiff('second', t{i}, ts) <= {int(p.limit_s)}"
            for i, p in enumerate(inputs)
        )
    est = " OR ".join(f"ifNull(q{i} = 'estimated', 0)" for i in range(n))
    expr = fx.store_sql(f.tree, {}, [f"r{i}" for i in range(n)])
    return (
        f"SELECT ts, v, est FROM (SELECT ts, toNullable({expr}) AS v, "  # noqa: S608
        f"({est}) AS est FROM ({q}) WHERE {here}) WHERE v IS NOT NULL AND isFinite(v)"
    )


def _span(lo: dt.datetime, hi: dt.datetime, inputs: list[_In]) -> dict[str, str]:
    behind = max(p.limit_s for p in inputs)
    return {"a": _text(lo), "t": _text(hi), "b": _text(lo - dt.timedelta(seconds=behind))}


def _piece(
    store: Store,
    point: str,
    f: fx.Formula,
    inputs: list[_In],
    step: int,
    lo: dt.datetime,
    hi: dt.datetime,
    gap: bool = False,
) -> int:
    """Work the point out for the grid times in (lo, hi] and replace what
    it had there. Returns how many samples it has there now."""
    steps = int((hi - lo).total_seconds()) // step
    if steps <= 0:
        return 0
    now = dt.datetime.now(dt.UTC)
    stamp = _text(now.replace(microsecond=now.microsecond // 1000 * 1000))
    made = {
        "point_id": _id(point),
        "ts": "ts",
        "val_num": "v",
        "quality": "if(est, 'estimated', NULL)",
        "source": "'calculated'",
        "sent_at": _T % "s",
    }
    cols = ", ".join(made.get(c, "NULL") for c in _COLS)
    span = _span(lo, hi, inputs)
    store.change(
        f"INSERT INTO {{db}}.point_data ({', '.join(_COLS)}) SELECT {cols} "  # noqa: S608
        f"FROM ({_select(f, inputs, step, steps, gap)})",
        {**span, "s": stamp},
    )
    mine = f"point_id = {_id(point)} AND ts > {_T % 'a'} AND ts <= {_T % 't'}"
    args = {"a": span["a"], "t": span["t"], "s": stamp}
    old = store.query(
        f"SELECT count() FROM {{db}}.point_data WHERE {mine} AND sent_at != {_T % 's'}",  # noqa: S608
        args,
    )
    if int(old[0][0]):
        store.change(
            f"DELETE FROM {{db}}.point_data WHERE {mine} AND sent_at != {_T % 's'}",  # noqa: S608
            args,
        )
    got = store.query(
        f"SELECT count() FROM {{db}}.point_data WHERE {mine}",  # noqa: S608
        {"a": span["a"], "t": span["t"]},
    )
    return int(got[0][0])


# --- what is to be worked out -----------------------------------------------------


@dataclass
class _Point:
    id: str
    name: str
    building: str
    formula: str
    inputs: list[str]
    step: int
    through: dt.datetime | None
    restart: bool
    redo_from: dt.datetime | None
    redo_to: dt.datetime | None
    missing: str = "carry"  # or 'gap' (0.45.2)
    depth: int = 0


def _ready(cur: psycopg.Cursor) -> list[_Point]:
    """The virtual points that are published and still what was published,
    those that others read first."""
    from plenum.ops import publish_points

    live = publish_points.load(cur, []).setups
    cur.execute(
        """
        select v.point_id::text, e.name, ps.building_id::text, v.formula, v.inputs::text[],
               v.step_s, v.calculated_through, v.restart, v.redo_from, v.redo_to, v.missing,
               ps.setup_hash
        from virtual_point v
        join entity e on e.id = v.point_id
        join point_stream ps on ps.point_id = v.point_id and ps.removed_at is null
        join point_stream_building b on b.building_id = ps.building_id and b.streaming
        join point p on p.id = v.point_id
        where e.origin <> 'operator-removed'
          -- not worked out: a point of equipment out of service (0.45.0)
          and not exists (select 1 from equipment q
                          where q.id = p.equipment_id and not q.in_service)
        """
    )
    out = {}
    for *row, was in cur.fetchall():
        p = _Point(*row)
        if live.get(p.building, {}).get(p.id) == was:
            out[p.id] = p

    def depth(p: _Point, seen: tuple[str, ...] = ()) -> int:
        below = [out[i] for i in p.inputs if i in out and i not in seen]
        return 1 + max((depth(b, (*seen, p.id)) for b in below), default=0)

    for p in out.values():
        p.depth = depth(p)
    return sorted(out.values(), key=lambda p: (p.depth, p.name, p.id))


def _input_state(
    cur: psycopg.Cursor, p: _Point
) -> tuple[list[_In], dt.datetime | None, str | None]:
    """A point's inputs with their limits, how far they can be read (the
    earliest of what the stream sent of each input's building and what each
    virtual input is worked out to), and why not, when one cannot be read."""
    cur.execute(
        """
        select i.id::text, e.name, ps.row, b.newest_sent, v.point_id is not null,
               v.calculated_through, v.step_s, ps.point_id is not null, v.error
        from unnest(%s::uuid[]) with ordinality as i(id, n)
        left join entity e on e.id = i.id and e.origin <> 'operator-removed'
        left join point_stream ps on ps.point_id = i.id
        left join point_stream_building b on b.building_id = ps.building_id
        left join virtual_point v on v.point_id = i.id
        order by i.n
        """,
        (p.inputs,),
    )
    inputs, through = [], None
    for pid, name, row, newest, is_virtual, calculated, vstep, published, error in cur.fetchall():
        if name is None:
            return [], None, "a point its formula reads was removed: change the formula"
        if not published:
            return [], None, f"{name} is not in the store: publish its building's points"
        row = row or {}
        interval = vstep if is_virtual else row.get("sample_interval_s")
        inputs.append(_In(pid, limit_s(p.step, interval, row.get("heartbeat_s"))))
        at = calculated if is_virtual else newest
        if at is None and is_virtual and error:
            return inputs, None, f"it reads {name}, which is stopped: {error}"  # 0.45.1
        if at is None:
            return inputs, None, None  # nothing of it yet: wait
        through = at if through is None or at < through else through
    return inputs, through, None


def mark(cur: psycopg.Cursor, point_id: str, first: dt.datetime, last: dt.datetime) -> None:
    """A point's samples changed in [first, last] (a fill, an exclusion, a
    correction, or one undone): the virtual points that read it work that
    stretch out again on their next run."""
    cur.execute(
        "update virtual_point set redo_from = least(coalesce(redo_from, %(a)s), %(a)s), "
        "redo_to = greatest(coalesce(redo_to, %(t)s), %(t)s) "
        "where %(p)s::uuid = any(inputs) and calculated_through is not null and not restart",
        {"p": point_id, "a": quality._naive(first), "t": quality._naive(last)},
    )


def mark_late(cur: psycopg.Cursor, sent: dict[Any, list[dt.datetime]]) -> list[str]:
    """The stream sent these points' samples (`sent`: point id to the first
    and last time sent). Where a point's first is at or before what a
    virtual point reading it is worked out to, that sample came late: the
    virtual point works out again from there to where it stands, on its
    next run. Returns those virtual points. A sample newer than
    what the virtual point has reached is the ordinary case and marks
    nothing."""
    if not sent:
        return []
    cur.execute(
        """
        update virtual_point v
        set redo_from = least(coalesce(v.redo_from, x.a), x.a),
            redo_to = greatest(coalesce(v.redo_to, x.t), x.t)
        from (
            select w.point_id, min(s.first) as a,
                   max(least(s.last, w.calculated_through)) as t
            from unnest(%s::uuid[], %s::timestamp[], %s::timestamp[]) as s(id, first, last)
            join virtual_point w on s.id = any(w.inputs)
            where w.calculated_through is not null and not w.restart
              and s.first <= w.calculated_through
            group by w.point_id
        ) x
        where v.point_id = x.point_id
        returning v.point_id::text
        """,
        (
            [str(p) for p in sent],
            [quality._naive(v[0]) for v in sent.values()],
            [quality._naive(v[1]) for v in sent.values()],
        ),
    )
    return [r[0] for r in cur.fetchall()]


@dataclass
class Calculated:
    id: str
    name: str
    samples: int = 0  # it has this many in the stretches worked out this run
    through: dt.datetime | None = None
    caught_up: bool = False
    error: str | None = None


@dataclass
class CalcResult(Result):
    action: str = "calculate_virtual_points"
    points: list[Calculated] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _first(store: Store, inputs: list[_In]) -> dt.datetime | None:
    """The first time every input has a sample; None when one has none."""
    ids = ", ".join(_id(p.id) for p in inputs)
    got = store.query(
        "SELECT count(), max(first) FROM (SELECT point_id, min(ts) AS first "  # noqa: S608
        f"FROM {{db}}.point_data WHERE point_id IN ({ids}) GROUP BY point_id)"
    )
    n, first = got[0]
    return quality._naive(first) if int(n) == len({p.id for p in inputs}) else None


def _set(conn: psycopg.Connection, point: str, **cols: Any) -> None:
    with conn.cursor() as cur:
        cur.execute(
            f"update virtual_point set {', '.join(f'{c} = %s' for c in cols)} "  # noqa: S608
            "where point_id = %s",
            (*cols.values(), point),
        )
    conn.commit()


def _advance(conn: psycopg.Connection, store: Store, p: _Point, deadline: float) -> Calculated:
    one = Calculated(p.id, p.name, through=p.through)
    with conn.cursor() as cur:
        inputs, through, why = _input_state(cur, p)
    conn.rollback()
    if why:
        one.error = why
        _set(conn, p.id, error=why)
        return one
    if through is None:
        return one
    f = virtual.parse(p.formula)
    gap = p.missing == "gap"
    top = _floor(through, p.step)
    at = p.through
    if p.restart or at is None:
        first = _first(store, inputs)
        if first is None:
            return one  # an input has no samples yet
        at = _floor(first, p.step) - dt.timedelta(seconds=p.step)
        # what an earlier formula left before its new beginning goes
        store.change(
            f"DELETE FROM {{db}}.point_data WHERE point_id = {_id(p.id)} "  # noqa: S608
            f"AND ts <= {_T % 't'}",
            {"t": _text(at)},
        )
        _set(conn, p.id, restart=False, calculated_through=at, redo_from=None, redo_to=None)
        p.redo_from = None
    if p.redo_from is not None:
        lo = _floor(p.redo_from, p.step) - dt.timedelta(seconds=p.step)
        reach = max(i.limit_s for i in inputs)
        hi = min(_floor(p.redo_to + dt.timedelta(seconds=reach + p.step), p.step), at)
        while lo < hi and time.monotonic() < deadline:
            end = min(hi, lo + dt.timedelta(seconds=MAX_STEPS * p.step))
            one.samples += _piece(store, p.id, f, inputs, p.step, lo, end, gap)
            lo = end
            if lo < hi:
                _set(conn, p.id, redo_from=lo)
        if lo < hi:
            return one  # out of time: the rest on the next run
        with conn.cursor() as cur:
            cur.execute(
                "update virtual_point set redo_from = null, redo_to = null where point_id = %s",
                (p.id,),
            )
            mark(cur, p.id, p.redo_from, hi)  # what reads this one follows
        conn.commit()
    while at < top and time.monotonic() < deadline:
        end = min(top, at + dt.timedelta(seconds=MAX_STEPS * p.step))
        one.samples += _piece(store, p.id, f, inputs, p.step, at, end, gap)
        at = end
        _set(conn, p.id, calculated_through=at, error=None)
    one.through, one.caught_up = at, at >= top
    return one


def _stopped(conn: psycopg.Connection, p: _Point, why: str) -> Calculated:
    """A point that could not be worked out this run: why, kept on it."""
    conn.rollback()
    _set(conn, p.id, error=why)
    return Calculated(p.id, p.name, through=p.through, error=why)


def _run_said(r: CalcResult, _: dict) -> dict | None:
    if not (r.points or r.problems):
        return None  # there are no virtual points
    return {
        "amount": sum(1 for p in r.points if p.samples),
        "unit": "points",
        "error": jobs.first_error(r.problems, r.points),
    }


@jobs.timed("virtual", _run_said)
def run(conn: psycopg.Connection, store: Store | None = None, budget_s: float = 60.0) -> CalcResult:
    """Work every virtual point out up to what the stream has sent. Called
    after each run of the stream; a long history is carried on by the next."""
    result = CalcResult()
    with conn.cursor() as cur:
        points = _ready(cur)
    conn.rollback()
    if not points:
        return result
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "virtual")
        except StoreError as exc:
            result.problems.append(f"no virtual point was worked out: {exc}")
            return result
    deadline = time.monotonic() + budget_s
    try:
        for p in points:
            # one point that cannot be worked out stops that point, not the run (0.45.1)
            try:
                one = _advance(conn, store, p, deadline)
            except StoreError as exc:
                one = _stopped(conn, p, f"the store refused: {exc}")
            except fx.FormulaError as exc:
                one = _stopped(conn, p, f"its formula cannot be read: {exc}")
            except (psycopg.OperationalError, psycopg.InterfaceError):
                raise  # the database itself: nothing more can be done this run
            except Exception as exc:  # said on the point, and by the run
                one = _stopped(conn, p, f"it could not be worked out: {exc}")
            result.points.append(one)
    finally:
        if opened is not None:
            opened.close()
    return result


# --- seeing a formula's result before it is saved -----------------------------------


def _thin(rows: list[tuple]) -> list[list[Any]]:
    every = max(1, -(-len(rows) // _DRAWN))
    return [[quality._naive(r[0]).isoformat(), *r[1:]] for r in rows[::every]]


def preview(
    conn: psycopg.Connection,
    owner: str,
    formula: str,
    step_s: int | None = None,
    point: str | None = None,
    start: dt.datetime | None = None,
    end: dt.datetime | None = None,
    store: Store | None = None,
    missing: str | None = None,
    brick_class: str | None = None,
) -> dict[str, Any]:
    """What a formula gives over a range (UTC; by default the last day the
    store has of its inputs), with its inputs beneath: for the graph, before
    anything is saved. `missing` as `virtual.check_formula` takes it: the
    graph is worked out the way the point would be. Reads the store;
    changes nothing."""
    out = virtual.check_formula(conn, owner, formula, step_s, point, missing, brick_class)
    out.update(values=[], samples=0, estimated=0, start=None, end=None)
    if not out["ok"]:
        return out
    f = virtual.parse(formula)
    step = out["step_s"]
    with conn.cursor() as cur:
        cur.execute(
            "select i.id::text, ps.row, v.step_s, ps.point_id is not null "
            "from unnest(%s::uuid[]) with ordinality as i(id, n) "
            "left join point_stream ps on ps.point_id = i.id "
            "left join virtual_point v on v.point_id = i.id order by i.n",
            ([i["id"] for i in out["inputs"]],),
        )
        rows = cur.fetchall()
    conn.rollback()
    missing = [i["name"] for i, r in zip(out["inputs"], rows, strict=True) if not r[3]]
    if missing:
        out["ok"] = False
        out["problems"].append(
            f"{', '.join(missing)} {'is' if len(missing) == 1 else 'are'} not in the store "
            "yet, so there is nothing to draw. The formula can still be saved"
        )
        return out
    inputs = []
    for pid, row, vstep, _ in rows:
        row = row or {}
        every = vstep or row.get("sample_interval_s")
        inputs.append(_In(pid, limit_s(step, every, row.get("heartbeat_s"))))
    opened = None
    try:
        if store is None:
            store = opened = core.open_store(conn, "virtual")
        ids = ", ".join(_id(p.id) for p in inputs)
        if end is None:
            newest = store.query(
                f"SELECT max(ts) FROM {{db}}.point_data WHERE point_id IN ({ids})"  # noqa: S608
            )[0][0]
            end = quality._naive(newest) if newest else dt.datetime.now(dt.UTC)
        end = _floor(end, step)
        start = _floor(start, step) if start is not None else end - dt.timedelta(days=1)
        steps = int((end - start).total_seconds()) // step
        if steps <= 0:
            out["ok"] = False
            out["problems"].append("the range is empty")
            return out
        if steps > PREVIEW_STEPS:
            start = end - dt.timedelta(seconds=PREVIEW_STEPS * step)
            steps = PREVIEW_STEPS
            out["notes"].append(f"the graph shows the last {PREVIEW_STEPS:,} values of the range")
        got = store.query(
            _select(f, inputs, step, steps, out["missing"] == "gap") + " ORDER BY ts",
            _span(start, end, inputs),
        )
        out["samples"], out["estimated"] = len(got), sum(1 for r in got if r[2])
        out["values"] = _thin([(t, v, bool(e)) for t, v, e in got])
        out["start"], out["end"] = start.isoformat(), end.isoformat()
        for i in out["inputs"]:
            series = store.query(
                f"SELECT ts, {_VALUE} FROM {{db}}.point_data AS d "  # noqa: S608
                f"WHERE d.point_id = {_id(i['id'])} AND d.ts > {_T % 'a'} AND d.ts <= {_T % 't'} "
                "AND ifNull(d.quality, '') != 'excluded' ORDER BY d.ts LIMIT 100000",
                {"a": _text(start), "t": _text(end)},
            )
            i["values"] = _thin(series)
    except StoreError as exc:
        out["ok"] = False
        out["problems"].append(f"the store could not be read: {exc}")
    finally:
        if opened is not None:
            opened.close()
    return out
