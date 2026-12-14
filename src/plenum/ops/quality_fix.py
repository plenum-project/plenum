"""Data quality, fix: fills, exclusions and undo (0.20.5; docs/data-quality.md,
Ways to fill, and What a reader of the store gets).

A person fills a finding's range with values worked out by a method they
chose, or excludes it. Either is a **correction**, and it is the one thing
in Plenum that changes samples in the analytics store:

    fill      the range gets values, marked `estimated`
    exclude   the range's rows lose their value, marked `excluded`

The measured value is never lost. Before a row in `point_data` is changed
it is copied to `point_data_measured`, which is never deleted from, and
every correction can be undone: the measured rows go back and the rows a
fill added are taken out. The record of it (`quality_correction`) stays.

**Ways to fill**, each worked out here so that what is previewed on the
graph is exactly what is written:

    manual   one value the person gives
    hold     the last good value before the range
    line     a straight line between the good samples either side
    spread   a running total: the readings either side are known, so the
             amount is exact and is spread evenly over the range
    typical  what the point usually reads at that time of the week: the
             middle of the last four weeks' values, moved to meet the good
             sample either side (0.35.0)
    similar  worked out from another point that moves with it: a straight
             fit of the two over the week before, then the other point's
             values through the range (0.35.0)
    file     values a person gave, a time and a value a line, read between
             its lines to the range's own times (0.35.0)

Plenum suggests one of the first four by the kind of point and the length
of the range, and only those are used when Plenum cleans without asking.
The person chooses. Number points only.

**What is filled.** A missing finding has no rows: samples are added on
the point's interval between the last sample before the gap and the first
after. Any other finding has rows: each is replaced, at its own time.

**How the store is changed.** `point_data` is read with a plain select,
so a correction must leave exactly one row a sample. Three steps, each
safe to do again: copy the measured rows to `point_data_measured`; delete
them from `point_data`; add the new rows. A correction that was
interrupted is left `writing` or `failed`, and undoing it puts the
measured rows back whichever step it reached.

The checks do not look at an estimated or excluded value (`ops.quality`):
a held value is not a flatline, and a row with no value is not "not a
number".
"""

from __future__ import annotations

import bisect
import datetime as dt
import math
import re
import statistics
import uuid
import zoneinfo
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops import quality
from plenum.ops.results import Result
from plenum.publish import design
from plenum.publish.clickhouse import Store, StoreError

BASIC = ("manual", "hold", "line", "spread")  # what Plenum itself may suggest from
METHODS = (*BASIC, "typical", "similar", "file")
METHOD_WORDS = {
    "manual": "Manual value",
    "hold": "Hold last good value",
    "line": "Straight line",
    "spread": "Counter spread",
    "typical": "Typical day",
    "similar": "From a similar point",
    "file": "From a file",
}
_WEEK = dt.timedelta(days=7)
_WEEKS = 4  # a typical day is the middle of this many weeks back
_ENOUGH = 2  # of them, how many must have a value at a time
_LEARN = dt.timedelta(days=7)  # two points are compared over this long before the range
_PAIRS = 20  # at least this many samples of both, to compare them
MATCH = 0.7  # how closely two points must move together (correlation) for one to fill the other
_OTHERS = 12  # points of the same equipment looked at for the best match
_HISTORY = 200_000  # samples read to work a fill out, at most
MAX_SAMPLES = 100_000  # one correction covers at most this many samples
_PREVIEW = 400  # a preview draws at most about this many values a method
_SHORT = dt.timedelta(hours=2)  # a straight line is suggested for a range up to this long
_LOOK = dt.timedelta(days=30)  # how far either side a good sample is looked for
_COLS = design.POINT_DATA.column_names
_T6 = "toDateTime64({%s:String}, 6, 'UTC')"
_POINT_RANGE = f"point_id = {{p:UUID}} AND ts >= {_T6 % 'a'} AND ts <= {_T6 % 't'}"
_NUM = f"if(abs(val_num) < {quality._TINY}, 0, val_num)"


def _t6(t: dt.datetime) -> str:
    return quality._naive(t).strftime("%Y-%m-%d %H:%M:%S.%f")


def _utc(t: dt.datetime) -> dt.datetime:
    return quality._naive(t).replace(tzinfo=dt.UTC)


# --- the finding, and what a correction of it would cover -------------------------


@dataclass
class _Finding:
    id: str
    building: str
    point: str
    kind: str
    start: dt.datetime
    end: dt.datetime | None
    outcome: str | None
    name: str = ""
    owner: str = ""
    value_kind: str = "number"
    unit: str | None = None
    expect_s: int = 0
    there: bool = False  # the point's samples are in the store
    counter: bool = False
    sensor: bool = False  # a class the flatline check knows: its value moves
    rolls: float | None = None


_FINDING = (
    "select f.id::text, f.building_id::text, f.point_id::text, f.kind, f.started_at, "
    "f.ended_at, f.outcome, ps.row, q.rolls_over_at "
    "from quality_finding f left join point_stream ps on ps.point_id = f.point_id "
    "left join quality_point q on q.point_id = f.point_id "
)


def _made(row: tuple) -> _Finding:
    f = _Finding(*row[:7], rolls=row[8])
    pub = row[7]
    if pub:
        f.there = True
        f.name, f.owner = pub.get("point_name") or "", pub.get("owner_name") or ""
        f.value_kind, f.unit = pub.get("kind") or "number", pub.get("unit")
        f.expect_s = int(pub.get("sample_interval_s") or pub.get("heartbeat_s") or 0)
    return f


def _finding(cur: psycopg.Cursor, finding_id: str) -> _Finding | None:
    try:
        fid = str(uuid.UUID(str(finding_id)))
    except ValueError:
        return None
    cur.execute(_FINDING + "where f.id = %s", (fid,))
    row = cur.fetchone()
    if row is None:
        return None
    f = _made(row)
    if f.there:
        for p in quality._points(cur, f.building, only=f.point):
            f.counter, f.sensor = p.counter, p.flat_s > 0
    return f


def _findings(cur: psycopg.Cursor, ids: list[str]) -> list[_Finding]:
    """Many findings at once, the oldest first: what `_finding` gives for
    each, with a building's points read once and not once a finding."""
    cur.execute(_FINDING + "where f.id = any(%s::uuid[]) order by f.started_at, f.id", (ids,))
    out = [_made(r) for r in cur.fetchall()]
    known: dict[str, dict[str, Any]] = {}
    for f in out:
        if not f.there:
            continue
        if f.building not in known:
            known[f.building] = {p.id: p for p in quality._points(cur, f.building)}
        p = known[f.building].get(f.point)
        if p is not None:
            f.counter, f.sensor = p.counter, p.flat_s > 0
    return out


def _refusal(f: _Finding | None, filling: bool) -> str | None:
    """Why this finding cannot be corrected, or None."""
    if f is None:
        return "that finding is not there (a missing finding goes when its samples arrive late)"
    if not f.there:
        return "that point's samples are no longer in the store"
    if f.end is None:
        return (
            "the finding is still going on, so it has no end yet: fix it at the source, and "
            "correct it when the data comes back good"
        )
    if filling and f.value_kind != "number":
        return "fills are for number points in this release"
    if not filling and f.kind == "missing":
        return "a missing finding has no samples to exclude: fix it at the source, or fill it"
    if filling and f.kind == "missing" and not f.expect_s:
        return "nothing says how often this point's samples are due, so a gap cannot be filled"
    return None


def _active(cur: psycopg.Cursor, f: _Finding, first: dt.datetime, last: dt.datetime) -> str | None:
    """A correction that already holds part of this range, in words."""
    cur.execute(
        "select outcome, method, state, finding_id::text from quality_correction "
        "where point_id = %s and state <> 'undone' and first_ts <= %s and last_ts >= %s "
        "order by made_at desc limit 1",
        (f.point, last, first),
    )
    row = cur.fetchone()
    if row is None:
        return None
    outcome, method, state, fid = row
    what = METHOD_WORDS[method].lower() if outcome == "fill" else "an exclusion"
    if state != "done":
        return f"a correction of this range ({what}) did not finish: undo it first"
    mine = "this finding" if fid == f.id else "another finding on this point"
    return f"{mine} already has a correction here ({what}): undo it first"


@dataclass
class _Target:
    times: list[dt.datetime] = field(default_factory=list)  # UTC, no zone
    rows: list[tuple] = field(default_factory=list)  # the measured rows, when it has rows
    added: bool = False  # samples are added to a gap, not put over rows
    before: tuple[dt.datetime, float] | None = None  # the last good sample before
    after: tuple[dt.datetime, float] | None = None  # the first good one after


def _anchor(store: Store, f: _Finding, at: dt.datetime, before: bool, with_at: bool):
    lo, hi = (at - _LOOK, at) if before else (at, at + _LOOK)
    cmp_lo = ">=" if (not before and with_at) else ">"
    cmp_hi = "<=" if (before and with_at) else "<"
    got = store.query(
        f"SELECT ts, {_NUM} FROM {{db}}.point_data WHERE point_id = {{p:UUID}} "  # noqa: S608
        f"AND ts {cmp_lo} {_T6 % 'a'} AND ts {cmp_hi} {_T6 % 't'} "
        "AND quality IS NULL AND val_num IS NOT NULL AND isFinite(val_num) "
        f"ORDER BY ts {'DESC' if before else 'ASC'} LIMIT 1",
        {"p": f.point, "a": _t6(lo), "t": _t6(hi)},
    )
    return (quality._naive(got[0][0]), float(got[0][1])) if got else None


def _target(
    store: Store, f: _Finding, near: list[tuple[dt.datetime, float]] | None = None
) -> _Target:
    """The samples a correction of this finding covers, and the good sample
    either side of them. `near` is the point's good samples around a gap,
    in order, when they were read ahead for many findings at once (`_near`):
    the sample either side is taken from them when it is there."""
    t = _Target()
    if f.kind == "missing":
        # the gap is between two samples that arrived: neither is touched
        t.added = True
        step = dt.timedelta(seconds=f.expect_s)
        at = f.start + step
        while at < f.end - step / 2 and len(t.times) <= MAX_SAMPLES:
            t.times.append(at)
            at += step
        for at, v in near or ():
            if at <= f.start:
                t.before = (at, v)
            elif at >= f.end and t.after is None:
                t.after = (at, v)
        if t.before is None:
            t.before = _anchor(store, f, f.start, before=True, with_at=True)
        if t.after is None:
            t.after = _anchor(store, f, f.end, before=False, with_at=True)
        return t
    # a counter fault is the step to its last sample; the sample before is good
    first = ">" if f.kind == "counter" else ">="
    cols = ", ".join(f"`{c}`" for c in _COLS)
    t.rows = store.query(
        f"SELECT {cols} FROM {{db}}.point_data WHERE point_id = {{p:UUID}} "  # noqa: S608
        f"AND ts {first} {_T6 % 'a'} AND ts <= {_T6 % 't'} AND quality IS NULL "
        f"ORDER BY ts LIMIT {MAX_SAMPLES + 1}",
        {"p": f.point, "a": _t6(f.start), "t": _t6(f.end)},
    )
    i = _COLS.index("ts")
    t.times = [quality._naive(r[i]) for r in t.rows]
    if t.times:
        t.before = _anchor(store, f, t.times[0], before=True, with_at=False)
        t.after = _anchor(store, f, t.times[-1], before=False, with_at=False)
    return t


# --- the ways to fill ------------------------------------------------------------


@dataclass
class More:
    """What the newer ways need besides the finding."""

    other: str | None = None  # similar: the other point's id
    series: list[tuple[dt.datetime, float]] | None = None  # file: (time, UTC; value), in order
    source: str | None = None  # file: its name
    match: float | None = None  # similar: how closely the two moved together, once worked out


def _step(f: _Finding, t: _Target) -> float:
    """Seconds between the range's samples."""
    if f.expect_s:
        return float(f.expect_s)
    gaps = sorted((b - a).total_seconds() for a, b in zip(t.times, t.times[1:], strict=False))
    mid = gaps[len(gaps) // 2] if gaps else 0
    return mid if mid > 0 else 900.0


def _read(
    store: Store, point: str, spans: list[tuple[dt.datetime, dt.datetime]]
) -> tuple[list[dt.datetime], list[float]]:
    """A point's good samples in some ranges, in order: times and values."""
    where = " OR ".join(
        f"(ts >= {_T6 % f'a{i}'} AND ts <= {_T6 % f't{i}'})" for i in range(len(spans))
    )
    args = {"p": point}
    for i, (a, b) in enumerate(spans):
        args[f"a{i}"], args[f"t{i}"] = _t6(a), _t6(b)
    got = store.query(
        f"SELECT ts, {_NUM} FROM {{db}}.point_data WHERE point_id = {{p:UUID}} "  # noqa: S608
        f"AND ({where}) AND quality IS NULL AND val_num IS NOT NULL AND isFinite(val_num) "
        f"ORDER BY ts LIMIT {_HISTORY}",
        args,
    )
    return [quality._naive(r[0]) for r in got], [float(r[1]) for r in got]


def _at(
    ts: list[dt.datetime], vs: list[float], when: dt.datetime, reach: float, edge: float
) -> float | None:
    """A series' value at a time: read between the sample either side when
    both are within `reach` seconds, the nearer one alone when it is within
    `edge`, and nothing otherwise."""
    i = bisect.bisect_left(ts, when)
    if i < len(ts) and ts[i] == when:
        return vs[i]
    lo = (when - ts[i - 1]).total_seconds() if i > 0 else None
    hi = (ts[i] - when).total_seconds() if i < len(ts) else None
    if lo is not None and hi is not None and lo <= reach and hi <= reach:
        return vs[i - 1] + (vs[i] - vs[i - 1]) * lo / (lo + hi)
    if lo is not None and lo <= edge and (hi is None or lo <= hi):
        return vs[i - 1]
    if hi is not None and hi <= edge:
        return vs[i]
    return None


def _meet(t: _Target, values: list[float], est: Any, near: float) -> list[float]:
    """An estimate moved so that it meets the good sample either side of the
    range, when that sample is within `near` seconds of it: the difference
    there is taken off, sliding from one end's to the other's. `est` gives
    the estimate at a time, or None."""
    ends: list[float | None] = []
    for side, edge in ((t.before, t.times[0]), (t.after, t.times[-1])):
        d = None
        if side is not None and abs((edge - side[0]).total_seconds()) <= near:
            e = est(side[0])
            d = None if e is None else side[1] - e
        ends.append(d)
    d0, d1 = ends
    if d0 is None and d1 is None:
        return values
    d0 = d1 if d0 is None else d0
    d1 = d0 if d1 is None else d1
    span = (t.times[-1] - t.times[0]).total_seconds() or 1.0
    return [
        v + d0 + (d1 - d0) * ((at - t.times[0]).total_seconds() / span)
        for at, v in zip(t.times, values, strict=True)
    ]


def _typical(store: Store, f: _Finding, t: _Target) -> tuple[list[float] | None, str | None]:
    """What the point usually reads at each of the range's times: the same
    time of the week in each of the last four weeks, and the middle of them."""
    if f.counter:
        return None, "this point is a running total: use counter spread"
    step = _step(f, t)
    near = max(4 * step, 3600.0)
    first, last = t.times[0], t.times[-1]
    pad = dt.timedelta(seconds=near + 2 * step)
    weeks = []
    for k in range(1, _WEEKS + 1):
        ts, vs = _read(store, f.point, [(first - k * _WEEK - pad, last - k * _WEEK + pad)])
        weeks.append(([at + k * _WEEK for at in ts], vs))

    def est(when: dt.datetime, enough: int = _ENOUGH) -> float | None:
        got = [v for ts, vs in weeks if (v := _at(ts, vs, when, 1.5 * step, step)) is not None]
        return statistics.median(got) if len(got) >= enough else None

    values = [est(at) for at in t.times]
    short = sum(v is None for v in values)
    if short:
        return None, (
            "this point has less than two weeks of good samples at "
            + ("these" if short == len(values) else f"{short:,} of these {len(values):,}")
            + " times"
            + " of the week"
        )
    return _meet(t, values, lambda when: est(when, 1), near), None


def _fit(
    own: tuple[list[dt.datetime], list[float]],
    other: tuple[list[dt.datetime], list[float]],
    reach: float,
) -> tuple[float, float, float, int]:
    """How one point follows another: own = a + b * other, how closely they
    moved together (-1 to 1) and over how many samples of both."""
    xs, ys = [], []
    for at, y in zip(*own, strict=True):
        x = _at(other[0], other[1], at, reach, reach / 2)
        if x is not None:
            xs.append(x)
            ys.append(y)
    n = len(xs)
    if n < 2:
        return 0.0, 0.0, 0.0, n
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    syy = sum((y - my) ** 2 for y in ys)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True))
    if sxx <= 0 or syy <= 0:
        return my, 0.0, 0.0, n  # one of them did not move: nothing to learn from
    b = sxy / sxx
    return my - b * mx, b, sxy / math.sqrt(sxx * syy), n


def _similar(
    store: Store, f: _Finding, t: _Target, more: More
) -> tuple[list[float] | None, str | None]:
    """The range worked out from another point that moves with this one."""
    if not more.other:
        return None, "choose the other point"
    if more.other == f.point:
        return None, "another point is needed, not this one"
    if f.counter:
        return None, "this point is a running total: use counter spread"
    step = _step(f, t)
    reach = max(4 * step, 900.0)
    near = max(4 * step, 3600.0)
    first, last = t.times[0], t.times[-1]
    tick = dt.timedelta(microseconds=1)
    own = _read(store, f.point, [(first - _LEARN, first - tick)])
    other = _read(store, more.other, [(first - _LEARN, last + dt.timedelta(seconds=near))])
    a, b, r, n = _fit(own, other, reach)
    more.match = round(r, 3)
    if n < _PAIRS:
        return None, (
            f"the two points have fewer than {_PAIRS} good samples at the same times in the "
            "week before the range"
        )
    if abs(r) < MATCH:
        return None, (
            f"the two points do not move together closely enough (match {abs(r):.2f}; "
            f"{MATCH} or more is needed)"
        )

    def est(when: dt.datetime) -> float | None:
        x = _at(other[0], other[1], when, reach, reach / 2)
        return None if x is None else a + b * x

    values = [est(at) for at in t.times]
    if any(v is None for v in values):
        return None, "the other point has no good samples through the whole range"
    return _meet(t, values, est, near), None


def _from_file(f: _Finding, t: _Target, more: More) -> tuple[list[float] | None, str | None]:
    """The range from values a person gave, read between them at its times."""
    if not more.series:
        return None, "give the file's values: a time and a value on each line"
    ts = [at for at, _ in more.series]
    vs = [v for _, v in more.series]
    step = _step(f, t)
    values = [_at(ts, vs, at, max(2 * step, 3600.0), step) for at in t.times]
    short = [at for at, v in zip(t.times, values, strict=True) if v is None]
    if short:
        return None, (
            f"the file has no value near {len(short):,} of the range's {len(values):,} times "
            f"(the first is {short[0].isoformat()}Z): it has to cover "
            f"{t.times[0].isoformat()}Z to {t.times[-1].isoformat()}Z"
        )
    return values, None


def as_series(pairs: list[Any], time_zone: str | None = None) -> list[tuple[dt.datetime, float]]:
    """A file's values as given, [time, value] each, checked and put in
    order: what `fill` and `preview` take as `series`. A time is ISO 8601;
    one with no zone is read in `time_zone` (an IANA name), and refused
    when none is given. Raises ValueError in words."""
    zone = None
    if time_zone:
        try:
            zone = zoneinfo.ZoneInfo(time_zone)
        except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"{time_zone!r} is not a time zone Plenum knows") from exc
    if len(pairs) > MAX_SAMPLES:
        raise ValueError(f"a file is at most {MAX_SAMPLES:,} values")
    out: dict[dt.datetime, float] = {}
    for n, pair in enumerate(pairs, 1):
        try:
            when, v = pair[0], float(pair[1])
            at = (
                when
                if isinstance(when, dt.datetime)
                else dt.datetime.fromisoformat(str(when).strip().replace("Z", "+00:00"))
            )
        except (ValueError, TypeError, IndexError) as exc:
            raise ValueError(f"value {n} is not a time and a number: {str(pair)[:60]}") from exc
        if not math.isfinite(v):
            raise ValueError(f"value {n} is not a number")
        if at.tzinfo is None and isinstance(when, dt.datetime):
            at = at.replace(tzinfo=dt.UTC)  # read before (`read_series`): it is UTC
        if at.tzinfo is None:
            if zone is None:
                raise ValueError(
                    f"the time of value {n} has no zone: give the time zone, or write times "
                    "like 2026-03-01T14:00:00-08:00"
                )
            at = at.replace(tzinfo=zone)
        out[at.astimezone(dt.UTC).replace(tzinfo=None)] = v
    return sorted(out.items())


def read_series(text: str, time_zone: str | None = None) -> list[tuple[dt.datetime, float]]:
    """A file's text as `as_series` gives it: a time and a value on each
    line, with a comma, a semicolon or a tab between; a first line that is
    a heading is passed over."""
    pairs = []
    for n, line in enumerate((text or "").splitlines(), 1):
        if not line.strip():
            continue
        parts = [x.strip().strip('"') for x in re.split(r"[,;\t]", line)]
        if len(parts) < 2:
            raise ValueError(f"line {n}: a time and a value are needed, with a comma between")
        try:
            float(parts[1])
        except ValueError:
            if not pairs:
                continue  # a heading
            raise ValueError(f"line {n}: {parts[1][:30]!r} is not a number") from None
        pairs.append((parts[0], parts[1]))
    if not pairs:
        raise ValueError("the file has no values: a time and a value on each line")
    return as_series(pairs, time_zone)


def _values(
    method: str,
    f: _Finding,
    t: _Target,
    value: float | None,
    store: Store | None = None,
    more: More | None = None,
) -> tuple[list[float] | None, str | None]:
    """A method's value for each sample, or why it cannot be used here.
    `store` and `more` are for the ways that read more than the range's two
    ends (typical, similar, file)."""
    n = len(t.times)
    if method not in BASIC:
        try:
            if method == "file":
                return _from_file(f, t, more or More())
            if store is None:
                return None, "the store is needed for this way"
            if method == "typical":
                return _typical(store, f, t)
            return _similar(store, f, t, more or More())
        except StoreError as exc:
            return None, str(exc)
    if method == "manual":
        if value is None:
            return None, "give the value"
        if not math.isfinite(value):
            return None, "the value is a number"
        return [float(value)] * n, None
    if t.before is None:
        return None, "there is no good sample in the 30 days before the range"
    if method == "hold":
        return [t.before[1]] * n, None
    if method == "spread" and not f.counter:
        return None, "this point is not a running total"
    if method == "line" and f.counter:
        return None, "this point is a running total: use counter spread"
    if t.after is None:
        return None, "there is no good sample after the range yet"
    (t0, v0), (t1, v1) = t.before, t.after
    span = (t1 - t0).total_seconds() or 1.0
    total, wrap = v1 - v0, None
    if method == "spread" and v1 < v0:
        # the counter is lower after than before: it rolled over inside the range
        if not f.rolls or v0 > f.rolls:
            return None, (
                "the total is lower after the range than before it, and Plenum has not "
                "seen where this counter rolls over"
            )
        total, wrap = (f.rolls - v0) + v1, f.rolls
    out = []
    for at in t.times:
        v = v0 + total * ((at - t0).total_seconds() / span)
        out.append(v - wrap if wrap and v >= wrap else v)
    return out, None


def _suggest(f: _Finding, t: _Target, usable: set[str]) -> str | None:
    """Which method Plenum would start with; the person chooses."""
    if f.counter:
        return "spread" if "spread" in usable else None
    if not t.times:
        return None
    if "hold" in usable and not f.sensor:
        return "hold"  # a setpoint, a command: it changes rarely
    if "line" in usable and t.times[-1] - t.times[0] <= _SHORT:
        return "line"
    return None  # a long gap in a sensor: an honest gap is often better


@dataclass
class Method:
    method: str
    words: str
    usable: bool = False
    why_not: str | None = None
    suggested: bool = False
    hint: bool = False  # not Plenum's suggestion, but the way to start with here
    first: float | None = None
    last: float | None = None
    # [time (UTC, ISO), value], thinned for a graph; the first and last are always there
    values: list[list[Any]] = field(default_factory=list)


@dataclass
class Other:
    """A point that could fill this one (`similar`)."""

    point_id: str
    point: str
    unit: str | None = None
    match: float = 0.0  # 0 to 1: how closely the two moved together the week before
    samples: int = 0  # of both, at the same times
    usable: bool = False


@dataclass
class PreviewResult(Result):
    finding: str | None = None
    point: str = ""
    unit: str | None = None
    kind: str = ""
    samples: int = 0
    added: bool = False  # the samples would be added to a gap, not put over rows
    first_ts: dt.datetime | None = None
    last_ts: dt.datetime | None = None
    before: list[Any] | None = None  # [time, value] of the last good sample before
    after: list[Any] | None = None
    methods: list[Method] = field(default_factory=list)
    suggested: str | None = None
    # no suggestion, and a newer way can be used: the one to look at first.
    # Plenum never uses it on its own.
    hint: str | None = None
    other: str | None = None  # similar: the point it was worked out from
    others: list[Other] = field(default_factory=list)  # similar: the points looked at
    note: str = ""
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _others(cur: psycopg.Cursor, store: Store, f: _Finding, t: _Target) -> list[Other]:
    """The other number points of the same equipment, meter or room, each
    with how closely it moved with this one over the week before the range:
    the closest first."""
    points = quality._points(cur, f.building, only=None)
    me = next((p for p in points if p.id == f.point), None)
    if me is None or not me.owner_id:
        return []
    near = [
        p
        for p in points
        if p.owner_id == me.owner_id and p.id != me.id and p.kind == "number" and not p.counter
    ]
    near.sort(key=lambda p: p.name.lower())
    step = _step(f, t)
    reach = max(4 * step, 900.0)
    first = t.times[0]
    span = [(first - _LEARN, first - dt.timedelta(microseconds=1))]
    own = _read(store, f.point, span)
    out = []
    for p in near[:_OTHERS]:
        _, _, r, n = _fit(own, _read(store, p.id, span), reach)
        ok = n >= _PAIRS and abs(r) >= MATCH
        out.append(Other(p.id, p.name, p.unit, round(abs(r), 3), n, ok))
    return sorted(out, key=lambda o: (-o.usable, -o.match, o.point.lower()))


def _thin(times: list[dt.datetime], values: list[float]) -> list[list[Any]]:
    n = len(times)
    keep: Any = range(n)
    if n > _PREVIEW:
        keep = sorted({round(i * (n - 1) / (_PREVIEW - 1)) for i in range(_PREVIEW)})
    return [[times[i].isoformat(), values[i]] for i in keep]


def _open(conn: psycopg.Connection, store: Store | None) -> tuple[Store, Store | None]:
    if store is not None:
        return store, None
    opened = core.open_store(conn, "quality")
    return opened, opened


def preview(
    conn: psycopg.Connection,
    finding_id: str,
    value: float | None = None,
    store: Store | None = None,
    other: str | None = None,
    similar: bool = False,
    series: list[Any] | None = None,
    basic: bool = False,
    time_zone: str | None = None,
) -> PreviewResult:
    """What each way to fill would put in a finding's range, to draw over
    the graph before one is chosen. `value` is the manual method's, `other`
    the point a `similar` fill is worked out from, `series` a file's values
    ([time, value] each; a time with no zone is read in `time_zone`).
    `similar=True` looks at the other points of the same
    equipment and, when `other` is not given, takes the closest. `basic`
    works out the four first ways only (what Plenum cleans with by itself).
    Nothing is changed."""
    result = PreviewResult()
    try:
        other = str(uuid.UUID(str(other))) if other else None
        series = as_series(series, time_zone) if series else None
    except ValueError as exc:
        said = str(exc)
        result.problems.append("the other point is given by its id" if "UUID" in said else said)
        return result
    with conn.cursor() as cur:
        f = _finding(cur, finding_id)
        why = _refusal(f, filling=True)
    conn.rollback()
    if why:
        result.problems.append(why)
        return result
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        _preview(conn, store, f, value, More(other, series), similar, basic, result)
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if opened is not None:
            opened.close()
    return result


def _preview(
    conn: psycopg.Connection,
    store: Store,
    f: _Finding,
    value: float | None,
    more: More,
    similar: bool,
    basic: bool,
    result: PreviewResult,
) -> None:
    t = _target(store, f)
    result.finding, result.kind, result.unit = f.id, f.kind, f.unit
    result.point = f"{f.owner} {f.name}".strip()
    result.samples, result.added = len(t.times), t.added
    if not t.times:
        result.problems.append("there are no measured samples in this range to fill")
        return
    if len(t.times) > MAX_SAMPLES:
        result.problems.append(
            f"the range has more than {MAX_SAMPLES:,} samples: too long for one correction"
        )
        return
    with conn.cursor() as cur:
        held = _active(cur, f, t.times[0], t.times[-1])
    conn.rollback()
    if held:
        result.problems.append(held)
        return
    result.first_ts, result.last_ts = t.times[0], t.times[-1]
    result.before = [t.before[0].isoformat(), t.before[1]] if t.before else None
    result.after = [t.after[0].isoformat(), t.after[1]] if t.after else None
    if similar and not basic:
        with conn.cursor() as cur:
            result.others = _others(cur, store, f, t)
        conn.rollback()
        if not more.other and result.others and result.others[0].usable:
            more.other = result.others[0].point_id
    result.other = more.other
    for m in BASIC if basic else METHODS:
        got, why = _values(m, f, t, value, store, more)
        if m == "similar" and not more.other and similar:
            why = (
                "no other point of the same equipment moved closely enough with this one"
                if result.others
                else "this point's equipment has no other number point to work it out from"
            )
        one = Method(m, METHOD_WORDS[m], usable=got is not None, why_not=why)
        if got:
            one.first, one.last, one.values = got[0], got[-1], _thin(t.times, got)
        result.methods.append(one)
    usable = {m.method for m in result.methods if m.usable}
    # manual is always possible once a value is given: it is never the suggestion
    result.suggested = _suggest(f, t, usable)
    if result.suggested is None and "typical" in usable:
        result.hint = "typical"  # a long gap in a sensor: its usual day is the place to start
    for m in result.methods:
        m.suggested = m.method == result.suggested
        m.hint = m.method == result.hint
    result.note = (
        f"{len(t.times):,} sample{'' if len(t.times) == 1 else 's'} would be added to the gap"
        if t.added
        else f"{len(t.times):,} measured sample{'' if len(t.times) == 1 else 's'} would be "
        "replaced; what was measured is kept in point_data_measured"
    ) + ", marked estimated. It can be undone."


# --- writing a correction, and taking it back ------------------------------------


def _bounds(cid_row: tuple) -> dict[str, str]:
    point, first, last = cid_row
    return {"p": point, "a": _t6(first), "t": _t6(last)}


def _count(store: Store, table: str, args: dict[str, str], where: str = "") -> int:
    final = " FINAL" if table == "point_data_measured" else ""
    got = store.query(
        f"SELECT count() FROM {{db}}.{table}{final} WHERE {_POINT_RANGE} {where}",  # noqa: S608
        args,
    )
    return int(got[0][0])


def _write(store: Store, f: _Finding, t: _Target, rows: list[tuple]) -> None:
    """Put a correction's rows in the store. Each step can be done again."""
    args = _bounds((f.point, t.times[0], t.times[-1]))
    if not t.added:
        store.append_rows(design.POINT_DATA_MEASURED, [])  # the table is there
        store.change(
            "INSERT INTO {db}.point_data_measured SELECT * FROM {db}.point_data "  # noqa: S608
            f"WHERE {_POINT_RANGE} AND quality IS NULL",
            args,
        )
        kept = _count(store, "point_data_measured", args)
        if kept < len(t.times):
            raise StoreError(
                f"only {kept} of {len(t.times)} measured samples were kept: nothing was changed"
            )
        store.change(
            f"DELETE FROM {{db}}.point_data WHERE {_POINT_RANGE} AND quality IS NULL",  # noqa: S608
            args,
        )
    store.append_rows(design.POINT_DATA, rows, dedupe=False)
    marked = _count(store, "point_data", args, "AND quality IS NOT NULL")
    if marked < len(rows):
        raise StoreError(f"the store holds {marked} of the {len(rows)} corrected samples")


def _unwrite(store: Store, point: str, first: dt.datetime, last: dt.datetime, added: bool) -> None:
    """Take a correction's rows out and put the measured ones back, whichever
    step the correction reached."""
    args = _bounds((point, first, last))
    marked = "AND quality IS NOT NULL"
    if added:
        store.change(f"DELETE FROM {{db}}.point_data WHERE {_POINT_RANGE} {marked}", args)  # noqa: S608
        return
    store.append_rows(design.POINT_DATA_MEASURED, [])
    live = _count(store, "point_data", args, "AND quality IS NULL")
    store.change(f"DELETE FROM {{db}}.point_data WHERE {_POINT_RANGE} {marked}", args)  # noqa: S608
    if live:
        return  # the measured rows never left: the correction stopped before its delete
    store.change(
        "INSERT INTO {db}.point_data SELECT * FROM {db}.point_data_measured FINAL "  # noqa: S608
        f"WHERE {_POINT_RANGE}",
        args,
    )


def _new_rows(f: _Finding, t: _Target, values: list[float] | None) -> list[tuple]:
    """The rows a correction writes. `values` None: an exclusion, which keeps
    each row and takes its value away."""
    now = dt.datetime.now(dt.UTC)
    if values is None:
        blank = {"val_num", "val_bool", "val_str"}
        out = []
        for r in t.rows:
            row = {c: (None if c in blank else v) for c, v in zip(_COLS, r, strict=True)}
            row.update(point_id=f.point, ts=_utc(row["ts"]), quality="excluded", sent_at=now)
            out.append(tuple(row[c] for c in _COLS))
        return out
    return [
        tuple(
            {
                "point_id": f.point,
                "ts": _utc(at),
                "val_num": v,
                "quality": "estimated",
                "source": "generated",
                "sent_at": now,
            }.get(c)
            for c in _COLS
        )
        for at, v in zip(t.times, values, strict=True)
    ]


@dataclass
class FixResult(Result):
    action: str = "fill_data_quality"
    finding: str | None = None
    correction: str | None = None
    point: str = ""
    outcome: str = "fill"
    method: str | None = None
    words: str = ""
    samples: int = 0
    added: bool = False
    first_ts: dt.datetime | None = None
    last_ts: dt.datetime | None = None
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _correct(
    conn: psycopg.Connection,
    store: Store,
    f: _Finding,
    method: str | None,
    value: float | None,
    by: str | None,
    note: str | None,
    commit: bool,
    result: FixResult,
    batch: str | None = None,
    more: More | None = None,
) -> None:
    """Fill (`method`) or exclude (None) one finding. Problems go on `result`.
    `batch` marks it as one of several made together; `more` is what the
    newer ways need."""
    try:
        t = _target(store, f)
    except StoreError as exc:
        result.problems.append(str(exc))
        return
    result.samples, result.added = len(t.times), t.added
    if not t.times:
        result.problems.append("there are no measured samples in this range to correct")
        return
    if len(t.times) > MAX_SAMPLES:
        result.problems.append(
            f"the range has more than {MAX_SAMPLES:,} samples: too long for one correction"
        )
        return
    result.first_ts, result.last_ts = t.times[0], t.times[-1]
    values = None
    if method:
        values, why = _values(method, f, t, value, store, more)
        if values is None:
            result.problems.append(f"{METHOD_WORDS[method]}: {why}")
            return
    more = more or More()
    with conn.cursor() as cur:
        held = _active(cur, f, t.times[0], t.times[-1])
        if held or not commit:
            conn.rollback()
            if held:
                result.problems.append(held)
            return
        cid = str(uuid.uuid4())
        cur.execute(
            "insert into quality_correction (id, finding_id, building_id, point_id, outcome, "
            "method, value, first_ts, last_ts, samples, added, made_by, batch, other_point, "
            "source) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (
                cid,
                f.id,
                f.building,
                f.point,
                "fill" if method else "exclude",
                method,
                value if method == "manual" else None,
                t.times[0],
                t.times[-1],
                len(t.times),
                t.added,
                by,
                batch,
                more.other if method == "similar" else None,
                ((more.source or "").strip()[:200] or None) if method == "file" else None,
            ),
        )
    conn.commit()  # the record is there before the store is touched
    result.correction = cid
    try:
        _write(store, f, t, _new_rows(f, t, values))
    except StoreError as exc:
        error, state = str(exc), "failed"
        try:
            _unwrite(store, f.point, t.times[0], t.times[-1], t.added)
            state = "undone"
        except StoreError:
            error += "; the measured rows could not be put back: undo this correction"
        with conn.cursor() as cur:
            cur.execute(
                "update quality_correction set state = %s, error = %s where id = %s",
                (state, error, cid),
            )
        conn.commit()
        result.problems.append(
            f"the store refused the correction: {error}"
            + (" (nothing was changed)" if state == "undone" else "")
        )
        return
    with conn.cursor() as cur:
        cur.execute("update quality_correction set state = 'done' where id = %s", (cid,))
        cur.execute(
            "update quality_finding set outcome = %s, decided_by = %s, decided_at = now(), "
            "note = %s where id = %s",
            ("fill" if method else "exclude", by, (note or "").strip() or None, f.id),
        )
        # a virtual point that reads this one works the range out again
        from plenum.ops import virtual_calc

        virtual_calc.mark(cur, f.point, t.times[0], t.times[-1])
    conn.commit()
    result.committed = True


def fill(
    conn: psycopg.Connection,
    finding_id: str,
    method: str,
    value: float | None = None,
    note: str | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    other: str | None = None,
    series: list[Any] | None = None,
    source: str | None = None,
    time_zone: str | None = None,
) -> FixResult:
    """Fill a finding's range by `method`: manual (`value`), hold, line,
    spread, typical (what the point usually reads at that time of the
    week), similar (worked out from `other`, another point's id) or file
    (`series`: [time, value] each, a time with no zone read in `time_zone`;
    `source` is the file's name, for the record). The samples are written to `point_data` marked
    `estimated`, the measured rows they replace are kept in
    `point_data_measured`, and it can be undone. The dry run says how many
    samples and reads the store; it changes nothing. Dry run unless
    `commit`."""
    result = FixResult(method=method, words=METHOD_WORDS.get(method, ""))
    if method not in METHODS:
        result.problems.append(f"no way to fill named {method!r}: there is {', '.join(METHODS)}")
        return result
    with conn.cursor() as cur:
        f = _finding(cur, finding_id)
        why = _refusal(f, filling=True)
    conn.rollback()
    if why:
        result.problems.append(why)
        return result
    result.finding, result.point = f.id, f"{f.owner} {f.name}".strip()
    try:
        other = str(uuid.UUID(str(other))) if other else None
        series = as_series(series, time_zone) if series else None
    except ValueError as exc:
        said = str(exc)
        result.problems.append("the other point is given by its id" if "UUID" in said else said)
        return result
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        more = More(other, series, source)
        _correct(conn, store, f, method, value, by, note, commit, result, more=more)
    finally:
        if opened is not None:
            opened.close()
    if result.ok:
        what = "added to the gap" if result.added else "put over the measured ones"
        result.note = (
            f"{result.samples:,} estimated sample{'' if result.samples == 1 else 's'} "
            f"{'' if result.committed else 'would be '}{what}. It can be undone."
        )
    return result


def exclude(
    conn: psycopg.Connection,
    finding_id: str,
    note: str | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> FixResult:
    """Exclude a finding's range: its rows in `point_data` lose their value
    and are marked `excluded`, the measured rows are kept in
    `point_data_measured`, and it can be undone. Dry run unless `commit`."""
    result = FixResult(action="exclude_data_quality", outcome="exclude", words="Excluded")
    with conn.cursor() as cur:
        f = _finding(cur, finding_id)
        why = _refusal(f, filling=False)
    conn.rollback()
    if why:
        result.problems.append(why)
        return result
    result.finding, result.point = f.id, f"{f.owner} {f.name}".strip()
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        _correct(conn, store, f, None, None, by, note, commit, result)
    finally:
        if opened is not None:
            opened.close()
    if result.ok:
        result.note = (
            f"{result.samples:,} sample{'' if result.samples == 1 else 's'} "
            f"{'marked' if result.committed else 'would be marked'} excluded, with no value. "
            "What was measured is kept in point_data_measured. It can be undone."
        )
    return result


# --- many findings at once, each by Plenum's suggestion ---------------------------

_IDS = 400  # findings in one question to the store, or one write (a point is in it once)
_ROWS = 50_000  # samples in one write
_NEAR = dt.timedelta(hours=1)  # findings read together lie within this of each other
_CRITICAL = "a critical point"
_NO_SUGGESTION = "Plenum has no suggestion for it"
_REFUSED = "the store refused it"


@dataclass
class ManyResult(Result):
    action: str = "fill_data_quality_suggested"
    asked: int = 0  # findings it was asked of
    findings: int = 0  # of them, filled (or that would be)
    points: int = 0  # on this many points
    samples: int = 0  # estimated samples written (or that would be)
    by_method: dict[str, int] = field(default_factory=dict)  # the way, in words -> findings
    left: dict[str, int] = field(default_factory=dict)  # why not, in words -> findings
    left_points: int = 0  # points with a finding that was left
    critical: int = 0  # of `findings`, on a critical point (only with include_critical)
    batch: str | None = None  # what was filled together: undo it all by this
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class _Planned:
    f: _Finding
    t: _Target
    method: str
    values: list[float]


def _sets(found: list[_Finding]) -> list[list[_Finding]]:
    """Findings in sets a few hundred strong that lie within an hour of
    each other, a point in a set once: one question to the store, and one
    write, a set."""
    out: list[list[_Finding]] = []
    lo = hi = None
    points: set[str] = set()
    for f in sorted(found, key=lambda f: (f.start, f.id)):
        end = f.end or f.start
        fits = (
            out
            and len(out[-1]) < _IDS
            and f.point not in points
            and max(hi, end) - min(lo, f.start) <= _NEAR
        )
        if not fits:
            out.append([])
            lo, hi, points = f.start, end, set()
        out[-1].append(f)
        points.add(f.point)
        lo, hi = min(lo, f.start), max(hi, end)
    return out


def _near(store: Store, found: list[_Finding]) -> dict[str, list[tuple[dt.datetime, float]]]:
    """The good samples of each point of a set of gaps, from the first gap's
    start to the last one's end: the samples either side of every gap, in
    one read."""
    got = store.query(
        f"SELECT toString(point_id), ts, {_NUM} FROM {{db}}.point_data "  # noqa: S608
        f"WHERE point_id IN {{ids:Array(UUID)}} AND ts >= {_T6 % 'a'} AND ts <= {_T6 % 't'} "
        "AND quality IS NULL AND val_num IS NOT NULL AND isFinite(val_num) "
        "ORDER BY point_id, ts",
        {
            "ids": [f.point for f in found],
            "a": _t6(min(f.start for f in found)),
            "t": _t6(max(f.end for f in found)),
        },
    )
    out: dict[str, list[tuple[dt.datetime, float]]] = {}
    for pid, at, v in got:
        out.setdefault(pid, []).append((quality._naive(at), float(v)))
    return out


def _why_short(f: _Finding) -> str | None:
    """Why a finding is not filled with the others, in a few words."""
    if not f.there:
        return "its samples are no longer in the store"
    if f.outcome is not None:
        return "already decided"
    if f.end is None:
        return "still going on"
    if f.value_kind != "number":
        return "not a number point"
    if f.kind == "missing" and not f.expect_s:
        return "nothing says how often its samples are due"
    return None


def _write_set(
    conn: psycopg.Connection,
    store: Store,
    plans: list[_Planned],
    batch: str,
    by: str | None,
    note: str | None,
) -> str | None:
    """Fill a set of gaps in one write. Returns why the store refused, or
    None: then every one of them is done."""
    made = [(str(uuid.uuid4()), p) for p in plans]
    with conn.cursor() as cur:
        cur.executemany(
            "insert into quality_correction (id, finding_id, building_id, point_id, outcome, "
            "method, first_ts, last_ts, samples, added, made_by, batch) "
            "values (%s, %s, %s, %s, 'fill', %s, %s, %s, %s, true, %s, %s)",
            [
                (
                    cid,
                    p.f.id,
                    p.f.building,
                    p.f.point,
                    p.method,
                    p.t.times[0],
                    p.t.times[-1],
                    len(p.t.times),
                    by,
                    batch,
                )
                for cid, p in made
            ],
        )
    conn.commit()  # the records are there before the store is touched
    ids = [cid for cid, _ in made]
    rows = [r for p in plans for r in _new_rows(p.f, p.t, p.values)]
    want: dict[str, int] = {}
    for p in plans:
        want[p.f.point] = want.get(p.f.point, 0) + len(p.t.times)
    try:
        store.append_rows(design.POINT_DATA, rows, dedupe=False)
        got = dict(
            store.query(
                "SELECT toString(point_id), count() FROM {db}.point_data "  # noqa: S608
                f"WHERE point_id IN {{ids:Array(UUID)}} AND ts >= {_T6 % 'a'} "
                f"AND ts <= {_T6 % 't'} AND quality IS NOT NULL GROUP BY point_id",
                {
                    "ids": sorted(want),
                    "a": _t6(min(p.t.times[0] for p in plans)),
                    "t": _t6(max(p.t.times[-1] for p in plans)),
                },
            )
        )
        short = sum(int(got.get(pid, 0)) < n for pid, n in want.items())
        if short:
            raise StoreError(f"the store does not hold the estimated samples of {short} points")
    except StoreError as exc:
        error, state = str(exc), "undone"
        for _, p in made:
            try:
                _unwrite(store, p.f.point, p.t.times[0], p.t.times[-1], True)
            except StoreError:
                state = "failed"
        if state == "failed":
            error += "; some estimated samples could not be taken out: undo these corrections"
        with conn.cursor() as cur:
            cur.execute(
                "update quality_correction set state = %s, error = %s where id = any(%s::uuid[])",
                (state, error, ids),
            )
        conn.commit()
        return error
    with conn.cursor() as cur:
        cur.execute(
            "update quality_correction set state = 'done' where id = any(%s::uuid[])", (ids,)
        )
        cur.execute(
            "update quality_finding set outcome = 'fill', decided_by = %s, decided_at = now(), "
            "note = %s where id = any(%s::uuid[])",
            (by, (note or "").strip() or None, [p.f.id for p in plans]),
        )
        # a virtual point that reads one of these works the range out again
        from plenum.ops import virtual_calc

        for p in plans:
            virtual_calc.mark(cur, p.f.point, p.t.times[0], p.t.times[-1])
    conn.commit()
    return None


def _picked(
    cur: psycopg.Cursor,
    building: str,
    since: dt.datetime | str | None,
    until: dt.datetime | str | None,
    kind: str | None,
) -> list[str]:
    """The findings of a building that began in a stretch of time and that
    nobody has decided: what an outage is, said without its ids."""
    from plenum.ops.edit import _resolve

    bid, _, _ = _resolve(cur, building, kinds=("location",))
    if not (since and until):
        raise ValueError(
            "say when: since and until, around when the findings began (an outage's "
            "started_at, give or take a few minutes)"
        )
    a, t = quality._as_utc(since), quality._as_utc(until)
    if kind and kind not in quality.KINDS:
        raise ValueError(f"no check named {kind!r}: there is {', '.join(quality.KINDS)}")
    cur.execute(
        "select id::text from quality_finding where building_id = %s and outcome is null "
        "and started_at >= %s and started_at <= %s and (%s::text is null or kind = %s)",
        (bid, a, t, kind, kind),
    )
    return [r[0] for r in cur.fetchall()]


def fill_suggested(
    conn: psycopg.Connection,
    ids: list[str] | None = None,
    building: str | None = None,
    since: dt.datetime | str | None = None,
    until: dt.datetime | str | None = None,
    kind: str | None = None,
    note: str | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    include_critical: bool = False,
) -> ManyResult:
    """Fill many findings at once, each by the way Plenum suggests for it:
    every point of an outage, or of a line of several points. Which
    findings: their `ids` (an outage's, a line's), or every undecided
    finding of `building` that began between `since` and `until` (of one
    `kind`, when given).

    A finding is left for a person, and counted under `left` with the
    reason, when its point is critical (unless `include_critical`: the
    person asking has seen that count and said to fill those too; Plenum
    on its own never does), when Plenum has no suggestion for
    it (a long gap in a sensor, a point with no good sample either side),
    when it is still going on, or when it is already decided. The rest are
    filled as `fill` would: estimated samples, what was measured kept, the
    finding marked filled. They carry one `batch`, History lists them as one
    line, and `undo(batch=...)` takes them all back. The dry run reads the
    store and says how many; it changes nothing. Dry run unless `commit`."""
    from plenum.ops import quality_auto
    from plenum.ops.edit import Ambiguous

    result = ManyResult()
    with conn.cursor() as cur:
        try:
            if ids:
                wanted = sorted({str(uuid.UUID(str(i))) for i in ids})
            elif building:
                wanted = _picked(cur, building, since, until, kind)
            else:
                raise ValueError("say which findings: their ids, or a building, since and until")
        except Ambiguous as exc:
            result.problems.append(str(exc))
        except ValueError as exc:
            said = str(exc)
            result.problems.append(
                "ids are findings' ids, as data_quality gives them"
                if "UUID" in said or "hex" in said
                else said
            )
        if result.problems:
            conn.rollback()
            return result
        result.asked = len(wanted)
        found = _findings(cur, wanted) if wanted else []
        crit: dict[str, set[str]] = {}
        for b in {f.building for f in found}:
            crit[b] = quality_auto.critical_points(cur, b)
    conn.rollback()
    if not wanted:
        result.note = "No undecided finding began in that stretch of time."
        return result

    left_points: set[str] = set()

    def leave(f: _Finding | None, why: str) -> None:
        result.left[why] = result.left.get(why, 0) + 1
        if f is not None:
            left_points.add(f.point)

    for _ in range(len(wanted) - len(found)):
        leave(None, "no longer there")
    able: list[_Finding] = []
    for f in found:
        why = _why_short(f)
        if why is None and f.point in crit[f.building] and not include_critical:
            why = _CRITICAL
        if why:
            leave(f, why)
        else:
            able.append(f)
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    batch = str(uuid.uuid4())
    filled: set[str] = set()

    def done(p: _Planned) -> None:
        result.findings += 1
        result.samples += len(p.t.times)
        words = METHOD_WORDS[p.method]
        result.by_method[words] = result.by_method.get(words, 0) + 1
        result.critical += p.f.point in crit[p.f.building]
        filled.add(p.f.point)

    try:
        for group in _sets(able):
            gaps = [f for f in group if f.kind == "missing"]
            near = _near(store, gaps) if len(gaps) > 1 else {}
            plans: list[_Planned] = []
            for f in group:
                t = _target(store, f, near.get(f.point))
                if not t.times or len(t.times) > MAX_SAMPLES:
                    leave(f, "nothing to fill" if not t.times else "too long for one correction")
                    continue
                usable = {}
                for m in BASIC:
                    if m != "manual":
                        got, _ = _values(m, f, t, None)
                        if got is not None:
                            usable[m] = got
                method = _suggest(f, t, set(usable))
                if method is None:
                    leave(f, _NO_SUGGESTION)
                    continue
                with conn.cursor() as cur:
                    held = _active(cur, f, t.times[0], t.times[-1])
                conn.rollback()
                if held:
                    leave(f, "another correction holds the range")
                    continue
                plans.append(_Planned(f, t, method, usable[method]))
            if not commit:
                for p in plans:
                    done(p)
                continue
            # gaps are written a set at a time; a correction that goes over
            # measured rows keeps them first, so it is made one at a time
            added, rest = [p for p in plans if p.t.added], [p for p in plans if not p.t.added]
            while added:
                n, size = 0, 0
                while n < len(added) and (n == 0 or size + len(added[n].t.times) <= _ROWS):
                    size += len(added[n].t.times)
                    n += 1
                now, added = added[:n], added[n:]
                error = _write_set(conn, store, now, batch, by, note)
                for p in now:
                    if error:
                        leave(p.f, _REFUSED)
                    else:
                        done(p)
                if error and error not in result.problems:
                    result.problems.append(f"the store refused a fill: {error}")
            for p in rest:
                one = FixResult(method=p.method)
                _correct(conn, store, p.f, p.method, None, by, note, True, one, batch=batch)
                if one.committed:
                    done(p)
                else:
                    leave(p.f, _REFUSED)
                    result.problems.extend(x for x in one.problems if x not in result.problems)
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if opened is not None:
            opened.close()
    result.points, result.left_points = len(filled), len(left_points)
    result.committed = commit and result.findings > 0
    result.batch = batch if result.committed else None
    result.note = _many_words(result, commit)
    return result


def _n(n: int, one: str, many: str | None = None) -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _many_words(r: ManyResult, commit: bool) -> str:
    """What was filled and what was left, as a sentence or two."""
    if r.findings:
        ways = ", ".join(
            f"{n:,} by {w[0].lower() + w[1:]}"
            for w, n in sorted(r.by_method.items(), key=lambda x: -x[1])
        )
        said = (
            f"{_n(r.points, 'point')} {'filled' if commit else 'would be filled'} with "
            f"Plenum's suggestion ({ways}): {_n(r.samples, 'estimated sample')}"
            f"{'' if commit else ' would be'} added."
            + (" One undo takes it all back." if commit else " It can be undone in one go.")
        )
        if r.critical:
            said += (
                f" {r.critical:,} of them {'are' if r.critical > 1 else 'is'} on a critical point."
            )
    else:
        said = "Nothing " + ("was" if commit else "would be") + " filled."
    if r.left:
        said += (
            " Left for you: "
            + ", ".join(f"{n:,} ({why})" for why, n in sorted(r.left.items(), key=lambda x: -x[1]))
            + "."
        )
    return said


@dataclass
class UndoResult(Result):
    action: str = "undo_data_quality_correction"
    corrections: int = 0
    samples: int = 0
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _foreign(cur: psycopg.Cursor, rows: list[tuple]) -> bool:
    """Whether a correction that is not one of `rows` holds samples of
    their points between the first and the last of them."""
    cur.execute(
        "select exists (select 1 from quality_correction where point_id = any(%s::uuid[]) "
        "and state <> 'undone' and first_ts <= %s and last_ts >= %s "
        "and not (id = any(%s::uuid[])))",
        (
            [r[2] for r in rows],
            max(r[4] for r in rows),
            min(r[3] for r in rows),
            [r[0] for r in rows],
        ),
    )
    return bool(cur.fetchone()[0])


def _undo_sets(rows: list[tuple]) -> list[list[tuple]]:
    """Fills of gaps in sets that one delete takes out: within an hour of
    each other, a point in a set once. Anything else is a set of its own."""
    out: list[list[tuple]] = []
    lo = hi = None
    points: set[str] = set()
    for r in sorted(rows, key=lambda r: (not r[5], r[3], r[0])):
        fits = (
            out
            and r[5]
            and out[-1][0][5]
            and len(out[-1]) < _IDS
            and r[2] not in points
            and max(hi, r[4]) - min(lo, r[3]) <= _NEAR
        )
        if not fits:
            out.append([])
            lo, hi, points = r[3], r[4], set()
        out[-1].append(r)
        points.add(r[2])
        lo, hi = min(lo, r[3]), max(hi, r[4])
    return out


def _undo_rows(
    conn: psycopg.Connection,
    store: Store,
    rows: list[tuple],
    by: str | None,
    result: UndoResult,
) -> None:
    """Take corrections back: `rows` are (id, finding, point, first, last,
    added, samples). Fills of gaps made together go out of the store a set
    at a time; the rest one by one."""
    from plenum.ops import virtual_calc

    for group in _undo_sets(rows):
        undone: list[tuple] = []
        try:
            together = False
            if len(group) > 1:
                with conn.cursor() as cur:
                    together = not _foreign(cur, group)
                conn.rollback()
            if together:
                store.change(
                    "DELETE FROM {db}.point_data WHERE point_id IN {ids:Array(UUID)} "  # noqa: S608
                    f"AND ts >= {_T6 % 'a'} AND ts <= {_T6 % 't'} AND quality IS NOT NULL",
                    {
                        "ids": [r[2] for r in group],
                        "a": _t6(min(r[3] for r in group)),
                        "t": _t6(max(r[4] for r in group)),
                    },
                )
                undone = group
            else:
                for r in group:
                    _unwrite(store, r[2], r[3], r[4], r[5])
                    undone.append(r)
        except StoreError as exc:
            result.problems.append(f"the store refused: {exc}")
        if undone:
            with conn.cursor() as cur:
                cur.execute(
                    "update quality_correction set state = 'undone', undone_by = %s, "
                    "undone_at = now() where id = any(%s::uuid[])",
                    (by, [r[0] for r in undone]),
                )
                cur.execute(
                    "update quality_finding set outcome = null, decided_by = null, "
                    "decided_at = null, note = null "
                    "where id = any(%s::uuid[]) and outcome in ('fill', 'exclude')",
                    ([r[1] for r in undone],),
                )
                for r in undone:
                    virtual_calc.mark(cur, r[2], r[3], r[4])
            conn.commit()
            result.committed = True
        if result.problems:
            return


def undo(
    conn: psycopg.Connection,
    correction_id: str | None = None,
    finding_id: str | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
    batch: str | None = None,
    finding_ids: list[str] | None = None,
) -> UndoResult:
    """Undo a correction (by its id), the corrections of a finding (or of
    several, `finding_ids`), or everything filled together (`batch`, as
    `fill_suggested` and the history give it): the measured rows go back
    into `point_data`, the rows a fill added are taken out, and the finding
    is undecided again. The record of the correction stays, marked undone.
    Dry run unless `commit`."""
    result = UndoResult()
    try:
        if finding_ids:
            ref, col = sorted({str(uuid.UUID(str(i))) for i in finding_ids}), "finding_id"
        else:
            ref = [str(uuid.UUID(str(correction_id or finding_id or batch)))]
            col = "id" if correction_id else "finding_id" if finding_id else "batch"
    except ValueError:
        result.problems.append("give a correction's id, a finding's, or a batch's")
        return result
    with conn.cursor() as cur:
        cur.execute(
            "select id::text, finding_id::text, point_id::text, "  # noqa: S608
            "first_ts, last_ts, added, samples from quality_correction "
            f"where {col} = any(%s::uuid[]) "
            "and state <> 'undone' order by made_at desc",
            (ref,),
        )
        rows = cur.fetchall()
    conn.rollback()
    if not rows:
        result.problems.append("there is no correction to undo there")
        return result
    result.corrections, result.samples = len(rows), sum(r[6] for r in rows)
    if not commit:
        return result
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        _undo_rows(conn, store, rows, by, result)
    finally:
        if opened is not None:
            opened.close()
    if result.ok:
        many = result.corrections > 1
        result.note = (
            f"The measured samples are back, and the {_n(result.corrections, 'finding')} "
            f"{'are' if many else 'is'} undecided again."
            if many
            else "The measured samples are back, and the finding is undecided again."
        )
    return result


# --- the history -----------------------------------------------------------------


@dataclass
class Correction:
    id: str
    finding_id: str
    point_id: str
    point: str
    outcome: str
    words: str  # "Straight line", "Excluded"
    samples: int
    added: bool
    first_ts: dt.datetime
    last_ts: dt.datetime
    state: str  # writing | done | undone | failed
    made_by: str | None = None
    made_at: dt.datetime | None = None
    undone_by: str | None = None
    undone_at: dt.datetime | None = None
    value: float | None = None
    error: str | None = None
    auto: dict[str, Any] | None = None  # Plenum made it itself: the rule that allowed it
    source: str | None = None  # where its values came from: the other point, or the file


@dataclass
class Batch:
    """Corrections made together (`fill_suggested`): one line of the
    history, and one undo."""

    id: str
    findings: int
    points: int
    samples: int
    methods: dict[str, int]  # the way, in words -> findings
    first_ts: dt.datetime
    last_ts: dt.datetime
    live: int  # of them, still in the store (not undone)
    unfinished: int  # of them, that did not finish: undo them
    made_by: str | None = None
    made_at: dt.datetime | None = None
    undone_by: str | None = None
    undone_at: dt.datetime | None = None
    words: str = ""


@dataclass
class HistoryResult(Result):
    # one at a time; those made together are under `batches`, not here
    corrections: list[Correction] = field(default_factory=list)
    batches: list[Batch] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def corrections(conn: psycopg.Connection, building: str, limit: int = 200) -> HistoryResult:
    """Every correction made in a building, the newest first, with who and
    when, and whether it was undone."""
    from plenum.ops.edit import Ambiguous, _resolve

    result = HistoryResult()
    with conn.cursor() as cur:
        try:
            bid, _, _ = _resolve(cur, building, kinds=("location",))
        except (ValueError, Ambiguous) as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        cur.execute(
            "select c.id::text, c.finding_id::text, c.point_id::text, "
            "trim(coalesce(ps.row ->> 'owner_name', '') || ' ' || "
            "coalesce(ps.row ->> 'point_name', 'a removed point')), c.outcome, c.method, "
            "c.samples, c.added, c.first_ts, c.last_ts, c.state, c.made_by, c.made_at, "
            "c.undone_by, c.undone_at, c.value, c.error, c.auto, coalesce(c.source, "
            "trim(coalesce(po.row ->> 'owner_name', '') || ' ' || (po.row ->> 'point_name'))) "
            "from quality_correction c left join point_stream ps on ps.point_id = c.point_id "
            "left join point_stream po on po.point_id = c.other_point "
            "where c.building_id = %s and c.batch is null order by c.made_at desc limit %s",
            (bid, limit),
        )
        for r in cur.fetchall():
            words = METHOD_WORDS[r[5]] if r[4] == "fill" else "Excluded"
            result.corrections.append(Correction(*r[:5], words, *r[6:]))
        cur.execute(
            "select batch::text, method, count(*), count(distinct point_id), sum(samples), "
            "min(first_ts), max(last_ts), count(*) filter (where state <> 'undone'), "
            "count(*) filter (where state in ('writing', 'failed')), min(made_by), "
            "min(made_at), max(undone_by), max(undone_at) from quality_correction "
            "where building_id = %s and batch is not null group by batch, method "
            "order by min(made_at) desc",
            (bid,),
        )
        by_id: dict[str, Batch] = {}
        for r in cur.fetchall():
            b = by_id.get(r[0])
            if b is None:
                b = by_id[r[0]] = Batch(r[0], 0, 0, 0, {}, r[5], r[6], 0, 0, r[9], r[10])
                result.batches.append(b)
            b.findings += r[2]
            b.points += r[3]  # a point is filled one way in a batch
            b.samples += r[4]
            b.methods[METHOD_WORDS[r[1]]] = r[2]
            b.first_ts, b.last_ts = min(b.first_ts, r[5]), max(b.last_ts, r[6])
            b.live += r[7]
            b.unfinished += r[8]
            if r[12] and (b.undone_at is None or r[12] > b.undone_at):
                b.undone_by, b.undone_at = r[11], r[12]
        for b in result.batches[:]:
            ways = ", ".join(
                f"{n:,} by {w[0].lower() + w[1:]}"
                for w, n in sorted(b.methods.items(), key=lambda x: -x[1])
            )
            b.words = (
                f"{_n(b.points, 'point')} filled together with Plenum's suggestion "
                f"({ways}): {_n(b.samples, 'sample')} added"
            )
        result.batches = result.batches[:limit]
    conn.rollback()
    return result


def apply_pending(conn: psycopg.Connection, store: Store, building: str) -> int:
    """Mark in the store the ranges excluded before Plenum wrote exclusions
    there (0.20.3 recorded them in Postgres only). Returns how many."""
    with conn.cursor() as cur:
        cur.execute(
            "select f.id::text, f.decided_by, f.note from quality_finding f "
            "where f.building_id = %s and f.outcome = 'exclude' and f.ended_at is not null "
            "and f.kind <> 'missing' and not exists (select 1 from quality_correction c "
            "where c.finding_id = f.id)",
            (building,),
        )
        waiting = cur.fetchall()
    conn.rollback()
    done = 0
    for fid, by, note in waiting:
        if exclude(conn, fid, note=note, by=by, commit=True, store=store).committed:
            done += 1
    return done
