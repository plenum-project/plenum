"""Made-up values for the sample building (0.40.0, docs/demo.md):
`plenum demo values`.

The sample building has points and no node behind them, so Trends, Data
quality and the point data on Publish had nothing to show. This writes
values for its thirty points where a node's historian would have: a week
back the first time, and from where it stopped up to now each time after.
From there they are ordinary samples: sent to the analytics store by the
same job, put through the same checks, cleaned the same way.

Nothing here is measured. The values come from a small model of an air
handler and its boxes on a working-day schedule, the same every time for
the same minute, and a few faults are planted in them on purpose so that
Data quality has something to find. Plenum says so wherever it shows them:
`simulated()` is what the web app's notice reads.

It writes only for the sample building's own devices, and only when the
sample building is what this Plenum holds.
"""

from __future__ import annotations

import datetime as dt
import math
import zlib
from dataclasses import dataclass, field

import psycopg

from plenum.ops import demo as sample
from plenum.ops import sync
from plenum.ops.results import Result
from plenum.ops.settings import get_setting, set_setting

FROM = "demo.values_from"  # the first minute written, UTC; set once
THROUGH = "demo.values_through"  # the last minute written, UTC
DAYS = 7  # how far back the first run goes
BY = "plenum demo values"
_MINUTE = dt.timedelta(minutes=1)
_HOUR = dt.timedelta(hours=1)
# The building's own clock, for its working day. It is made up too: eight
# hours behind UTC, all year.
_LOCAL = dt.timedelta(hours=-8)

# What is planted, each on a working day so that it shows against values that
# move: (device, point or None for every point of the device, days after
# the first day, the hour it begins by the building's clock, hours, kind,
# in words). The sizes are ones the checks find as they come installed.
_FAULTS = (
    ("VAV_101", "ZN-T", 1, 10, 3, "gap", "VAV-101's zone temperature stops arriving for 3 hours"),
    (
        "AHU_1",
        "RA-T",
        2,
        8,
        26,
        "flat",
        "AHU-1's return air temperature sticks at one value for 26 hours",
    ),
    ("AHU_1", "SA-T", 3, 11, 2 / 60, "spike", "AHU-1's supply air temperature jumps for 2 minutes"),
    ("VAV_202", None, 3, 14, 1.5, "gap", "every point of VAV-202 stops arriving for 90 minutes"),
    (
        "AHU_1",
        "OA-T",
        4,
        9,
        0.5,
        "wild",
        "AHU-1's outside air temperature reads -196.6 for half an hour",
    ),
)

_WIKI_NOTE = """## The values are simulated

`plenum demo values` writes made-up values for this building's points: a
week of history and one value a minute. They come from a small model of an
air handler on a working-day schedule, not from any device. A few faults
are planted in them on purpose, so that Data quality has something to find
and you have something to clean:

{faults}
"""


@dataclass
class Simulated(Result):
    action: str = "demo-values"
    committed: bool = False
    points: int = 0
    samples: int = 0
    first: dt.datetime | None = None  # the first minute this run writes (UTC)
    last: dt.datetime | None = None
    started: bool = False  # this run is the first: it sets where the values begin
    faults: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def simulated(conn: psycopg.Connection) -> bool:
    """Whether this Plenum holds made-up values (the web app's notice)."""
    return bool(get_setting(conn, FROM))


def _clamp(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else x


def _noise(name: str, minute: int) -> float:
    """-1 to 1, the same every time for the same point and minute."""
    return zlib.crc32(f"{name}:{minute}".encode()) / 2147483647.5 - 1.0


def _minute(ts: dt.datetime) -> int:
    return int((ts - dt.datetime(2020, 1, 1)).total_seconds() // 60)


def _running(local: dt.datetime, shift_h: float = 0.0) -> float:
    """0 to 1: how far into its working day the building is. Weekdays, on at
    6:30 and off at 18:00, half an hour each way."""
    if local.weekday() >= 5:
        return 0.0
    h = local.hour + local.minute / 60 - shift_h
    return _clamp((h - 6.5) / 0.5) * _clamp((18.5 - h) / 0.5)


def _air_handler(ts: dt.datetime) -> dict[str, float]:
    local, m = ts + _LOCAL, _minute(ts)
    h = local.hour + local.minute / 60
    day = m / 1440
    run = _running(local)
    on = run > 0.05

    def n(name: str) -> float:
        return _noise(f"AHU_1/{name}", m)

    outside = 58 + 11 * math.sin(2 * math.pi * (h - 9) / 24) + 4 * math.sin(2 * math.pi * day / 5.3)
    outside += 0.3 * n("OA-T")
    back = 72.5 + math.sin(2 * math.pi * (h - 15) / 24) + 1.5 * (1 - run) + 0.15 * n("RA-T")
    damper = (20 + 40 * _clamp((70 - outside) / 15)) * run if on else 0.0
    mixed = back - (back - outside) * damper / 100 + 0.2 * n("MA-T")
    load = _clamp((outside - 45) / 35)
    speed = (45 + 35 * load) * run + 1.0 * n("SF-SPD") if on else 0.0
    supply = 55 + 0.5 * math.sin(m / 17) + 0.3 * n("SA-T") if on else back - 3 + 0.2 * n("SA-T")
    return {
        "SA-T": round(supply, 1),
        "RA-T": round(back, 1),
        "MA-T": round(mixed if on else back - 0.5, 1),
        "OA-T": round(outside, 1),
        "SA-T-SP": 55.0,
        "SA-P": round(0.35 + speed / 100 + 0.02 * n("SA-P"), 2) if on else 0.0,
        "SF-SPD": round(max(speed, 0.0), 1),
        "SF-STS": 1 if on else 0,
        "CHW-VLV": round(_clamp((mixed - 55) / 22) * 100 + 1.5 * n("CHW-VLV"), 1) if on else 0.0,
        "OA-DMPR": round(damper, 1),
    }


def _box(device: str, k: int, ts: dt.datetime) -> dict[str, float]:
    local, m = ts + _LOCAL, _minute(ts)
    h = local.hour + local.minute / 60
    air = _running(local) > 0.05
    here = _running(local, shift_h=0.5 + 0.15 * k)  # people come in after the fan starts
    occupied = here > 0.5

    def n(name: str) -> float:
        return _noise(f"{device}/{name}", m)

    setpoint = 72.0 if occupied else 76.0
    load = 0.45 + 0.35 * math.sin(2 * math.pi * (h - 9 - 0.4 * k) / 24)
    zone = 72 + 0.7 * math.sin(2 * math.pi * (h - 14 + k) / 24) + 2.5 * (1 - here)
    zone += 0.15 * n("ZN-T")
    damper = (25 + 55 * _clamp(load) * here) + 1.5 * n("DMPR-POS") if air else 0.0
    damper = min(max(damper, 0.0), 100.0)
    flow = damper / 100 * (700 + 60 * k) * (0.97 + 0.03 * n("SA-FLOW")) if air else 0.0
    return {
        "ZN-T": round(zone, 1),
        "ZN-T-SP": setpoint,
        "SA-FLOW": round(flow),
        "DMPR-POS": round(damper, 1),
        "OCC": 1 if occupied else 0,
    }


def _begins(start: dt.datetime, days: int, hour: int) -> dt.datetime:
    """When a planted fault begins, in UTC: `days` after the first day at
    `hour` by the building's clock, moved on to Monday from a weekend."""
    day = (start + _LOCAL).date() + dt.timedelta(days=days)
    while day.weekday() >= 5:
        day += dt.timedelta(days=1)
    return dt.datetime.combine(day, dt.time(hour)) - _LOCAL


def _devices() -> dict[str, int]:
    return {"AHU_1": 0} | {box.replace("-", "_"): k for k, box in enumerate(sample._BOXES, start=1)}


def values(ts: dt.datetime, start: dt.datetime) -> dict[str, float]:
    """Every point's value at one minute, by topic, with the planted faults
    in: a point that is not there has stopped arriving. `start` is the first
    minute of the values, which the faults are counted from."""
    out: dict[str, float] = {}
    for device, k in _devices().items():
        got = _air_handler(ts) if k == 0 else _box(device, k, ts)
        for name, value in got.items():
            out[f"demo/{device}/{name}"] = value
    for device, name, days, hour, hours, kind, _ in _FAULTS:
        begin = _begins(start, days, hour)
        if not begin <= ts < begin + hours * _HOUR:
            continue
        if name is None:
            topics = [t for t in out if t.startswith(f"demo/{device}/")]
        else:
            topics = [f"demo/{device}/{name}"]
        for topic in topics:
            if kind == "gap":
                out.pop(topic, None)
            elif kind == "flat":
                k = _devices()[device]
                stuck = _air_handler(begin) if k == 0 else _box(device, k, begin)
                out[topic] = stuck[topic.rsplit("/", 1)[1]]
            elif kind == "spike":
                out[topic] = round(out[topic] + 45, 1)
            elif kind == "wild":
                out[topic] = -196.6
    return out


def _is_sample(conn: psycopg.Connection) -> str | None:
    """None when this Plenum holds the sample building and its devices; else why not."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select count(*) from connection c
            join acquisition_node n on n.id = c.node_id
            join connection_point cp on cp.connection_id = c.id
            join point p on p.connection_point_id = cp.id
            where n.code = %s and p.topic like 'demo/%%'
            """,
            (sample.NODE,),
        )
        points = cur.fetchone()[0]
    conn.rollback()
    if not points:
        return (
            "the sample building is not here. Made-up values go only to its points: "
            "build it first with `plenum demo --commit`, in an empty Plenum."
        )
    return None


def _wiki_text() -> str:
    faults = "\n".join(f"- {said}." for *_, said in _FAULTS)
    head, _, _ = sample._WIKI.partition("## What is not")
    naming = sample._WIKI[sample._WIKI.index("## Naming") :]
    return head + _WIKI_NOTE.format(faults=faults) + "\n" + naming


def simulate(
    conn: psycopg.Connection,
    commit: bool = False,
    now: dt.datetime | None = None,
    days: int = DAYS,
) -> Simulated:
    """Write the sample building's values up to now. A dry run unless
    `commit`. The first run goes `days` back; a later one goes on from the
    last minute written, so it is safe to run every minute."""
    from plenum import ops

    r = Simulated(faults=[said for *_, said in _FAULTS])
    why = _is_sample(conn)
    if why:
        r.problems.append(why)
        return r
    if not 1 <= days <= 30:
        r.problems.append("the days of history is a number from 1 to 30")
        return r
    now = (now or dt.datetime.now(dt.UTC).replace(tzinfo=None)).replace(second=0, microsecond=0)
    began, through = get_setting(conn, FROM), get_setting(conn, THROUGH)
    r.started = not began
    start = dt.datetime.fromisoformat(began) if began else now - days * 24 * _HOUR
    first = dt.datetime.fromisoformat(through) + _MINUTE if through else start
    r.points = len(values(start, start))
    r.first, r.last = (first, now) if first <= now else (None, None)
    if first > now:
        r.notes.append("The values are up to date: nothing to write.")
        return r
    if not commit:
        r.samples = int((now - first) / _MINUTE + 1) * r.points
        r.notes.append("About that many; the planted faults leave a few out.")
        return r
    if r.started:
        set_setting(conn, FROM, start.isoformat())
        sample.classify(conn, by=BY)  # a sample built before 0.40.0 has plain points
        try:
            ops.set_wiki(conn, sample.BUILDING, _wiki_text(), by=BY, commit=True)
        except (ValueError, LookupError):
            conn.rollback()  # the page is a courtesy; the values do not wait on it
    ts = first
    while ts <= now:
        stop = min(ts + 6 * _HOUR, now + _MINUTE)
        rows: dict[tuple[str, dt.datetime], str] = {}
        while ts < stop:
            for topic, value in values(ts, start).items():
                rows[(topic, ts)] = repr(value) if isinstance(value, float) else str(value)
            ts += _MINUTE
        with conn.cursor() as cur:
            sync.store_samples(cur, rows)
        conn.commit()
        set_setting(conn, THROUGH, (ts - _MINUTE).isoformat())
        r.samples += len(rows)
    r.committed = True
    r.notes.append(
        "They reach Trends and Data quality once the building's point data is streaming "
        "and `plenum publish stream` has run (docs/demo.md)."
    )
    return r
