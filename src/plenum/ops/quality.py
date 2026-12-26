"""Data quality: find, show and decide (0.20.0 to 0.20.3; docs/data-quality.md).

Plenum asks one thing of a sample: is it a faithful record of what
happened? Five checks look for the ones that are not:

    missing    a sample that was due did not arrive
    flatline   a sensor read exactly the same value for too long
    range      a value its class cannot have, or one that is not a number
    spike      one or two samples that jump and come straight back
    counter    a running total that went backwards or leapt

They run in the data foundation, as queries, on the finished values in
`point_data`: the store is the only place with a point's whole history.
What they find is kept in Postgres (`quality_finding`), one row for a time
range, not one a sample. Nothing in the store is changed by this release,
and nothing here decides what to do about a finding: that is a person's
(`decide`, 0.20.3): fix at the source, exclude, or not a problem.

**When.** `run`, after each run of the sender (`plenum publish stream`), for
every building whose point data is streaming. By itself Plenum looks at new
samples only. The first time it meets a building it looks back 30 days (the
`quality.look_back_days` setting) and no further. Anything older is checked
when a person asks (`check_range`).

**How a run reads the store.** A window is the new samples and, before
them, as much as the longest check needs to see (`_OVERLAP`: a flatline is
a day long before it is one). What a window finds is merged into what is
already there: the same finding seen again is the same row, a finding that
went on is made longer, a missing finding whose samples arrived late is
taken away.

**What is due.** A point's `sample_interval_s` or `heartbeat_s` as it was
published (`point_stream.row`): what the store was told to expect. So a
sampling rule changes what "missing" means, by design.

**Device health** is two measured numbers, never a score: delivery (of the
samples that were due, the share that arrived; `quality_point_day`) and
data (of the samples that arrived, the share with no finding against
them), over the last 7 days. The colour is from the worse one.

The limits and durations are the defaults below, by Brick class and unit.
They are deliberately loose: a real building's findings set them, and an
owner's sensitivity rules change them for a group of points
(`ops.quality_rules`, 0.20.3).

A counter that rolls over (999.9, then 0, on a device that counts to 1,000)
is the device's counter and a faithful record: not a finding (0.20.3).
Where a point rolls over is kept (`quality_point.rolls_over_at`).

Which points are counters is not this module's to say: it is the point's
Totalized mark, or the default where nobody set it (`ops.totalized`, 0.49.1).
A rule can turn the check off for a group, or on for one that is not marked.
"""

from __future__ import annotations

import datetime as dt
import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from plenum.ops import jobs, publish_points, totalized
from plenum.ops import publish as core
from plenum.ops import quality_rules as rules_ops
from plenum.ops.edit import Ambiguous, _resolve
from plenum.ops.results import Result, Sample
from plenum.ops.settings import get_setting
from plenum.publish.clickhouse import Given, Store, StoreError

# `custom`: what a saved custom check found (ops.quality_checks, 0.20.6)
KINDS = ("missing", "flatline", "range", "spike", "counter", "custom")
AREAS = ("utility", "mechanical")
# what a person said happens to a finding; none: nobody has said
# `fill` is said by filling (ops.quality_fix), the others by `decide`
DECIDABLE = ("source", "exclude", "dismiss")
OUTCOMES = ("source", "fill", "exclude", "dismiss")
OUTCOME_WORDS = {
    "source": "Fix at the source",
    "fill": "Filled",
    "exclude": "Excluded",
    "dismiss": "Not a problem",
}
# which findings a list holds: `todo` is what still wants a person (nobody
# has said, or it is to be fixed at the source and still going on)
_SHOWN = ("todo", "open", *OUTCOMES, "cleaned", "auto", "all")
OUTAGE_DEVICES = 3  # this many of a node's devices quiet together is one outage
_AGAIN = dt.timedelta(minutes=30)  # bad again within this: the same finding
_TOGETHER = dt.timedelta(minutes=5)  # "together": begun, and ended, within this
KIND_WORDS = {
    "missing": "Missing",
    "flatline": "Flatline",
    "range": "Out of range",
    "spike": "Spike",
    "counter": "Counter fault",
    "custom": "Custom check",
}
LOOK_BACK_DAYS = "quality.look_back_days"
DEFAULT_LOOK_BACK_DAYS = 30
HEALTH_DAYS = 7
GREEN, YELLOW = 99.0, 95.0  # percent: green at and above, yellow at and above, red below
MISSED = 3  # a gap of this many intervals is a finding (as a device's "sampling" is three)
_LOCK = 0x706C6E71  # one quality run at a time (pg advisory lock; "plnq")
_HOUR = dt.timedelta(hours=1)
_DAY = dt.timedelta(days=1)
_CHUNK = _DAY  # how much new time one window of an older range takes
# how much new time one piece of the run takes (0.45.3). Each piece commits
# and moves checked_through, so a run that stops loses one piece at most, and
# the run's time is looked at between pieces. A day was one piece, and the
# checks stopped for 22 hours were then one transaction of 30 minutes.
_PIECE = dt.timedelta(hours=6)
_SERIES_ROWS = 2000  # a graph gets at most about this many values


@dataclass(frozen=True)
class Default:
    """What a check assumes for a Brick class and everything under it. `unit`
    None: whatever the unit. A field left None says nothing for that check."""

    cls: str
    unit: str | None = None
    low: float | None = None
    high: float | None = None
    spike: float | None = None  # a jump of more than this, there and back
    flat_hours: float | None = None
    flat_zero_ok: bool = False  # a flat zero is "off", not a finding


# Loose on purpose (see the module's last paragraph). The nearest class above
# a point that says something for a check, in the point's unit, decides.
DEFAULTS: tuple[Default, ...] = (
    Default("brick:Temperature_Sensor", "°F", low=-60, high=500, spike=20),
    Default("brick:Temperature_Sensor", "°C", low=-50, high=260, spike=11),
    Default("brick:Temperature_Sensor", "K", low=220, high=535, spike=11),
    Default("brick:Temperature_Sensor", flat_hours=24),
    Default("brick:Humidity_Sensor", "%RH", low=0, high=100, spike=30),
    Default("brick:Humidity_Sensor", "%", low=0, high=100, spike=30),
    Default("brick:Humidity_Sensor", flat_hours=24),
    Default("brick:CO2_Sensor", "ppm", low=0, high=10000, spike=1000),
    Default("brick:CO2_Sensor", flat_hours=24),
    Default("brick:Position_Sensor", "%", low=-5, high=105),
    Default("brick:Speed_Sensor", "%", low=-5, high=105),
    Default("brick:Pressure_Sensor", flat_hours=24, flat_zero_ok=True),
    Default("brick:Flow_Sensor", flat_hours=24, flat_zero_ok=True),
    Default("brick:Power_Sensor", flat_hours=24, flat_zero_ok=True),
)
# what a window must see before its new samples, for the longest check
_OVERLAP = dt.timedelta(hours=max(d.flat_hours or 0 for d in DEFAULTS) + 1)


def _overlap(
    points: list[_Point],
    conn: psycopg.Connection | None = None,
    custom: dt.timedelta | None = None,
) -> dt.timedelta:
    """`_OVERLAP`, or more when a rule makes a flatline longer than a day, or
    a custom check asks for a condition to hold longer (`custom`: that, read
    once for a whole run; else it is read here, with `conn`)."""
    longest = dt.timedelta(seconds=max((p.flat_s for p in points), default=0))
    if custom is not None:
        longest = max(longest, custom)
    elif conn is not None:
        from plenum.ops import quality_checks

        with conn.cursor() as cur:
            longest = max(longest, quality_checks.longest(cur))
        conn.rollback()
    return max(_OVERLAP, longest + _HOUR)


def default_words() -> list[dict[str, Any]]:
    """What Plenum ships with, a line a class, unit and check: for the Rules tab."""
    out = []

    def add(d: Default, check: str, words: str) -> None:
        out.append(
            {
                "group": d.cls,
                "group_words": d.cls.split(":", 1)[1].replace("_", " "),
                "unit": d.unit,
                "check": check,
                "words": words,
            }
        )

    for d in DEFAULTS:
        u = f" {d.unit}" if d.unit else ""
        if d.low is not None or d.high is not None:
            said = [
                w
                for w in (
                    f"below {d.low:g}{u}" if d.low is not None else "",
                    f"above {d.high:g}{u}" if d.high is not None else "",
                )
                if w
            ]
            add(d, "range", "a finding " + " or ".join(said))
        if d.spike is not None:
            add(d, "spike", f"a finding at a jump of more than {d.spike:g}{u}, there and back")
        if d.flat_hours is not None:
            add(
                d,
                "flatline",
                f"a finding after {d.flat_hours:g} h at the same value"
                + (", unless it is zero (off)" if d.flat_zero_ok else ""),
            )
    for cls in totalized.CLASSES:
        add(
            Default(cls),
            "counter",
            "checked as running totals when read from a device; a point's Totalized mark "
            "decides over this",
        )
    out.append(
        {
            "group": "all",
            "group_words": "Every point",
            "unit": None,
            "check": "missing",
            "words": f"a finding after {MISSED} missed in a row",
        }
    )
    return out


def look_back_days(conn: psycopg.Connection) -> int:
    v = get_setting(conn, LOOK_BACK_DAYS) or ""
    return int(v) if v.isdigit() and int(v) > 0 else DEFAULT_LOOK_BACK_DAYS


# --- what is known about a point -------------------------------------------------


@dataclass
class _Point:
    id: str
    name: str = ""
    owner: str = ""
    kind: str = "number"
    unit: str | None = None
    cls: str = ""
    origin: str = "device"
    totalized: bool | None = None  # its own mark; None: the default decides
    device: str | None = None  # connection id
    owner_id: str | None = None  # the equipment, meter or room it belongs to
    expect_s: int = 0  # a sample is due this often; 0: nothing is due (change of value)
    gap_s: int = 0  # a gap this long is a missing finding
    slot_s: int = 0  # delivery counts one a slot; 0: every sample
    flat_s: int = 0
    flat_zero: bool = False
    low: float | None = None
    high: float | None = None
    spike: float | None = None
    counter: bool = False
    ranged: bool = True  # the range check is on (a rule can turn it off)

    @property
    def due_every(self) -> int:
        """Seconds between the samples delivery counts."""
        return self.slot_s or self.expect_s


_GIVEN = (
    ("point_id", "UUID"),
    ("gap_s", "UInt32"),
    ("slot_s", "UInt32"),
    ("flat_s", "UInt32"),
    ("flat_zero", "UInt8"),
    ("lo", "Nullable(Float64)"),
    ("hi", "Nullable(Float64)"),
    ("spike", "Nullable(Float64)"),
    ("counter", "UInt8"),
    ("num", "UInt8"),
    ("due", "UInt8"),
)


def _given(points: list[_Point]) -> Given:
    return Given(
        "p",
        _GIVEN,
        [
            (
                p.id,
                p.gap_s,
                p.slot_s,
                p.flat_s,
                p.flat_zero,
                p.low,
                p.high,
                p.spike,
                p.counter,
                p.kind == "number" and p.ranged,
                p.expect_s > 0,
            )
            for p in points
        ],
    )


def _above(cur: psycopg.Cursor, curies: set[str]) -> dict[str, dict[str, int]]:
    """class -> {a class above it, itself included: how far above}."""
    cur.execute(
        """
        with recursive up (curie, iri, depth) as (
            select curie, iri, 0 from brick_class where curie = any(%s)
            union
            select u.curie, s.parent_iri, u.depth + 1
            from up u join brick_subclass s on s.class_iri = u.iri
        )
        select u.curie, b.curie, min(u.depth)
        from up u join brick_class b on b.iri = u.iri group by u.curie, b.curie
        """,
        (list(curies),),
    )
    out: dict[str, dict[str, int]] = {}
    for curie, above, depth in cur.fetchall():
        out.setdefault(curie, {})[above] = depth
    return out


def _apply_defaults(
    p: _Point, above: dict[str, int], rules: list[rules_ops.Rule] | None = None
) -> None:
    """Each check's setting from the nearest class above the point that has
    one, in the point's unit; then the owner's rules over it, the least
    specific first, so the most specific decides."""
    rules = rules or []

    def ruled(check: str) -> list[rules_ops.Rule]:
        return rules_ops.for_point(rules, check, p.id, p.kind, p.unit, above)

    # missing is every kind of value's. A point kept on change is due once a
    # heartbeat whatever a rule says of intervals; it can still be turned off.
    missed, wanted = MISSED, True
    for r in ruled("missing"):
        wanted = not r.off
        missed = r.intervals or missed
    if not wanted:
        p.gap_s = 0
    elif p.expect_s and not p.slot_s:
        p.gap_s = p.expect_s * missed

    def nearest(has) -> Default | None:
        best: tuple[int, int] | None = None
        found = None
        for i, d in enumerate(DEFAULTS):
            if d.cls in above and d.unit in (None, p.unit) and has(d):
                rank = (above[d.cls], 0 if d.unit else 1)
                if best is None or rank < best:
                    best, found = rank, DEFAULTS[i]
        return found

    if p.kind != "number":
        return
    d = nearest(lambda d: d.low is not None or d.high is not None)
    if d:
        p.low, p.high = d.low, d.high
    for r in ruled("range"):
        if r.off:
            p.low = p.high = None
        else:
            p.low = r.low if r.low is not None else p.low
            p.high = r.high if r.high is not None else p.high
    # a number point's sample that is not a number is a finding whatever the
    # limits; a rule that turns the check off turns that off too
    for r in ruled("range"):
        p.ranged = not r.off
    d = nearest(lambda d: d.spike is not None)
    if d:
        p.spike = d.spike
    for r in ruled("spike"):
        p.spike = None if r.off else r.size
    metered = any(c in above for c in totalized.CLASSES)
    # unknown (None) is not a counter until somebody says it is
    p.counter = totalized.effective(p.totalized, p.kind, p.origin, metered) is True
    for r in ruled("counter"):
        # off is off; on is for points nobody marked, so it does not overrule a
        # point somebody said is not a running total
        p.counter = not r.off and p.totalized is not False
    d = nearest(lambda d: d.flat_hours is not None)
    hours, zero_ok = (d.flat_hours, d.flat_zero_ok) if d else (None, False)
    for r in ruled("flatline"):
        if r.off:
            hours = None
        else:
            hours = r.hours if r.hours is not None else hours
            zero_ok = r.zero_ok if r.zero_ok is not None else zero_ok
    # a counter that does not move is equipment that is off; a point kept on
    # change has no two equal samples to compare
    if hours and not p.counter and p.expect_s and not p.slot_s:
        p.flat_s, p.flat_zero = int(hours * 3600), zero_ok


@dataclass
class _Shared:
    """What a run of the checks reads once for all its buildings (0.45.2).
    Read again for each building, the whole model's setups
    (`publish_points.load`) cost the run about the same for every building,
    however few its points: most of a run on an install of many small
    buildings."""

    setups: dict[str, dict[str, str]]  # building -> point -> setup hash
    rules: list[rules_ops.Rule]
    look_back_days: int
    custom: dt.timedelta  # the longest a custom check asks a condition to hold
    above: dict[str, dict[str, int]] = field(default_factory=dict)  # `_above`, as asked


def _shared(conn: psycopg.Connection) -> _Shared:
    from plenum.ops import quality_checks

    with conn.cursor() as cur:
        out = _Shared(
            setups=publish_points.load(cur, []).setups,
            rules=rules_ops.load(cur),
            look_back_days=look_back_days(conn),
            custom=quality_checks.longest(cur),
        )
    conn.rollback()
    return out


def _points(
    cur: psycopg.Cursor, building: str, only: str | None = None, shared: _Shared | None = None
) -> list[_Point]:
    """A building's points whose samples flow: published, and still what was
    published (the sender's own rule, `ops.stream`). `shared`: what the run
    has read once for every building."""
    if shared is not None:
        live = shared.setups.get(building, {})
    else:
        live = publish_points.load(cur, []).setups.get(building, {})
    cur.execute(
        """
        select ps.point_id::text, ps.setup_hash, ps.row, cp.connection_id::text, p.totalized
        from point_stream ps
        left join point p on p.id = ps.point_id
        left join connection_point cp on cp.id = p.connection_point_id
        where ps.building_id = %s and ps.removed_at is null
          -- no more looking at a point of equipment out of service (0.45.0)
          and not exists (select 1 from equipment q
                          where q.id = p.equipment_id and not q.in_service)
        """,
        (building,),
    )
    out = []
    for pid, setup, row, device, mark in cur.fetchall():
        if live.get(pid) != setup or (only and pid != only):
            continue
        if row.get("origin") == "generated":
            # a virtual point: a fault in one is a fault in an input or in its
            # formula, and a finding on both would be the same problem twice
            continue
        p = _Point(
            id=pid,
            name=row.get("point_name") or "",
            owner=row.get("owner_name") or "",
            kind=row.get("kind") or "number",
            unit=row.get("unit"),
            cls=row.get("class_id") or "",
            origin=row.get("origin") or "device",
            totalized=mark,
            device=device,
            owner_id=row.get("owner_id"),
        )
        every, beat = row.get("sample_interval_s"), row.get("heartbeat_s")
        if beat:
            # kept on change: one at least every heartbeat, give or take a read.
            # Counted one a two heartbeats, which a kept sample never skips.
            p.expect_s, p.gap_s, p.slot_s = int(beat), int(beat * 1.1) + 180, int(beat) * 2
        elif every:
            p.expect_s, p.gap_s = int(every), int(every) * MISSED
        out.append(p)
    if shared is not None:
        new = {p.cls for p in out} - set(shared.above)
        if new:
            got = _above(cur, new)
            shared.above.update({c: got.get(c, {}) for c in new})
        above, rules = shared.above, shared.rules
    else:
        above = _above(cur, {p.cls for p in out})
        rules = rules_ops.load(cur)
    for p in out:
        _apply_defaults(p, above.get(p.cls, {}), rules)
    return out


# --- the checks, as the store runs them ------------------------------------------

_T = "toDateTime64({%s:String}, 3, 'UTC')"
_ROWS = (
    "FROM {db}.point_data AS d INNER JOIN p ON p.point_id = d.point_id "  # noqa: S608 - constants
    "WHERE d.point_id IN (SELECT point_id FROM p) "
    f"AND d.ts > {_T % 'a'} AND d.ts <= {_T % 't'} "
)
_BY_POINT = "PARTITION BY d.point_id ORDER BY d.ts"

# a point's first, last and number of samples in the window
_SEEN = (
    "SELECT toString(d.point_id), min(d.ts), max(d.ts), count() "  # noqa: S608 - constants
    + _ROWS
    + "AND p.due = 1 GROUP BY d.point_id"
)
# a silent point's last sample before the window
_BEFORE = (
    "SELECT toString(point_id), max(ts) FROM {db}.point_data "  # noqa: S608 - constants
    "WHERE point_id IN (SELECT point_id FROM p) "
    f"AND ts > {_T % 'f'} AND ts <= {_T % 'a'} GROUP BY point_id"
)
_FIRST = (
    "SELECT toString(point_id), min(ts) FROM {db}.point_data "  # noqa: S608 - constants
    f"WHERE point_id IN (SELECT point_id FROM p) AND ts > {_T % 'f'} GROUP BY point_id"
)
# a gap between two samples; `edge`: the gap is from the window's start
_GAPS = (
    "SELECT toString(point_id), prev, ts, n = 1 FROM ("  # noqa: S608 - constants
    f"SELECT d.point_id AS point_id, d.ts AS ts, p.gap_s AS gap_s, "
    f"lagInFrame(d.ts, 1, {_T % 'a'}) OVER ({_BY_POINT} "
    "ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS prev, "
    f"row_number() OVER ({_BY_POINT}) AS n "
    + _ROWS
    + "AND p.gap_s > 0) WHERE dateDiff('millisecond', prev, ts) >= gap_s * 1000"
)
# The value checks (flatline, out of range, spike, counter) do not look at a
# sample a person corrected (`quality` set): a held value is not a flatline
# and a row with no value is not "not a number". The missing check counts it:
# a filled gap has its samples.
#
# A value this near zero is the device's zero: equipment that is off sends a
# negative zero, or a few of the smallest bits a float has (3.5e-44), where
# another sends 0. The checks read it as zero. (0.20.1 called it a wrong data
# type; the first building's drives and boiler meters, all off, showed it is
# not.) The sample in the store stays what the device sent.
_TINY = 1e-30
_NEAR_ZERO = f"if(abs(assumeNotNull(d.val_num)) < {_TINY}, 0, assumeNotNull(d.val_num))"
_FLAT = (
    "SELECT toString(point_id), min(ts) AS s, max(ts) AS e, count(), any(v) AS val FROM ("  # noqa: S608
    "SELECT point_id, ts, v, flat_s, flat_zero, sum(chg) OVER (PARTITION BY point_id "
    "ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS g FROM ("
    f"SELECT d.point_id AS point_id, d.ts AS ts, {_NEAR_ZERO} AS v, "
    "p.flat_s AS flat_s, p.flat_zero AS flat_zero, "
    f"v != lagInFrame(v, 1, v) OVER ({_BY_POINT} "
    "ROWS BETWEEN 1 PRECEDING AND CURRENT ROW) AS chg "
    + _ROWS
    + "AND p.flat_s > 0 AND d.val_num IS NOT NULL AND d.quality IS NULL)) "
    "GROUP BY point_id, g, flat_s, flat_zero "
    "HAVING dateDiff('second', s, e) >= flat_s AND NOT (flat_zero = 1 AND val = 0)"
)
_RANGE = (
    "SELECT toString(point_id), min(ts), max(ts), count(), min(v), max(v) FROM ("  # noqa: S608
    "SELECT point_id, ts, v, bad, sum(NOT bad) OVER (PARTITION BY point_id "
    "ORDER BY ts ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS g FROM ("
    "SELECT d.point_id AS point_id, d.ts AS ts, d.val_num AS v, "
    "ifNull(d.val_num IS NULL OR NOT isFinite(d.val_num) "
    "OR (p.lo IS NOT NULL AND d.val_num < p.lo) "
    "OR (p.hi IS NOT NULL AND d.val_num > p.hi), 0) AS bad "
    + _ROWS
    + "AND p.num = 1 AND d.quality IS NULL)) "
    "WHERE bad GROUP BY point_id, g"
)
_SPIKE = (
    "SELECT toString(point_id), ts, if(one, ts, nts), v, a FROM ("  # noqa: S608 - constants
    "SELECT point_id, ts, nts, v, a, "
    "abs(v - a) > lim AND abs(v - b) > lim AND abs(a - b) <= lim / 2 AS one, "
    "abs(v - a) > lim AND abs(b - v) <= lim / 2 AND abs(c - a) <= lim / 2 "
    "AND abs(b - c) > lim AS two FROM ("
    "SELECT d.point_id AS point_id, d.ts AS ts, assumeNotNull(d.val_num) AS v, "
    "assumeNotNull(p.spike) AS lim, "
    "lagInFrame(v, 1, v) OVER w AS a, leadInFrame(v, 1, v) OVER w AS b, "
    "leadInFrame(v, 2, v) OVER w AS c, leadInFrame(d.ts, 1, d.ts) OVER w AS nts "
    + _ROWS
    + "AND p.spike > 0 AND d.val_num IS NOT NULL AND d.quality IS NULL "
    f"WINDOW w AS ({_BY_POINT} ROWS BETWEEN 1 PRECEDING AND 2 FOLLOWING))) "
    "WHERE one OR two"
)
# A step back, or a leap: one step that stands alone, far above the steps
# either side of it and above the point's own busiest steps in the window.
# Equipment that starts up takes many big steps in a row, so it is not one
# (0.20.1: the first building's heat pump meter was). The newest step has no
# step after it yet, and is judged by the next run.
_LEAP, _LEAP_OVER_BUSY, _BUSY_RANK = 100, 10, 5
_COUNTER = (
    "WITH steps AS (SELECT point_id, ts, v, pv, pts, rate, "  # noqa: S608 - constants
    "lagInFrame(rate, 1, rate) OVER w2 AS before, leadInFrame(rate, 1, rate) OVER w2 AS after, "
    "row_number() OVER w2 AS i, count() OVER (PARTITION BY point_id) AS of FROM ("
    "SELECT d.point_id AS point_id, d.ts AS ts, "
    "assumeNotNull(d.val_num) AS v, lagInFrame(v, 1, v) OVER w AS pv, "
    "lagInFrame(d.ts, 1, d.ts) OVER w AS pts, "
    "(v - pv) / greatest(dateDiff('second', pts, ts), 1) AS rate "
    + _ROWS
    + "AND p.counter = 1 AND d.val_num IS NOT NULL AND d.quality IS NULL "  # noqa: S608
    f"WINDOW w AS ({_BY_POINT} ROWS BETWEEN 1 PRECEDING AND CURRENT ROW)) "
    "WINDOW w2 AS (PARTITION BY point_id ORDER BY ts "
    "ROWS BETWEEN 1 PRECEDING AND 1 FOLLOWING)) "
    "SELECT toString(s.point_id), s.pts, s.ts, s.pv, s.v, "
    "s.v < s.pv - 1e-6 * greatest(abs(s.pv), 1) AS back, "
    "m.busy * greatest(dateDiff('second', s.pts, s.ts), 1) AS busy_step "
    "FROM steps AS s INNER JOIN ("
    "SELECT point_id, quantileExactIf(0.5)(rate, rate > 0) AS usual, "
    f"arrayElement(arrayReverseSort(groupArrayIf(rate, rate > 0)), "
    f"least({_BUSY_RANK}, toUInt32(countIf(rate > 0)))) AS busy, "
    "countIf(rate > 0) AS n FROM steps GROUP BY point_id) AS m ON m.point_id = s.point_id "
    f"WHERE back OR (m.n >= 20 AND s.i < s.of AND s.rate > {_LEAP_OVER_BUSY} * m.busy "
    f"AND s.rate > {_LEAP} * greatest(s.before, m.usual) "
    f"AND s.rate > {_LEAP} * greatest(s.after, m.usual))"
)
_TALLY = (
    "SELECT toString(d.point_id), toDate(d.ts, 'UTC') AS day, "  # noqa: S608 - constants
    "if(p.slot_s = 0, uniqExact(d.ts), "
    "uniqExact(intDiv(toUnixTimestamp(d.ts), greatest(p.slot_s, 1)))) "
    + _ROWS
    # a sample Plenum estimated was not delivered
    + "AND p.due = 1 AND ifNull(d.quality, '') != 'estimated' GROUP BY d.point_id, day, p.slot_s"
)


# Where a counter may roll over: a power of ten (a display or a scaled
# register that counts to 1,000), or the end of a 16, 31 or 32 bit register,
# as it is or scaled by a power of ten.
_REGISTERS = tuple(2.0**b / 10**j for b in (16, 31, 32) for j in range(4))


def _rollover(was: float | None, to: float | None, busy_step: float) -> float | None:
    """Where a counter that stepped back from `was` to `to` rolled over, or
    None when it did not: it was close under a place counters roll over at
    and came back close above zero, close being a few of its own busiest
    steps (`busy_step`), or a thousandth of the place for a counter that
    barely moves, and never more than a twentieth of it."""
    if was is None or to is None or was <= 0 or to < 0 or to >= was:
        return None
    ten = 10.0 ** math.ceil(math.log10(was) - 1e-12)
    for at in sorted({ten, *_REGISTERS}):
        if at < was * (1 - 1e-9):
            continue
        close = min(max(3 * busy_step, at * 1e-3), at * 0.05)
        if (at - was) + to <= close:
            return at
    return None


def _naive(t: dt.datetime) -> dt.datetime:
    """A time from the store as Postgres keeps sample times: UTC, no zone."""
    return t.astimezone(dt.UTC).replace(tzinfo=None) if t.tzinfo else t


def _text(t: dt.datetime) -> str:
    return _naive(t).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


@dataclass
class _Found:
    point: str
    kind: str
    start: dt.datetime
    end: dt.datetime | None  # None: still so at the end of the window
    samples: int = 0
    detail: dict[str, Any] = field(default_factory=dict)
    edge: bool = False  # it began before the window: only ever part of a finding already there
    check: str | None = None  # a custom check's id: its findings are its own


def _num(v: Any) -> float | None:
    """A number that JSON can carry."""
    if v is None or v != v or v in (float("inf"), float("-inf")):
        return None
    return float(v)


def _detect(
    store: Store,
    points: list[_Point],
    scan_from: dt.datetime,
    to: dt.datetime,
    floor: dt.datetime,
    live: bool,
    cur: psycopg.Cursor | None = None,
    since: dt.datetime | None = None,
) -> tuple[list[_Found], set[str], dict[str, float]]:
    """What the five checks find in (scan_from, to]. `live`: the window ends
    at the newest samples, so what reaches its end is still going on. Also
    the points that had a sample in the window, and the counters seen to
    roll over, with where."""
    by_id = {p.id: p for p in points}
    given = _given(points)
    span = {"a": _text(scan_from), "t": _text(to)}
    found: list[_Found] = []
    rolls: dict[str, float] = {}

    def ask(sql: str) -> list[tuple]:
        return store.query(sql, span, given)

    # missing: gaps between samples, the gap at the end, and points with nothing
    seen: dict[str, tuple[dt.datetime, dt.datetime]] = {}
    for pid, first, last, _n in ask(_SEEN):
        seen[pid] = (_naive(first), _naive(last))
    for pid, prev, ts, edge in ask(_GAPS):
        p, prev, ts = by_id[pid], _naive(prev), _naive(ts)
        n = max(int((ts - prev).total_seconds() // p.expect_s) - 1, 1)
        found.append(_Found(pid, "missing", prev, ts, n, edge=bool(edge)))
    if live:
        due = [p for p in points if p.gap_s]
        for p in due:
            if p.id in seen and (to - seen[p.id][1]).total_seconds() >= p.gap_s:
                last = seen[p.id][1]
                n = int((to - last).total_seconds() // p.expect_s)
                found.append(_Found(p.id, "missing", last, None, n))
        silent = [p for p in due if p.id not in seen]
        if silent:
            before = {
                pid: _naive(ts)
                for pid, ts in store.query(
                    _BEFORE, {"f": _text(floor), "a": _text(scan_from)}, _given(silent)
                )
            }
            for p in silent:
                last = before.get(p.id)
                start = last or scan_from
                found.append(
                    _Found(
                        p.id,
                        "missing",
                        start,
                        None,
                        int((to - start).total_seconds() // p.expect_s),
                        {} if last else {"never": True},
                        edge=last is None,
                    )
                )

    if any(p.flat_s for p in points):
        for pid, s, e, n, val in ask(_FLAT):
            s, e = _naive(s), _naive(e)
            going = live and pid in seen and e >= seen[pid][1]
            found.append(
                _Found(pid, "flatline", s, None if going else e, int(n), {"value": _num(val)})
            )
    if any(p.kind == "number" for p in points):
        runs: dict[str, list[_Found]] = {}
        for pid, s, e, n, low, high in sorted(ask(_RANGE), key=lambda r: (r[0], r[1])):
            p = by_id[pid]
            detail = {"min": _num(low), "max": _num(high), "low": p.low, "high": p.high}
            f = _Found(pid, "range", _naive(s), _naive(e), int(n), detail)
            last = runs.setdefault(pid, [])
            if last and f.start - last[-1].end <= _AGAIN:
                # a point that keeps going bad is one finding, not one a time
                was = last[-1]
                was.end, was.samples = f.end, was.samples + f.samples
                lows = [v for v in (was.detail["min"], detail["min"]) if v is not None]
                highs = [v for v in (was.detail["max"], detail["max"]) if v is not None]
                was.detail["min"] = min(lows) if lows else None
                was.detail["max"] = max(highs) if highs else None
            else:
                last.append(f)
        for pid, fs in runs.items():
            for f in fs:
                if f.detail["min"] is None and f.detail["max"] is None:
                    f.detail["unreadable"] = True
                # bad at the newest samples, or just before them: still going on
                if live and pid in seen and seen[pid][1] - f.end <= _AGAIN:
                    f.end = None
                found.append(f)
    if any(p.spike for p in points):
        for pid, s, e, v, was in ask(_SPIKE):
            s, e = _naive(s), _naive(e)
            found.append(
                _Found(
                    pid, "spike", s, e, 1 if s == e else 2, {"value": _num(v), "from": _num(was)}
                )
            )
    if any(p.counter for p in points):
        for pid, pts, ts, was, v, back, busy_step in ask(_COUNTER):
            at = _rollover(_num(was), _num(v), _num(busy_step) or 0.0) if back else None
            if at is not None:
                # the device's counter starting again: a faithful record
                rolls[pid] = at
                continue
            detail = {"from": _num(was), "to": _num(v), "how": "backwards" if back else "leap"}
            found.append(_Found(pid, "counter", _naive(pts), _naive(ts), 1, detail))
    if cur is not None:
        # the saved custom checks run with the five (`cur`: they are read from Plenum)
        from plenum.ops import quality_checks

        newest = {pid: last for pid, (_first, last) in seen.items()} if live else None
        found += quality_checks.detect(cur, store, points, scan_from, to, newest, since)
    return found, set(seen), rolls


# --- what is kept ---------------------------------------------------------------


def _overlaps(s: dt.datetime, e: dt.datetime | None, s2: dt.datetime, e2: dt.datetime | None):
    """Two ranges are one finding: they share time, or begin together."""
    far = dt.datetime.max
    return s == s2 or (s < (e2 or far) and s2 < (e or far))


def _merge(
    cur: psycopg.Cursor,
    building: str,
    points: list[_Point],
    found: list[_Found],
    scan_from: dt.datetime,
    live: bool,
    asked: bool,
    to: dt.datetime | None = None,
) -> tuple[int, int]:
    """Put a window's findings with what is already kept. Returns how many
    are new and how many were taken away."""
    by_id = {p.id: p for p in points}
    cur.execute(
        "select id::text, point_id::text, kind, started_at, ended_at, check_id::text "
        "from quality_finding f "
        "where point_id = any(%s::uuid[]) and (ended_at is null or ended_at >= %s) "
        # a corrected finding is settled: it is not found again, joined to or taken away
        "and not exists (select 1 from quality_correction c "
        "where c.finding_id = f.id and c.state <> 'undone')",
        (list(by_id), scan_from),
    )
    # a custom check's findings are its own: two checks may find the same range
    kept: dict[tuple[str, str, str | None], list[list]] = {}
    for fid, pid, kind, s, e, check in cur.fetchall():
        kept.setdefault((pid, kind, check), []).append([fid, s, e, False])
    # Written together at the end (0.45.3): one statement a finding was most
    # of a long catch-up's time. A row added and then joined to another, or
    # taken away, is only ever written as it ends up.
    adds: dict[str, list] = {}  # id -> the row to insert
    changes: dict[str, list] = {}  # id of a kept row -> [start, end, samples, detail]
    drops: list[str] = []  # kept rows that are now part of another
    new = 0
    for f in found:
        key = (f.point, f.kind, f.check)
        same = [k for k in kept.get(key, []) if _overlaps(f.start, f.end, k[1], k[2])]
        match = same[0] if same else None
        if len(same) > 1:
            # what was kept as several is one: the first stays, with the whole range
            extra = same[1:]
            match[1] = min(k[1] for k in same)
            match[2] = None if any(k[2] is None for k in same) else max(k[2] for k in same)
            for k in extra:
                if adds.pop(k[0], None) is None:
                    drops.append(k[0])
                changes.pop(k[0], None)
            kept[key] = [k for k in kept[key] if k not in extra]
        if match is None:
            if f.edge and not f.detail.get("never"):
                continue  # the rest of something Plenum never saw begin
            fid = str(uuid.uuid4())
            adds[fid] = [
                fid,
                building,
                f.point,
                by_id[f.point].device,
                f.kind,
                f.start,
                f.end,
                f.samples,
                dict(f.detail),
                f.check,
            ]
            kept.setdefault(key, []).append([fid, f.start, f.end, True])
            new += 1
            continue
        fid, s, e, _ = match
        start = min(s, f.start)
        if asked:
            # an older range looked at again says nothing about how it ended
            end = None if e is None else max(e, f.end or e)
        else:
            end = f.end if (f.end is None or e is None or f.end >= e) else e
        samples = f.samples
        if f.kind == "missing":
            # counted afresh from the whole gap, however much of it the window saw
            upto = end or (f.start + dt.timedelta(seconds=f.samples * by_id[f.point].expect_s))
            samples = max(int((upto - start).total_seconds() // by_id[f.point].expect_s) - 1, 1)
        match[1:] = [start, end, True]
        # as one update a finding did: the range as it is now, the most
        # samples, the details laid over what was there
        row = adds.get(fid)
        if row is not None:
            row[5], row[6], row[7] = start, end, max(row[7], samples)
            row[8] = {**row[8], **f.detail}
        elif fid in changes:
            was = changes[fid]
            changes[fid] = [start, end, max(was[2], samples), {**was[3], **f.detail}]
        else:
            changes[fid] = [start, end, samples, dict(f.detail)]
    if drops:
        cur.execute("delete from quality_finding where id = any(%s::uuid[])", (drops,))
    if changes:
        cur.executemany(
            "update quality_finding set started_at = %s, ended_at = %s, "
            "samples = greatest(samples, %s), detail = detail || %s, updated_at = now() "
            "where id = %s",
            [(a, b, n, Jsonb(d), fid) for fid, (a, b, n, d) in changes.items()],
        )
    if adds:
        cur.executemany(
            "insert into quality_finding (id, building_id, point_id, connection_id, kind, "
            "started_at, ended_at, samples, detail, check_id) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            [(*r[:8], Jsonb(r[8]), r[9]) for r in adds.values()],
        )
    gone = [
        k[0]
        for (_pid, kind, _check), rows in kept.items()
        if kind == "missing" and live
        for k in rows
        # wholly inside the window and not found again: its samples arrived late
        if not k[3] and k[1] > scan_from
    ]
    if gone:
        cur.execute("delete from quality_finding where id = any(%s::uuid[])", (gone,))
    if live:
        # Going on when last seen, and this window, which reaches the newest
        # samples, does not find it: it is over. A check finds what goes on
        # every run, so this is a rule that no longer makes it a finding.
        over = [
            k[0]
            for rows in kept.values()
            for k in rows
            if not k[3] and k[2] is None and k[0] not in gone
        ]
        if over:
            cur.execute(
                "update quality_finding set ended_at = greatest(started_at, "
                "least(updated_at at time zone 'utc', %s)), updated_at = now() "
                "where id = any(%s::uuid[])",
                (to, over),
            )
    return new, len(gone)


def _tally(
    cur: psycopg.Cursor,
    store: Store,
    building: str,
    points: list[_Point],
    after: dt.datetime,
    to: dt.datetime,
    floor: dt.datetime,
) -> None:
    """How many samples were due and arrived, for each day (UTC) that
    (after, to] touches. A day is counted whole, up to `to`."""
    due = [p for p in points if p.expect_s]
    if not due:
        return
    cur.execute(
        "select point_id::text, first_ts from quality_point where building_id = %s", (building,)
    )
    first = dict(cur.fetchall())
    fresh = [p for p in due if p.id not in first]
    if fresh:
        for pid, ts in store.query(_FIRST, {"f": _text(floor)}, _given(fresh)):
            first[pid] = _naive(ts)
            cur.execute(
                "insert into quality_point (point_id, building_id, first_ts) values (%s, %s, %s) "
                "on conflict (point_id) do nothing",
                (pid, building, first[pid]),
            )
    day0 = dt.datetime.combine(after.date(), dt.time())
    got: dict[tuple[str, dt.date], int] = {}
    for pid, day, n in store.query(_TALLY, {"a": _text(day0), "t": _text(to)}, _given(due)):
        got[(pid, day)] = int(n)
    rows = []
    day = day0
    while day < to:
        for p in due:
            if p.id not in first:
                continue
            start = max(day, first[p.id], floor)
            end = min(day + _DAY, to)
            expected = int((end - start).total_seconds() // p.due_every) if end > start else 0
            if expected > 0:
                received = min(got.get((p.id, day.date()), 0), expected)
                rows.append((p.id, day.date(), expected, received))
        day += _DAY
    cur.executemany(
        "insert into quality_point_day (point_id, day, expected, received) values (%s, %s, %s, %s) "
        "on conflict (point_id, day) do update set expected = excluded.expected, "
        "received = excluded.received",
        rows,
    )


def _rolls(cur: psycopg.Cursor, rolls: dict[str, float]) -> None:
    """Keep where a counter was seen to roll over."""
    for pid, at in rolls.items():
        cur.execute(
            "update quality_point set rolls_over_at = %s where point_id = %s "
            "and rolls_over_at is distinct from %s",
            (at, pid, at),
        )


# --- the run --------------------------------------------------------------------


@dataclass
class Checked:
    id: str
    name: str | None = None
    points: int = 0
    checked_through: dt.datetime | None = None  # UTC
    caught_up: bool = False
    found: int = 0  # findings this run added
    cleared: int = 0  # missing findings whose samples arrived late
    cleaned: int = 0  # findings Plenum cleaned itself, by the owner's rule (0.33.0)
    error: str | None = None
    pieces: int = 0  # pieces of time checked and committed this run (0.45.3)
    reached: bool = True  # False: the run's time was up before it; the next run takes it first


@dataclass
class RunResult(Result):
    action: str = "quality_run"
    busy: bool = False
    buildings: list[Checked] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and not any(b.error for b in self.buildings)


def _note(conn: psycopg.Connection, bid: str, error: str | None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "update quality_building set last_run_at = now(), last_error = %s "
            "where building_id = %s",
            (error, bid),
        )
    conn.commit()


def _check_building(
    conn: psycopg.Connection,
    store: Store,
    one: Checked,
    newest: dt.datetime,
    deadline: float,
    shared: _Shared | None = None,
) -> None:
    shared = shared or _shared(conn)
    with conn.cursor() as cur:
        points = _points(cur, one.id, shared=shared)
        one.points = len(points)
        cur.execute(
            "insert into quality_building (building_id, look_back_from) values (%s, %s) "
            "on conflict (building_id) do nothing",
            (one.id, newest - dt.timedelta(days=shared.look_back_days)),
        )
        cur.execute(
            "select look_back_from, checked_through from quality_building where building_id = %s",
            (one.id,),
        )
        floor, through = cur.fetchone()
    conn.commit()
    one.checked_through = through
    if not points:
        one.caught_up = True
        return
    at = through or floor
    overlap = _overlap(points, custom=shared.custom)
    while at < newest:
        if one.pieces and time.monotonic() > deadline:
            break  # what is done is committed: the next run goes on from here
        to = min(newest, at + _PIECE)
        live = to == newest
        scan_from = max(floor, at - overlap)
        with conn.cursor() as cur:
            found, _seen, rolls = _detect(store, points, scan_from, to, floor, live, cur, at)
            new, gone = _merge(cur, one.id, points, found, scan_from, live, asked=False, to=to)
            _tally(cur, store, one.id, points, at, to, floor)
            _rolls(cur, rolls)
            cur.execute(
                "update quality_building set checked_through = %s where building_id = %s",
                (to, one.id),
            )
        conn.commit()
        one.found += new
        one.cleared += gone
        one.pieces += 1
        one.checked_through = at = to
    one.caught_up = at >= newest


def _run_said(r: RunResult, _: dict) -> dict | None:
    if r.busy or not (r.buildings or r.problems):
        return None
    # a run that ended on its time worked: it is recorded, with what is left
    # (0.45.3), so Diagnostics does not say the checks have stopped while
    # they catch up
    behind = sum(1 for b in r.buildings if not b.caught_up and not b.error)
    return {
        "amount": sum(b.points for b in r.buildings),
        "unit": "points",
        "scope": f"{jobs.MORE_TO_DO}: {behind} of {len(r.buildings)} buildings not caught up"
        if behind
        else None,
        "error": jobs.first_error(r.problems, r.buildings),
    }


@jobs.timed("checks", _run_said)
def run(
    conn: psycopg.Connection,
    store: Store | None = None,
    budget_s: float = 120.0,
) -> RunResult:
    """Put the new samples of every streaming building through the checks.
    Run after the sender, by the same timer. A building met for the first
    time is looked at 30 days back (the setting), and one far behind catches
    up, in pieces of `_PIECE` that each commit, for about `budget_s` seconds
    a run: the next run goes on. Each building's share of the time is looked
    at between its pieces, and once the whole budget is spent no other
    building is started (0.45.3); the buildings checked longest ago go
    first, so none waits for ever. Safe to run twice at once: the second
    does nothing."""
    from plenum.ops import quality_auto, quality_fix

    result = RunResult()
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
                "select b.building_id::text, e.name, b.newest_sent from point_stream_building b "
                "join entity e on e.id = b.building_id "
                "left join quality_building q on q.building_id = b.building_id "
                "where b.streaming and b.newest_sent is not null "
                "order by q.last_run_at nulls first, e.name"
            )
            buildings = cur.fetchall()
        conn.rollback()
        if not buildings:
            return result
        if store is None:
            try:
                store = opened = core.open_store(conn, "quality")
            except StoreError as exc:
                result.problems.append(f"nothing was checked: {exc}")
                return result
        began = time.monotonic()
        deadline = began + budget_s / len(buildings)
        shared = _shared(conn)
        for bid, name, newest in buildings:
            one = Checked(id=bid, name=name)
            result.buildings.append(one)
            if len(result.buildings) > 1 and time.monotonic() > began + budget_s:
                # the run's time is up: this one is first next run (its
                # last_run_at is left as it was). The first always goes.
                one.reached = False
                continue
            try:
                _check_building(conn, store, one, newest, deadline, shared)
                # ranges excluded before exclusions were written to the store (0.20.3)
                quality_fix.apply_pending(conn, store, bid)
                # 0.33.0: what the owner's rule lets Plenum clean by itself
                one.cleaned = quality_auto.run_building(conn, store, bid).findings
            except StoreError as exc:
                conn.rollback()
                one.error = str(exc)
            _note(conn, bid, one.error)
            deadline += budget_s / len(buildings)
    finally:
        if opened is not None:
            opened.close()
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_unlock(%s)", (_LOCK,))
        conn.commit()
    return result


@dataclass
class RangeResult(Result):
    action: str = "check_range"
    target: Sample | None = None
    point: Sample | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    checked_through: dt.datetime | None = None  # how far this call got (UTC)
    more: bool = False  # the range is not finished: ask again from `checked_through`
    points: int = 0
    found: int = 0
    committed: bool = False  # false: a dry run, nothing was read from the store
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _as_utc(t: dt.datetime | str) -> dt.datetime:
    if isinstance(t, str):
        t = dt.datetime.fromisoformat(t.strip().replace("Z", "+00:00"))
    return _naive(t)


def check_range(
    conn: psycopg.Connection,
    building: str,
    start: dt.datetime | str,
    end: dt.datetime | str,
    point: str | None = None,
    store: Store | None = None,
    budget_s: float | None = 90.0,
    commit: bool = False,
) -> RangeResult:
    """Put an older range of a building's samples through the checks, because
    a person asked: Plenum by itself looks back only so far. `start` and
    `end` are times (UTC when they carry no zone); `point` keeps it to one
    point. Findings appear with the others. A long range is done a day at a
    time for about `budget_s` seconds (None: until it is done); `more` says
    to ask again from `checked_through`. A dry run (the default) says how
    many points and what range it would read, and reads nothing."""
    result = RangeResult()
    try:
        result.start, result.end = _as_utc(start), _as_utc(end)
    except ValueError:
        result.problems.append("start and end are times, such as 2026-03-01 or 2026-03-01T06:00")
        return result
    if result.end <= result.start:
        result.problems.append("the range ends before it starts")
        return result
    with conn.cursor() as cur:
        try:
            bid, name, curie = _resolve(cur, building, kinds=("location",))
            result.target = Sample(bid, name, curie)
            only = None
            if point:
                only, pname, pcurie = _resolve(cur, point, kinds=("point",))
                result.point = Sample(only, pname, pcurie)
        except (ValueError, Ambiguous) as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        points = _points(cur, bid, only)
    conn.rollback()
    result.points = len(points)
    if not points:
        result.problems.append(
            f"{name} has no point whose samples are in the store"
            if not point
            else "that point's samples are not in the store"
        )
        return result
    if not commit:
        return result
    result.committed = True
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "quality")
        except StoreError as exc:
            result.problems.append(str(exc))
            return result
    deadline = time.monotonic() + budget_s if budget_s else None
    at = result.start
    overlap = _overlap(points, conn)
    try:
        while at < result.end:
            to = min(result.end, at + _CHUNK)
            scan_from = at - overlap
            with conn.cursor() as cur:
                found, _, rolls = _detect(
                    store, points, scan_from, to, scan_from, live=False, cur=cur, since=at
                )
                # only what touches the range asked for
                found = [f for f in found if (f.end or to) > result.start]
                new, _gone = _merge(cur, bid, points, found, scan_from, live=False, asked=True)
                _rolls(cur, rolls)
            conn.commit()
            result.found += new
            result.checked_through = at = to
            if deadline and time.monotonic() > deadline:
                break
    except StoreError as exc:
        conn.rollback()
        result.problems.append(str(exc))
    finally:
        if opened is not None:
            opened.close()
    result.more = at < result.end
    return result


# --- what a person reads ---------------------------------------------------------


@dataclass
class Health:
    delivery: float | None = None  # percent of the samples due that arrived
    data: float | None = None  # percent of the samples that arrived with no finding
    colour: str = "none"  # green | yellow | red | none (nothing was due)
    expected: int = 0
    received: int = 0
    flagged: int = 0  # samples inside a finding
    days: int = HEALTH_DAYS


def _health(expected: int, received: int, flagged: float) -> Health:
    h = Health(expected=expected, received=received, flagged=int(round(flagged)))
    if expected <= 0:
        return h
    h.delivery = round(100.0 * received / expected, 1)
    h.data = round(100.0 * max(received - flagged, 0) / received, 1) if received else None
    worst = min(v for v in (h.delivery, h.data) if v is not None)
    h.colour = "green" if worst >= GREEN else "yellow" if worst >= YELLOW else "red"
    return h


@dataclass
class DeviceHealth:
    id: str | None  # the connection; None: points read from no device now
    label: str = ""
    building_id: str | None = None
    points: int = 0
    now: int = 0  # findings going on now
    health: Health = field(default_factory=Health)


@dataclass
class HealthResult(Result):
    days: int = HEALTH_DAYS
    green: float = GREEN
    yellow: float = YELLOW
    devices: list[DeviceHealth] = field(default_factory=list)


def _since(now: dt.datetime) -> dt.datetime:
    return now - dt.timedelta(days=HEALTH_DAYS)


def _device_health(
    cur: psycopg.Cursor, building: str | None, now: dt.datetime
) -> dict[str | None, DeviceHealth]:
    """Each device's two numbers over the last days, from what the runs
    counted. Keyed by connection id; None is points read from no device."""
    since = _since(now)
    where, args = ("where ps.building_id = %s", [building]) if building else ("", [])
    cur.execute(
        f"""
        select cp.connection_id::text, k.label, ps.building_id::text, count(*),
               coalesce(sum(d.expected), 0), coalesce(sum(d.received), 0)
        from point_stream ps
        join point p on p.id = ps.point_id
        left join connection_point cp on cp.id = p.connection_point_id
        left join connection k on k.id = cp.connection_id
        left join lateral (
            select sum(expected) as expected, sum(received) as received
            from quality_point_day q where q.point_id = ps.point_id and q.day >= %s
        ) d on true
        {where} {"and" if where else "where"} ps.removed_at is null
          and ps.row ->> 'origin' is distinct from 'generated'
        group by cp.connection_id, k.label, ps.building_id
        """,  # noqa: S608 - a constant condition
        [since.date(), *args],
    )
    out: dict[str | None, DeviceHealth] = {}
    tallies: dict[str | None, list[int]] = {}
    for device, label, bid, points, expected, received in cur.fetchall():
        d = out.setdefault(device, DeviceHealth(id=device, label=label or "No device"))
        d.building_id = bid
        d.points += points
        t = tallies.setdefault(device, [0, 0])
        t[0] += int(expected)
        t[1] += int(received)
    cur.execute(
        f"""
        select cp.connection_id::text, f.kind, f.started_at, f.ended_at, f.samples
        from quality_finding f
        join point_stream ps on ps.point_id = f.point_id and ps.removed_at is null
        left join point p on p.id = f.point_id
        left join connection_point cp on cp.id = p.connection_point_id
        {where} {"and" if where else "where"} (f.ended_at is null or f.ended_at >= %s)
          and f.outcome is distinct from 'dismiss'  -- a person said the reading is real
        """,  # noqa: S608 - a constant condition
        [*args, since],
    )
    flagged: dict[str | None, float] = {}
    for device, kind, s, e, samples in cur.fetchall():
        if device not in out:
            continue
        if e is None:
            out[device].now += 1
        if kind == "missing":
            continue  # a sample that did not arrive is delivery's, not data's
        whole = ((e or now) - s).total_seconds()
        inside = ((e or now) - max(s, since)).total_seconds()
        share = 1.0 if whole <= 0 else max(min(inside / whole, 1.0), 0.0)
        flagged[device] = flagged.get(device, 0.0) + samples * share
    for device, d in out.items():
        expected, received = tallies[device]
        d.health = _health(expected, received, min(flagged.get(device, 0.0), received))
    return out


def device_health(
    conn: psycopg.Connection, building: str | None = None, now: dt.datetime | None = None
) -> HealthResult:
    """Every device with points in the store, with its delivery and data
    over the last 7 days; one building's when `building` is given."""
    now = _naive(now or dt.datetime.now(dt.UTC))
    result = HealthResult()
    with conn.cursor() as cur:
        bid = None
        if building:
            bid, _, _ = _resolve(cur, building, kinds=("location",))
        got = _device_health(cur, bid, now)
    conn.rollback()
    result.devices = sorted(got.values(), key=lambda d: (d.id is None, d.label.lower()))
    return result


# how a finding was filled, in words (ops.quality_fix has the methods)
_METHOD_WORDS = {
    "manual": "Manual value",
    "hold": "Hold last good value",
    "line": "Straight line",
    "spread": "Counter spread",
    "typical": "Typical day",
    "similar": "From a similar point",
    "file": "From a file",
}


@dataclass
class Finding:
    id: str
    kind: str
    point_id: str
    point: str  # its name
    owner: str  # what the point belongs to
    unit: str | None
    started_at: dt.datetime  # UTC
    ended_at: dt.datetime | None
    samples: int
    words: str
    detail: dict[str, Any] = field(default_factory=dict)
    area: str = "mechanical"  # utility: the point is a meter's
    outcome: str | None = None  # source | fill | exclude | dismiss; None: nobody has said
    outcome_words: str = ""
    decided_by: str | None = None
    decided_at: dt.datetime | None = None
    note: str | None = None
    correction: str | None = None  # the correction in the store, to undo it by
    batch: str | None = None  # it was filled together with others: undo them all by this
    method: str | None = None  # how it was filled, in words
    critical: bool = False  # a critical point's: never cleaned by Plenum itself, listed first
    by_rule: bool = False  # Plenum cleaned it itself, by the owner's rule


def _one_outcome(outcomes: list[str | None]) -> str | None:
    """What a line of several findings was decided as: theirs when they all
    say the same, `mixed` when they do not, None when nobody has said."""
    said = set(outcomes)
    return outcomes[0] if len(said) == 1 else "mixed"


@dataclass
class Group:
    """Findings of one check on one device over the same time: one line."""

    kind: str
    kind_words: str
    started_at: dt.datetime
    ended_at: dt.datetime | None
    points: int = 0
    words: str = ""
    findings: list[Finding] = field(default_factory=list)
    area: str = "mechanical"
    outcome: str | None = None  # the findings' when they agree; `mixed` when not
    critical: bool = False  # one of its points is critical
    by_rule: bool = False  # Plenum cleaned every one of them itself
    batch: str | None = None  # they were all filled together: one undo, by this


@dataclass
class Outage:
    """Devices of one node that went quiet together: one finding, not one a
    point. What stopped is upstream of them (the node, its network)."""

    node: str
    started_at: dt.datetime
    ended_at: dt.datetime | None
    devices: int = 0
    points: int = 0
    words: str = ""
    labels: list[str] = field(default_factory=list)  # the devices, by name
    ids: list[str] = field(default_factory=list)  # the findings it stands for: decide them together
    outcome: str | None = None  # theirs when they agree; `mixed` when not
    critical: int = 0  # of its points, critical ones: never filled with the rest
    batch: str | None = None  # they were all filled together: one undo, by this


@dataclass
class DeviceFindings:
    id: str | None
    label: str
    health: Health = field(default_factory=Health)
    points: int = 0
    now: int = 0
    groups: list[Group] = field(default_factory=list)


@dataclass
class FindingsResult(Result):
    target: Sample | None = None
    streaming: bool = False
    look_back_from: dt.datetime | None = None
    checked_through: dt.datetime | None = None
    last_error: str | None = None
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    total: int = 0  # findings that match; devices that stopped together count once
    now: int = 0  # of them, going on now
    utility: int = 0  # of them, on a meter's points
    mechanical: int = 0  # and on everything else's
    undecided: int = 0  # of them, nobody has said what happens to it
    critical: int = 0  # of them, on a critical point
    by_rule: int = 0  # of them, cleaned by Plenum itself
    shown: str = "todo"  # which findings were asked for (see `findings`)
    truncated: bool = False  # more matched than are listed: those going on now come first
    listed: int = 0
    outages: list[Outage] = field(default_factory=list)
    devices: list[DeviceFindings] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _g(v: Any) -> str:
    return "?" if v is None else f"{v:,.6g}"


def _span(seconds: float) -> str:
    if seconds < 90:
        return f"{int(round(seconds))} s"
    if seconds < 5400:
        return f"{int(round(seconds / 60))} min"
    if seconds < 172800:
        return f"{seconds / 3600:.1f} h".replace(".0 h", " h")
    return f"{seconds / 86400:.1f} days".replace(".0 days", " days")


def _words(kind: str, unit: str | None, samples: int, detail: dict, seconds: float) -> str:
    u = f" {unit}" if unit else ""
    if kind == "missing":
        if detail.get("never"):
            return "no sample has arrived"
        return f"{samples:,} sample{'' if samples == 1 else 's'} did not arrive"
    if kind == "flatline":
        return f"read exactly {_g(detail.get('value'))}{u} for {_span(seconds)}"
    if kind == "range":
        if detail.get("unreadable"):
            return f"{samples:,} sample{'' if samples == 1 else 's'} not a number"
        low, high = detail.get("low"), detail.get("high")
        if high is not None and (detail.get("max") or 0) > high:
            return f"read {_g(detail.get('max'))}{u}, above {_g(high)}"
        if low is not None and detail.get("min") is not None and detail["min"] < low:
            return f"read {_g(detail.get('min'))}{u}, below {_g(low)}"
        return f"{samples:,} sample{'' if samples == 1 else 's'} not a usable number"
    if kind == "custom":
        low, high = detail.get("min"), detail.get("max")
        read = f"read {_g(low)}{u}" if low == high else f"read {_g(low)} to {_g(high)}{u}"
        if detail.get("method"):
            # a check that learns: the hours it flagged, against what was usual
            usual = (detail.get("usual_low"), detail.get("usual_high"))
            where = "" if None in usual else f" where {_g(usual[0])} to {_g(usual[1])} is usual"
            name = detail.get("name") or "a check since removed"
            return f"{name}: {read}{where}, over {_span(seconds)}"
        over = f"{samples:,} samples over {_span(seconds)}" if samples > 1 else "one sample"
        return f"{detail.get('name') or 'a check since removed'}: {read}, {over}"
    if kind == "spike":
        return f"jumped from {_g(detail.get('from'))} to {_g(detail.get('value'))}{u} and back"
    if detail.get("how") == "backwards":
        return f"ran backwards, {_g(detail.get('from'))} to {_g(detail.get('to'))}{u}"
    return f"leapt from {_g(detail.get('from'))} to {_g(detail.get('to'))}{u}"


def _one_batch(batches: list[str | None]) -> str | None:
    """The batch a line's findings were all filled in, or None."""
    return batches[0] if batches and batches[0] and len(set(batches)) == 1 else None


def _outages(
    rows: list[tuple],
    health: dict,
    labels: dict[str, str],
    now: dt.datetime,
    crit: set[str] | frozenset[str] = frozenset(),
) -> tuple[list[Outage], set[str]]:
    """Missing findings that are one event: devices of one node that went
    quiet, and came back, within minutes of each other. Returns them and the
    ids of the findings they stand for."""
    missing = sorted(
        (r for r in rows if r[1] == "missing" and r[10] and r[12]),
        key=lambda r: (r[12], r[7] is None, r[6]),
    )
    clusters: list[list[tuple]] = []
    for r in missing:
        first = clusters[-1][0] if clusters else None
        if (
            first is not None
            and first[12] == r[12]
            and (first[7] is None) == (r[7] is None)
            and r[6] - first[6] <= _TOGETHER
            and (r[7] is None or abs(r[7] - first[7]) <= _TOGETHER)
        ):
            clusters[-1].append(r)
        else:
            clusters.append([r])
    out, folded = [], set()
    for c in clusters:
        devs = {r[10] for r in c}
        if len(devs) < OUTAGE_DEVICES:
            continue
        s = min(r[6] for r in c)
        e = None if c[0][7] is None else max(r[7] for r in c)
        names = sorted(
            (health[d].label if d in health else labels.get(d, "")) or "a device" for d in devs
        )
        took = _span(((e or now) - s).total_seconds())
        out.append(
            Outage(
                node=c[0][12],
                started_at=s,
                ended_at=e,
                devices=len(devs),
                points=len({r[2] for r in c}),
                words=f"{len(devs)} devices went quiet together: no samples for {took}"
                + (", still missing" if e is None else ""),
                labels=names,
                ids=[r[0] for r in c],
                outcome=_one_outcome([r[13] for r in c]),
                critical=len({r[2] for r in c if r[2] in crit}),
                batch=_one_batch([r[20] for r in c]) if len(c[0]) > 20 else None,
            )
        )
        folded.update(r[0] for r in c)
    out.sort(key=lambda o: (o.ended_at is not None, -o.started_at.timestamp()))
    return out, folded


def events(cur: psycopg.Cursor, ids: list[str]) -> dict[str, tuple[str, str]]:
    """Which event each of these findings is part of, as the list shows
    them: (`outage`, a key) for devices of one node that went quiet
    together, (`event`, a key) for one line of one device (the same check
    over the same minutes). Thousands of findings are often a handful of
    events, and a count that says so is the one a person can act on."""
    cur.execute(
        """
        select f.id::text, f.kind, f.point_id::text, null, null, null, f.started_at,
               f.ended_at, null, f.detail, coalesce(cp.connection_id, f.connection_id)::text,
               null, n.label, f.outcome
        from quality_finding f
        left join point p on p.id = f.point_id
        left join connection_point cp on cp.id = p.connection_point_id
        left join connection k on k.id = coalesce(cp.connection_id, f.connection_id)
        left join acquisition_node n on n.id = k.node_id
        where f.id = any(%s::uuid[])
        """,
        (ids,),
    )
    rows = cur.fetchall()
    out: dict[str, tuple[str, str]] = {}
    outages, _ = _outages(rows, {}, {}, _naive(dt.datetime.now(dt.UTC)))
    for o in outages:
        for fid in o.ids:
            out[fid] = ("outage", f"{o.node}|{o.started_at.isoformat()}")
    for r in rows:
        if r[0] not in out:
            s, e = r[6], r[7]
            key = (r[10], r[1], (r[9] or {}).get("check"), s.replace(second=0, microsecond=0))
            out[r[0]] = (
                "event",
                "|".join(map(str, (*key, e and e.replace(second=0, microsecond=0)))),
            )
    return out


def findings(
    conn: psycopg.Connection,
    building: str,
    kind: str | None = None,
    state: str | None = None,
    since: dt.datetime | str | None = None,
    until: dt.datetime | str | None = None,
    device: str | None = None,
    point: str | None = None,
    limit: int = 2000,
    now: dt.datetime | None = None,
    area: str | None = None,
    outcome: str | None = None,
) -> FindingsResult:
    """A building's findings, grouped by device and then by what happened
    together: a controller that dropped for two minutes is one line, not one
    a point. `kind` is one of the checks; `state` is `now` (still going on)
    or `over`; `since` and `until` bound when it happened (the last 7 days
    when neither is given). Each device carries its health.

    `area` is `utility` (a meter's points) or `mechanical` (everything
    else's); every finding and line says which it is. Three or more devices
    of one node that went quiet together are one `Outage`, not a line each.
    Findings going on now come first, so `limit` never cuts them off before
    the ones that are over.

    `outcome` says which findings: `todo` (the default) is what still wants
    a person, the ones nobody has decided and the ones to be fixed at the
    source that are still going on; `open` is the undecided alone; `source`,
    `fill`, `exclude` or `dismiss` is the ones decided so; `cleaned` is the
    filled and the excluded together (what changed samples in the store);
    `auto` is what Plenum cleaned itself by the owner's rule; `all` is
    everything. A finding on a critical point says so, and such lines come
    first on their device."""
    result = FindingsResult()
    now = _naive(now or dt.datetime.now(dt.UTC))
    if kind and kind not in KINDS:
        result.problems.append(f"no check named {kind!r}: there is {', '.join(KINDS)}")
    if state and state not in ("now", "over"):
        result.problems.append("state is now or over")
    if area and area not in AREAS:
        result.problems.append("area is utility or mechanical")
    result.shown = outcome or "todo"
    if result.shown not in _SHOWN:
        result.problems.append(f"outcome is one of {', '.join(_SHOWN)}")
    try:
        result.since = _as_utc(since) if since else _since(now)
        result.until = _as_utc(until) if until else None
    except ValueError:
        result.problems.append("since and until are times, such as 2026-03-01")
    if result.problems:
        return result
    with conn.cursor() as cur:
        try:
            bid, name, curie = _resolve(cur, building, kinds=("location",))
        except (ValueError, Ambiguous) as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        result.target = Sample(bid, name, curie)
        cur.execute(
            "select b.streaming, q.look_back_from, q.checked_through, q.last_error "
            "from point_stream_building b left join quality_building q "
            "on q.building_id = b.building_id where b.building_id = %s",
            (bid,),
        )
        row = cur.fetchone()
        if row:
            result.streaming, result.look_back_from = bool(row[0]), row[1]
            result.checked_through, result.last_error = row[2], row[3]
        health = _device_health(cur, bid, now)
        cur.execute(
            """
            select f.id::text, f.kind, f.point_id::text, ps.row ->> 'point_name',
                   ps.row ->> 'owner_name', ps.row ->> 'unit', f.started_at, f.ended_at,
                   f.samples, f.detail, coalesce(cp.connection_id, f.connection_id)::text,
                   ps.row ->> 'owner_kind', n.label,
                   f.outcome, f.decided_by, f.decided_at, f.note, c.id::text, c.method,
                   coalesce(c.auto is not null, false), c.batch::text
            from quality_finding f
            left join lateral (select id, method, auto, batch from quality_correction
                               where finding_id = f.id and state = 'done'
                               order by made_at desc limit 1) c on true
            left join point_stream ps on ps.point_id = f.point_id
            left join point p on p.id = f.point_id
            left join connection_point cp on cp.id = p.connection_point_id
            left join connection k on k.id = coalesce(cp.connection_id, f.connection_id)
            left join acquisition_node n on n.id = k.node_id
            where f.building_id = %(b)s
              and (%(kind)s::text is null or f.kind = %(kind)s)
              and (%(state)s::text is null or (f.ended_at is null) = (%(state)s = 'now'))
              and coalesce(f.ended_at, 'infinity') >= %(since)s
              and (%(until)s::timestamp is null or f.started_at <= %(until)s)
              and (%(point)s::text is null or f.point_id::text = %(point)s)
              and (%(area)s::text is null
                   or (coalesce(ps.row ->> 'owner_kind', '') = 'meter') = (%(area)s = 'utility'))
              and case %(shown)s
                    when 'all' then true
                    when 'open' then f.outcome is null
                    when 'cleaned' then f.outcome in ('fill', 'exclude')
                    when 'auto' then f.outcome = 'fill' and c.auto is not null
                    when 'todo' then f.outcome is null
                                     or (f.outcome = 'source' and f.ended_at is null)
                    else f.outcome = %(shown)s
                  end
              -- what waits for a person leaves out equipment out of service (0.45.0):
              -- it no longer asks for anything; `all` still lists it
              and (%(shown)s::text not in ('todo', 'open')
                   or not exists (select 1 from equipment q
                                  where q.id = p.equipment_id and not q.in_service))
            order by (f.ended_at is null) desc, f.started_at desc, f.id
            """,
            {
                "b": bid,
                "kind": kind,
                "state": state,
                "since": result.since,
                "until": result.until,
                "point": point,
                "area": area,
                "shown": result.shown,
            },
        )
        rows = cur.fetchall()
        labels: dict[str, str] = {}
        ids = {r[10] for r in rows if r[10] and r[10] not in health}
        if ids:
            cur.execute(
                "select id::text, label from connection where id = any(%s::uuid[])", (list(ids),)
            )
            labels = dict(cur.fetchall())
        from plenum.ops import quality_auto

        crit = quality_auto.critical_points(cur, bid) if rows else set()
    conn.rollback()
    if device:
        rows = [r for r in rows if r[10] == device]
    else:
        result.outages, folded = _outages(rows, health, labels, now, crit)
        rows = [r for r in rows if r[0] not in folded]
        result.total = len(result.outages)
        result.now = sum(o.ended_at is None for o in result.outages)
        result.undecided = sum(o.outcome is None for o in result.outages)
    devices: dict[str | None, DeviceFindings] = {}
    groups: dict[tuple, Group] = {}
    for row in rows:
        fid, fkind, pid, pname, owner, unit, s, e, samples, detail, dev, okind, _node = row[:13]
        said, said_by, said_at, note, fix, how, ruled, batch = row[13:]
        farea = "utility" if okind == "meter" else "mechanical"
        result.total += 1
        result.now += e is None
        result.undecided += said is None
        result.critical += pid in crit
        result.by_rule += ruled
        if farea == "utility":
            result.utility += 1
        else:
            result.mechanical += 1
        if result.listed >= limit:
            result.truncated = True
            continue
        result.listed += 1
        if dev not in devices:
            h = health.get(dev)
            devices[dev] = DeviceFindings(
                id=dev,
                label=(h.label if h else labels.get(dev or "")) or "No device",
                health=h.health if h else Health(),
                points=h.points if h else 0,
                now=h.now if h else 0,
            )
        seconds = ((e or now) - s).total_seconds()
        f = Finding(
            id=fid,
            kind=fkind,
            point_id=pid,
            point=pname or "a removed point",
            owner=owner or "",
            unit=unit,
            started_at=s,
            ended_at=e,
            samples=samples,
            words=_words(fkind, unit, samples, detail, seconds),
            detail=detail,
            area=farea,
            outcome=said,
            outcome_words=OUTCOME_WORDS.get(said, ""),
            decided_by=said_by,
            decided_at=said_at,
            note=note,
            correction=fix,
            batch=batch,
            method=_METHOD_WORDS.get(how),
            critical=pid in crit,
            by_rule=ruled,
        )
        # what happened together: the same check, begun and ended in the same
        # minutes, and decided the same way
        key = (
            dev,
            farea,
            fkind,
            detail.get("check"),
            said,
            s.replace(second=0, microsecond=0),
            e and e.replace(second=0, microsecond=0),
        )
        g = groups.get(key)
        if g is None:
            named = detail.get("name") if fkind == "custom" else None
            g = groups[key] = Group(fkind, named or KIND_WORDS[fkind], s, e, area=farea)
            devices[dev].groups.append(g)
        g.findings.append(f)
        g.points = len({x.point_id for x in g.findings})
        g.started_at = min(g.started_at, s)
    for g in groups.values():
        took = _span(((g.ended_at or now) - g.started_at).total_seconds())
        if g.kind == "missing":
            what = "no samples for " + took + (", still missing" if g.ended_at is None else "")
        elif len(g.findings) == 1:
            what = g.findings[0].words
        else:
            what = f"over {took}" + (", still so" if g.ended_at is None else "")
        g.words = what
        g.outcome = _one_outcome([f.outcome for f in g.findings])
        g.critical = any(f.critical for f in g.findings)
        g.by_rule = all(f.by_rule for f in g.findings)
        g.batch = _one_batch([f.batch for f in g.findings])
    for d in devices.values():
        d.groups.sort(key=lambda g: not g.critical)  # stable: critical first, then as found
    result.devices = sorted(
        devices.values(),
        key=lambda d: (
            -sum(g.critical for g in d.groups),
            -sum(g.ended_at is None for g in d.groups),
            d.label.lower(),
        ),
    )
    return result


# --- what a person decides -------------------------------------------------------


@dataclass
class BuildingWaiting:
    """One building's line in the list of every building (0.38.1)."""

    id: str
    name: str
    site: str | None = None  # the site it is on, when it is on one
    streaming: bool = False
    checked_through: dt.datetime | None = None
    last_error: str | None = None
    waiting: int = 0  # what the building's own list opens on, counted the same way
    now: int = 0  # of them, still going on
    critical: int = 0  # of them, on a critical point (an outage with one counts once)
    outages: int = 0  # of them, devices of one node that went quiet together


@dataclass
class WaitingResult(Result):
    since: dt.datetime | None = None
    waiting: int = 0  # every building's together
    critical: int = 0
    with_some: int = 0  # buildings with something waiting
    buildings: list[BuildingWaiting] = field(default_factory=list)


def _worst_first(b: BuildingWaiting) -> tuple:
    """Buildings with something on a critical point, then by how much waits."""
    return (b.critical == 0, -b.waiting, (b.site or "").lower(), b.name.lower())


def waiting(conn: psycopg.Connection, now: dt.datetime | None = None) -> WaitingResult:
    """Every building whose samples are checked, with how much is waiting
    for a person in each: the same count its own list opens on (`findings`
    with nothing asked for: the last 7 days, what nobody has decided and
    what is to be fixed at the source and still going on, devices that went
    quiet together counted once). The worst come first: those with something
    on a critical point, then by how much is waiting. A building that never
    streamed has no samples to check and is not listed."""
    result = WaitingResult()
    now = _naive(now or dt.datetime.now(dt.UTC))
    result.since = _since(now)
    with conn.cursor() as cur:
        cur.execute(
            """
            select b.building_id::text, e.name, s.name, b.streaming, q.checked_through,
                   q.last_error
            from point_stream_building b
            join entity e on e.id = b.building_id
            left join location l on l.id = b.building_id
            left join entity s on s.id = l.parent_id
            left join quality_building q on q.building_id = b.building_id
            """
        )
        lines = {
            bid: BuildingWaiting(bid, name, site, bool(on), through, error)
            for bid, name, site, on, through, error in cur.fetchall()
        }
        # the columns `_outages` reads, in the places `findings` has them
        cur.execute(
            """
            select f.id::text, f.kind, f.point_id::text, null, null, null, f.started_at,
                   f.ended_at, f.samples, null,
                   coalesce(cp.connection_id, f.connection_id)::text, null, n.label,
                   f.outcome, f.building_id::text
            from quality_finding f
            left join point p on p.id = f.point_id
            left join connection_point cp on cp.id = p.connection_point_id
            left join connection k on k.id = coalesce(cp.connection_id, f.connection_id)
            left join acquisition_node n on n.id = k.node_id
            where coalesce(f.ended_at, 'infinity') >= %s
              and (f.outcome is null or (f.outcome = 'source' and f.ended_at is null))
              and not exists (select 1 from equipment q
                              where q.id = p.equipment_id and not q.in_service)
            """,
            (result.since,),
        )
        by: dict[str, list[tuple]] = {}
        for row in cur.fetchall():
            if row[14] in lines:
                by.setdefault(row[14], []).append(row)
        crit: set[str] = set()
        if by:
            from plenum.ops import quality_auto

            crit = quality_auto.critical_points(cur)
    conn.rollback()
    for bid, rows in by.items():
        one = lines[bid]
        outages, folded = _outages(rows, {}, {}, now, crit)
        rest = [r for r in rows if r[0] not in folded]
        one.outages = len(outages)
        one.waiting = len(outages) + len(rest)
        one.now = sum(o.ended_at is None for o in outages) + sum(r[7] is None for r in rest)
        one.critical = sum(o.critical > 0 for o in outages) + sum(r[2] in crit for r in rest)
    result.buildings = sorted(lines.values(), key=_worst_first)
    result.waiting = sum(b.waiting for b in result.buildings)
    result.critical = sum(b.critical for b in result.buildings)
    result.with_some = sum(b.waiting > 0 for b in result.buildings)
    return result


@dataclass
class DecideResult(Result):
    action: str = "decide_data_quality"
    outcome: str | None = None  # None: put back to undecided
    outcome_words: str = ""
    decided: int = 0  # findings it was said of
    samples: int = 0  # samples changed in the store (an exclusion, or one undone)
    rules: list[str] = field(default_factory=list)  # checks turned off for a point, in words
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def decide(
    conn: psycopg.Connection,
    ids: list[str],
    outcome: str | None,
    note: str | None = None,
    again: bool = False,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> DecideResult:
    """Say what happens to findings; always a person's call, never Plenum's.

    `outcome` is `source` (fix at the source: the finding stays listed while
    it goes on and closes when the data comes back good), `exclude` (the
    data is wrong and is not to be estimated: its samples in the store lose
    their value and are marked excluded, what was measured is kept, and it
    can be undone; for a finding that is over, and not a missing one, which
    has no samples), `dismiss` (not a problem: the reading is real), or
    `open` to take a decision back, which also undoes a fill or an
    exclusion in the store. A fill is made with `ops.quality_fix.fill`.
    `ids` are findings' ids; an outage is decided by giving all of its
    `ids`. With `dismiss`, `again=True` also turns that check off for each
    finding's point, as a sensitivity rule, so it is not raised again. Dry
    run unless `commit`."""
    from plenum.ops import quality_fix

    result = DecideResult()
    said = None if outcome in (None, "", "open") else outcome
    if said == "fill":
        result.problems.append("a fill is made by choosing a way to fill, not here")
    elif said is not None and said not in DECIDABLE:
        result.problems.append(f"outcome is one of {', '.join(DECIDABLE)}, or open")
    if again and said != "dismiss":
        result.problems.append("again goes with dismiss: do not raise it again for this point")
    try:
        wanted = sorted({str(uuid.UUID(str(i))) for i in ids or []})
    except ValueError:
        wanted = []
        result.problems.append("ids are findings' ids, as data_quality gives them")
    if not wanted and not result.problems:
        result.problems.append("say which findings: their ids")
    if result.problems:
        return result
    result.outcome, result.outcome_words = said, OUTCOME_WORDS.get(said, "Undecided")
    with conn.cursor() as cur:
        cur.execute(
            "select f.id::text, f.kind, f.point_id::text, ps.point_id is not null, "
            "exists (select 1 from quality_correction c where c.finding_id = f.id "
            "and c.state <> 'undone') "
            "from quality_finding f left join point_stream ps on ps.point_id = f.point_id "
            "where f.id = any(%s::uuid[])",
            (wanted,),
        )
        rows = cur.fetchall()
    conn.rollback()
    if len(rows) < len(wanted):
        n = len(wanted) - len(rows)
        result.problems.append(
            f"{n} of these findings {'is' if n == 1 else 'are'} not there (a missing "
            "finding goes when its samples arrive late): list them again"
        )
    if again and any(kind == "custom" for _, kind, _, _, _ in rows):
        result.problems.append(
            "a custom check is not turned off a point at a time: change its group or its "
            "condition, or remove it"
        )
    corrected = [fid for fid, _, _, _, fixed in rows if fixed]
    if said is not None and corrected:
        n = len(corrected)
        result.problems.append(
            f"{n} of these findings {'has' if n == 1 else 'have'} a fill or an exclusion in "
            "the store: undo it first"
        )
    if result.problems:
        return result
    if said == "exclude" or (said is None and corrected):
        opened = None
        if store is None:
            try:
                store = opened = core.open_store(conn, "quality")
            except StoreError as exc:
                result.problems.append(str(exc))
                return result
        try:
            if said == "exclude":
                # the store is changed a finding at a time: each is its own correction
                for fid in wanted:
                    one = quality_fix.exclude(conn, fid, note, by, commit, store)
                    result.problems.extend(one.problems)
                    result.decided += one.ok
                    result.samples += one.samples if one.ok else 0
                result.committed = commit and result.decided > 0
                if result.decided:
                    result.note = (
                        f"{result.samples:,} sample{'' if result.samples == 1 else 's'} "
                        f"{'marked' if commit else 'would be marked'} excluded in the store, "
                        "with no value. What was measured is kept, and it can be undone."
                    )
                return result
            if commit:
                one = quality_fix.undo(conn, finding_ids=corrected, by=by, commit=True, store=store)
                result.problems.extend(one.problems)
                result.samples += one.samples
                if result.problems:
                    return result
            result.note = (
                f"{len(corrected)} correction{'' if len(corrected) == 1 else 's'} "
                f"{'undone' if commit else 'would be undone'} in the store: the measured "
                "samples go back."
            )
        finally:
            if opened is not None:
                opened.close()
    with conn.cursor() as cur:
        cur.execute(
            "update quality_finding set outcome = %s, decided_by = %s, decided_at = %s, "
            "note = %s where id = any(%s::uuid[])",
            (
                said,
                by if said else None,
                dt.datetime.now(dt.UTC) if said else None,
                (note or "").strip() or None if said else None,
                wanted,
            ),
        )
        result.decided = cur.rowcount
        if again:
            for kind, pid in sorted({(kind, pid) for _, kind, pid, there, _ in rows if there}):
                cur.execute(
                    "insert into quality_rule (kind, target, point_id, off, set_by) "
                    "values (%s, 'point', %s, true, %s) "
                    "on conflict (kind, target, coalesce(class_curie, ''), "
                    "coalesce(value_kind, ''), coalesce(point_id::text, ''), "
                    "coalesce(unit, '')) do update set off = true, low = null, high = null, "
                    "size = null, hours = null, zero_ok = null, intervals = null, "
                    "set_by = excluded.set_by, set_at = now()",
                    (kind, pid, by),
                )
                cur.execute(
                    "select coalesce(row ->> 'owner_name', '') || ' ' || "
                    "coalesce(row ->> 'point_name', '') from point_stream where point_id = %s",
                    (pid,),
                )
                result.rules.append(f"{KIND_WORDS[kind]} off for {cur.fetchone()[0].strip()}")
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


@dataclass
class SeriesResult(Result):
    point: Sample | None = None
    kind: str = "number"
    unit: str | None = None
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    bucket_s: int = (
        0  # 0: every sample; else each value is this many seconds, as low, high and mean
    )
    samples: int = 0  # samples in the range
    expect_s: int = 0
    # a counter seen to roll over here: a step back to zero there is not a fault
    rolls_over_at: float | None = None
    # [time (UTC, ISO), value, low, high]; a bool is 0 or 1; low and high only when bucketed
    values: list[list[Any]] = field(default_factory=list)
    # ranges a person corrected: [first, last (UTC, ISO), "estimated" or "excluded"]
    corrected: list[list[Any]] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


_VALUE = "if(isNull(val_num), toFloat64OrNull(toString(toUInt8(val_bool))), val_num)"
_POINT_ROWS = (
    f"FROM {{db}}.point_data WHERE point_id = {{p:UUID}} AND ts > {_T % 'a'} AND ts <= {_T % 't'}"
)


def series(
    conn: psycopg.Connection,
    point: str,
    start: dt.datetime | str,
    end: dt.datetime | str,
    store: Store | None = None,
) -> SeriesResult:
    """One point's samples from the store over a range, for a graph, with the
    findings against it there. A long range comes as one value an interval
    (its mean, lowest and highest), so a spike still shows."""
    result = SeriesResult()
    try:
        result.start, result.end = _as_utc(start), _as_utc(end)
    except ValueError:
        result.problems.append("start and end are times")
        return result
    with conn.cursor() as cur:
        cur.execute(
            "select point_id::text, row from point_stream where point_id::text = %s", (point,)
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            result.problems.append("that point has no samples in the store")
            return result
        pid, pub = row
        result.point = Sample(pid, pub.get("point_name") or "", pub.get("class_id"))
        result.kind, result.unit = pub.get("kind") or "number", pub.get("unit")
        result.expect_s = int(pub.get("sample_interval_s") or pub.get("heartbeat_s") or 0)
        cur.execute("select rolls_over_at from quality_point where point_id = %s", (pid,))
        result.rolls_over_at = (cur.fetchone() or (None,))[0]
        cur.execute(
            "select f.id::text, kind, started_at, ended_at, f.samples, detail, f.outcome, "
            "decided_by, decided_at, note, c.id::text, c.method from quality_finding f "
            "left join lateral (select id, method from quality_correction "
            "where finding_id = f.id and state = 'done' order by made_at desc limit 1) c on true "
            "where f.point_id = %s and started_at <= %s "
            "and coalesce(ended_at, 'infinity') >= %s order by started_at",
            (pid, result.end, result.start),
        )
        rows = cur.fetchall()
        cur.execute(
            "select first_ts, last_ts, outcome from quality_correction where point_id = %s "
            "and state = 'done' and first_ts <= %s and last_ts >= %s order by first_ts",
            (pid, result.end, result.start),
        )
        result.corrected = [
            [a.isoformat(), b.isoformat(), "estimated" if o == "fill" else "excluded"]
            for a, b, o in cur.fetchall()
        ]
        now = _naive(dt.datetime.now(dt.UTC))
        for row in rows:
            fid, kind, s, e, samples, detail, said, said_by, said_at, note, fix, how = row
            words = _words(kind, result.unit, samples, detail, ((e or now) - s).total_seconds())
            result.findings.append(
                Finding(
                    fid,
                    kind,
                    pid,
                    result.point.name,
                    pub.get("owner_name") or "",
                    result.unit,
                    s,
                    e,
                    samples,
                    words,
                    detail,
                    outcome=said,
                    outcome_words=OUTCOME_WORDS.get(said, ""),
                    decided_by=said_by,
                    decided_at=said_at,
                    note=note,
                    correction=fix,
                    method=_METHOD_WORDS.get(how),
                )
            )
    conn.rollback()
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "quality")
        except StoreError as exc:
            result.problems.append(str(exc))
            return result
    args = {"p": pid, "a": _text(result.start), "t": _text(result.end)}
    try:
        result.samples = int(store.query("SELECT count() " + _POINT_ROWS, args)[0][0])  # noqa: S608
        if result.samples <= _SERIES_ROWS:
            got = store.query(
                f"SELECT ts, {_VALUE} " + _POINT_ROWS + " ORDER BY ts",  # noqa: S608 - constants
                args,
            )
            result.values = [[_naive(t).isoformat(), _num(v), None, None] for t, v in got]
        else:
            span = (result.end - result.start).total_seconds()
            result.bucket_s = max(int(span // (_SERIES_ROWS // 2)), 1)
            got = store.query(
                f"SELECT toStartOfInterval(ts, INTERVAL {result.bucket_s} second) AS b, "  # noqa: S608
                f"avg({_VALUE}), min({_VALUE}), max({_VALUE}) "
                + _POINT_ROWS
                + " GROUP BY b ORDER BY b",
                args,
            )
            result.values = [
                [_naive(t).isoformat(), _num(v), _num(lo), _num(hi)] for t, v, lo, hi in got
            ]
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if opened is not None:
            opened.close()
    return result
