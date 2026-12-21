"""Data quality, checks that learn (0.37.0; docs/data-quality.md, Checks
that learn).

A written check (`plenum.ops.quality_checks`) is a condition a person can
put into words. Much of what goes wrong with a point cannot be: a reading
that is inside every limit and still not what this point reads. These
three checks take what is usual from the point's own history, so nobody
has to say it:

    unusual   an hour far outside what the point read at that time of day
              (the hour and the one either side) in the two weeks before
              (0.46.0; before, every hour of them): a room that warms every
              morning is usual in the morning
    pattern   an hour far from what the point reads at that time of the
              week (the same hour, give or take one, of the four weeks
              before): a fan that runs at night
    shift     two days running that moved the same way from the two weeks
              before, and stayed: a sensor that drifted, a setpoint changed

Each is saved as a check is (a name, a group of points, a `method` and a
`level`), listed with them, and what it finds is a finding like any other.
None is there until somebody adds one.

How they are worked out, the same in every store: a point's samples are
put into hours (days for `shift`), each by its median, so one odd sample
is nothing. `far` is counted in spreads: the middle half of what is being
compared with (its interquartile range), times a number the level picks.
`pattern` compares with a dozen hours at most, so its spread is one that a
bad afternoon among them cannot move: twice the middle distance from their
middle.
A spread has a floor (0.38.0): on a point held very steady the middle half
is so narrow that a move nobody would look at is many spreads away. So a
spread is never less than 15% of the whole swing of what is compared with,
nor half a percent of the usual value. A check may also carry `least`, the
smallest difference from what is usual its owner wants to hear about, in
the point's own unit: measured from the nearest edge of the usual band
(0.46.0; before, from its middle), the band the page shows.

`unusual` takes the same hours of the day: the hour and the one either side,
over the two weeks before. Where those are fewer than five days' worth (a
point that reports only some hours, or has a hole), it widens to three hours
either side; with fewer still the hour is left alone.

A point is left alone while it has too little history to say what is
usual, and when what is usual has never moved at all (a setpoint that has
never moved: the flatline and range checks are for that).

An hour is looked at once it is over, and a day once it is over (days are
UTC days), so these findings come up to an hour, or a day, after the
samples. They always have an end. What is usual moves along with the
point: something that stays wrong for weeks becomes what is usual, and
the finding ends.

Hours and days are counted in UTC. Where clocks change, the same time of
the week is an hour off for the four weeks after; `pattern` compares with
the hour before and after as well, which takes most of that up.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from plenum.ops import quality
from plenum.publish.clickhouse import Given, Store

METHODS = ("unusual", "pattern", "shift")
LEVELS = ("low", "normal", "high")
METHOD_WORDS = {
    "unusual": "Unusual for this point",
    "pattern": "Broke its daily pattern",
    "shift": "Shifted and stayed",
}
# what each looks for, as the end of "Flag ..."
LOOKS_FOR = {
    "unusual": (
        "readings far from what the point has read at that time of day in the last two weeks"
    ),
    "pattern": "readings far from what the point usually reads at that time of the week",
    "shift": "a point that moved to a new level and stayed there for two days",
}
# how many spreads away counts, by level: a higher level finds more
_FAR = {
    "unusual": {"low": 5.0, "normal": 3.0, "high": 2.0},
    "pattern": {"low": 6.0, "normal": 4.0, "high": 2.5},
    "shift": {"low": 4.0, "normal": 3.0, "high": 2.0},
}
_HOUR, _DAY, _WEEK = 3600, 86400, 604800
_STEP = {"unusual": _HOUR, "pattern": _HOUR, "shift": _DAY}
# how far back what is usual is taken from, and how much of it there must be
_BACK = {"unusual": 14 * _DAY, "pattern": 4 * _WEEK + _HOUR, "shift": 15 * _DAY}
_ENOUGH = {"unusual": 72, "pattern": 6, "shift": 7}
# `unusual` (0.46.0): the hours at that time of day it needs, of the two weeks before
# (five days of the hour and the one either side), and how many hours either side it
# widens to when it has fewer
_ENOUGH_AT_HOUR, _WIDER = 15, 3
DEFAULT_MINUTES = {"unusual": 120, "pattern": 120, "shift": 0}
# the least `pattern` calls a spread: this much of the point's spread over the four weeks
_LEAST = 0.1

_VALUE = f"if(abs(d.val_num) < {quality._TINY}, 0, d.val_num)"
_T = quality._T
# a point's hours (or days), each by its median: `<step>`, `<from>` and `<stats>` are put
# in by `_sql`, from here only
_SQL = (
    "SELECT toString(point_id), h, m, c, lo, hi FROM ("  # noqa: S608 - constants
    "SELECT point_id, hs[i] AS h, ms[i] AS m, cs[i] AS c, <stats> FROM ("
    "SELECT point_id, arraySort(groupArray((h, m, c))) AS a, "
    "arrayMap(x -> x.1, a) AS hs, arrayMap(x -> x.2, a) AS ms, arrayMap(x -> x.3, a) AS cs "
    "FROM (SELECT d.point_id AS point_id, "
    "toInt64(intDiv(toUnixTimestamp(d.ts), <step>) * <step>) AS h, "
    f"quantileExact(0.5)({_VALUE}) AS m, count() AS c "
    "FROM {db}.point_data AS d WHERE d.point_id IN (SELECT point_id FROM p) "
    f"AND d.ts >= {_T % 'b'} AND d.ts < {_T % 't'} "
    "AND d.quality IS NULL AND d.val_num IS NOT NULL GROUP BY point_id, h) "
    "GROUP BY point_id) "
    "ARRAY JOIN arrayFilter(j -> hs[j] >= <from>, arrayEnumerate(hs)) AS i) "
    "WHERE ok ORDER BY point_id, h"
)
_Q1, _Q2, _Q3, _P01, _P99 = (
    f"arrayReduce('quantileExact({q})', %s)" for q in ("0.25", "0.5", "0.75", "0.01", "0.99")
)
# A spread is never taken for less than these (0.38.0). A room held within a fifth of
# a degree has a middle half so narrow that half a degree is "far" from it, and nobody
# wants to hear of half a degree: this much of the whole swing of what is compared
# with, and this much of the usual value itself (a third of a degree at 66).
_OF_SWING, _OF_VALUE = 0.15, 0.005
_STATS = {
    # outside the middle half of the two weeks before, by k of its width
    # (0.46.0) of the same hours of the day only, so that a daily routine (rooms warming
    # every morning) is what is usual at that hour: the hour and the one either side, or,
    # where those have too few, three either side
    "unusual": (
        f"arrayFilter((x, t) -> t < hs[i] AND t >= hs[i] - {14 * _DAY}, ms, hs) AS every, "
        f"arrayFilter((x, t) -> t < hs[i] AND t >= hs[i] - {14 * _DAY} "
        f"AND (hs[i] - t + {_HOUR}) % {_DAY} <= {2 * _HOUR}, ms, hs) AS near, "
        f"arrayFilter((x, t) -> t < hs[i] AND t >= hs[i] - {14 * _DAY} "
        f"AND (hs[i] - t + {_WIDER * _HOUR}) % {_DAY} <= {2 * _WIDER * _HOUR}, ms, hs) AS wider, "
        f"if(length(near) >= {_ENOUGH_AT_HOUR}, near, wider) AS base, "
        f"{_Q1 % 'base'} AS q1, {_Q2 % 'base'} AS mid, {_Q3 % 'base'} AS q3, "
        f"{_P99 % 'base'} - {_P01 % 'base'} AS swing, "
        f"greatest(q3 - q1, {_OF_SWING} * swing, {_OF_VALUE} * abs(mid)) AS spread, "
        "q1 - <k> * spread AS lo, q3 + <k> * spread AS hi, "
        f"(length(every) >= {_ENOUGH['unusual']} AND length(base) >= {_ENOUGH_AT_HOUR} "
        "AND swing > 0 AND (m < lo OR m > hi) AND greatest(lo - m, m - hi) >= <least>) AS ok"
    ),
    # away from the same hour of the week, give or take one, of the four weeks before
    "pattern": (
        f"arrayFilter((x, t) -> hs[i] - t >= {_WEEK - _HOUR} AND hs[i] - t <= {_BACK['pattern']} "
        f"AND (hs[i] - t + {_HOUR}) % {_WEEK} <= {2 * _HOUR}, ms, hs) AS base, "
        f"arrayFilter((x, t) -> t < hs[i] AND t >= hs[i] - {4 * _WEEK}, ms, hs) AS every, "
        f"{_Q2 % 'base'} AS mid, "
        # so few hours are compared that one bad afternoon among them would hide the next:
        # their spread is twice the middle distance from their middle, which it cannot move
        f"greatest(2 * {_Q2 % 'arrayMap(x -> abs(x - mid), base)'}, "
        f"{_LEAST} * ({_Q3 % 'every'} - {_Q1 % 'every'}), {_OF_VALUE} * abs(mid)) AS spread, "
        "mid - <k> * spread AS lo, mid + <k> * spread AS hi, "
        f"(length(base) >= {_ENOUGH['pattern']} AND spread > 0 AND (m < lo OR m > hi) "
        "AND greatest(lo - m, m - hi) >= <least>) AS ok"
    ),
    # this day and the one before both moved the same way from the two weeks before them
    "shift": (
        f"arrayFilter((x, t) -> t < hs[i] - {_DAY} AND t >= hs[i] - {15 * _DAY}, ms, hs) AS base, "
        f"{_Q2 % 'base'} AS mid, arrayMax(base) - arrayMin(base) AS swing, "
        f"greatest({_Q3 % 'base'} - {_Q1 % 'base'}, {_OF_SWING} * swing, "
        f"{_OF_VALUE} * abs(mid)) AS spread, "
        f"indexOf(hs, hs[i] - {_DAY}) AS y, "
        "mid - <k> * spread AS lo, mid + <k> * spread AS hi, "
        f"(length(base) >= {_ENOUGH['shift']} AND swing > 0 AND y > 0 "
        "AND ((m > hi AND ms[y] > hi) OR (m < lo AND ms[y] < lo)) "
        "AND greatest(lo - m, m - hi) >= <least> AND greatest(lo - ms[y], ms[y] - hi) >= <least>) "
        "AS ok"
    ),
}


def words(method: str, level: str, minutes: float = 0, least: float | None = None) -> str:
    """A learned check as a sentence."""
    from plenum.ops.quality_checks import _span

    return (
        f"{METHOD_WORDS[method]}: {LOOKS_FOR[method]}"
        + (f", for {_span(minutes)} or more" if minutes and method != "shift" else "")
        + (f", and at least {least:g} outside what is usual" if least else "")
        + f" ({level} sensitivity)"
    )


def checks(point: quality._Point) -> bool:
    """Whether a point is one these checks can say anything about: a number
    that is not a counter (a counter is never where it was)."""
    return point.kind == "number" and not point.counter


@dataclass
class Run:
    point: str
    start: dt.datetime
    end: dt.datetime
    samples: int
    low: float | None  # the lowest and highest hour (or day) in it
    high: float | None
    usual_low: float | None  # where an hour would not have been flagged, as it began
    usual_high: float | None


def _at(seconds: int) -> dt.datetime:
    return dt.datetime.fromtimestamp(seconds, dt.UTC).replace(tzinfo=None)


def _seconds(t: dt.datetime) -> int:
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.UTC)
    return int(t.timestamp())


def steps(method: str, since: dt.datetime, to: dt.datetime) -> bool:
    """Whether an hour (a day, for `shift`) ended in (since, to]: there is
    something new for the check to look at."""
    step = _STEP[method]
    return _seconds(to) // step > _seconds(since) // step


def found(
    store: Store,
    method: str,
    level: str,
    points: list[str],
    since: dt.datetime,
    to: dt.datetime,
    for_s: int = 0,
    least: float | None = None,
) -> list[Run]:
    """What a learned check finds in the whole hours (days) that lie in
    [since, to]: one `Run` for each unbroken stretch of flagged hours that
    lasted `for_s`, a point's runs in order. Reads further back than
    `since`, for what is usual. `least`: an hour must also be this far
    outside the usual band (from its nearest edge), in the point's own unit."""
    step = _STEP[method]
    first = -(-_seconds(since) // step) * step  # the first whole hour in the range
    last = _seconds(to) // step * step  # where the last whole hour ends
    if not points or last <= first:
        return []
    sql = (
        _SQL.replace("<stats>", _STATS[method])
        .replace("<k>", repr(_FAR[method][level]))
        .replace("<least>", repr(max(float(least or 0), 0.0)))
        .replace("<step>", str(step))
        .replace("<from>", str(first))
    )
    span = {"b": quality._text(_at(first - _BACK[method])), "t": quality._text(_at(last))}
    given = Given("p", (("point_id", "UUID"),), [(p,) for p in points])
    out: list[Run] = []
    for pid, h, m, c, lo, hi in store.query(sql, span, given):
        h, m = int(h), quality._num(m)
        # a shift is of the day before as well
        s = _at(h - (_DAY if method == "shift" else 0))
        e = _at(h + step)
        was = out[-1] if out else None
        # an hour between two flagged ones that was just inside is part of the same thing
        near = dt.timedelta(seconds=0 if method == "shift" else step)
        if was is not None and was.point == pid and s <= was.end + near:
            was.end, was.samples = e, was.samples + int(c)
            was.low = min(v for v in (was.low, m) if v is not None) if m is not None else was.low
            was.high = max(v for v in (was.high, m) if v is not None) if m is not None else was.high
        else:
            out.append(Run(pid, s, e, int(c), m, m, quality._num(lo), quality._num(hi)))
    return [r for r in out if (r.end - r.start).total_seconds() >= for_s]
