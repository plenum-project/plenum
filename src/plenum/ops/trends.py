"""Trends (0.22.0): points over time, read from the analytics store.

docs/trends.md is the design. This is a viewer's read and nothing else:
one select of `point_data` for all the points asked for, grouped in the
store when an interval is asked for. Nothing is written, in Postgres or in
the store, and nothing is kept between reads.

**A value.** With an interval, a number point gives the mean of its samples
in each interval, with the lowest and highest beside it (a spike still
shows on a long range); an on/off point gives its last sample. Without one
(`interval="samples"`) every sample comes as it is stored.

**Marks.** A sample a person filled is `estimated`; one excluded has no
value and is `excluded`. An interval holding any such sample carries the
mark, so a reader of the chart or the table knows it is not all measured.

**A day** starts at midnight in the time zone asked for (the browser's):
Plenum keeps no time zone for a building.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
import zoneinfo
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops.quality import _T, _VALUE, OUTCOME_WORDS, _as_utc, _naive, _num, _text, _words
from plenum.ops.results import Result
from plenum.publish.clickhouse import Store, StoreError

MAX_POINTS = 24  # in one view
MAX_SAMPLES = 20_000  # in one view of every sample
AUTO_VALUES = 1_500  # Auto: about this many values a point at most
MAX_VALUES = 12_000  # a point, with an interval asked for by name
INTERVALS = (60, 300, 900, 3600, 86400)
SAMPLES = "samples"
_ZONE = re.compile(r"^[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+){0,2}$")


@dataclass
class TrendFinding:
    id: str
    kind: str
    started_at: dt.datetime
    ended_at: dt.datetime | None  # None: still going on
    words: str
    outcome: str | None = None
    outcome_words: str = ""


@dataclass
class TrendPoint:
    id: str
    name: str = ""
    owner: str = ""
    owner_kind: str = ""
    building: str = ""
    class_label: str = ""
    unit: str | None = None
    kind: str = "number"
    virtual: bool = False
    samples: int = 0  # samples of it in the range
    # [time (UTC, ISO), value, lowest, highest, mark]; lowest and highest only
    # with an interval; mark: None, "estimated" or "excluded"
    values: list[list[Any]] = field(default_factory=list)
    findings: list[TrendFinding] = field(default_factory=list)
    problem: str | None = None  # why it has nothing to show


@dataclass
class TrendResult(Result):
    start: dt.datetime | None = None
    end: dt.datetime | None = None
    interval_s: int = 0  # 0: every sample
    interval: str = "auto"  # as asked
    time_zone: str = "UTC"
    points: list[TrendPoint] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class TrendPointsResult(Result):
    """What the picker needs beside the model's lists: the meters' points,
    and which points have samples in the store at all."""

    meter_points: list[dict[str, Any]] = field(default_factory=list)
    stored: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def auto_interval(seconds: float) -> int:
    """The shortest interval that keeps a range under AUTO_VALUES values."""
    for s in INTERVALS:
        if seconds / s <= AUTO_VALUES:
            return s
    return INTERVALS[-1]


def _interval(asked: str | int | None, seconds: float) -> int:
    """Seconds of the interval asked for; 0 for every sample. ValueError
    says what can be asked."""
    if asked in (None, "", "auto"):
        return auto_interval(seconds)
    if asked == SAMPLES:
        return 0
    try:
        s = int(asked)
    except (TypeError, ValueError):
        s = -1
    if s not in INTERVALS:
        raise ValueError(
            "interval is auto, samples, or a number of seconds: " + ", ".join(map(str, INTERVALS))
        )
    if seconds / s > MAX_VALUES:
        raise ValueError(
            "that interval gives too many values over this range: "
            "choose a longer interval or a shorter range"
        )
    return s


def _zone(name: str | None) -> str:
    if not name or name == "UTC":
        return "UTC"
    if not _ZONE.match(name):
        raise ValueError(f"{name} is not a time zone")
    try:
        zoneinfo.ZoneInfo(name)
    except (zoneinfo.ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"{name} is not a time zone") from exc
    return name


def _ids(points: list[str]) -> str:
    """Point ids as a list the store reads: each is checked to be a uuid."""
    return ", ".join(f"toUUID('{uuid.UUID(p)}')" for p in points)


def trend(
    conn: psycopg.Connection,
    points: list[str],
    start: dt.datetime | str,
    end: dt.datetime | str,
    interval: str | int | None = "auto",
    time_zone: str | None = None,
    store: Store | None = None,
) -> TrendResult:
    """Points over a range, from the analytics store, for charts or a table.

    - `points`: point ids, at most 24.
    - `interval`: "auto" (the shortest that keeps the view readable), a
      number of seconds (60, 300, 900, 3600, 86400), or "samples" for every
      sample as stored (refused over 20,000 samples).
    - `time_zone`: where a day starts (an IANA name); UTC when not given.

    Each point comes with its values, the marks on them (estimated,
    excluded) and the data quality findings against it in the range. Times
    are UTC."""
    result = TrendResult(interval=str(interval or "auto"))
    try:
        result.start, result.end = _as_utc(start), _as_utc(end)
    except (ValueError, AttributeError):
        result.problems.append("start and end are times")
        return result
    if result.end <= result.start:
        result.problems.append("the range ends before it starts")
        return result
    try:
        points = list(dict.fromkeys(str(uuid.UUID(str(p))) for p in points))
    except ValueError:
        result.problems.append("points are named by their ids")
        return result
    if not points:
        result.problems.append("name at least one point")
        return result
    if len(points) > MAX_POINTS:
        result.problems.append(f"at most {MAX_POINTS} points in one view")
        return result
    seconds = (result.end - result.start).total_seconds()
    try:
        result.interval_s = _interval(interval, seconds)
        result.time_zone = _zone(time_zone)
    except ValueError as exc:
        result.problems.append(str(exc))
        return result

    by_id: dict[str, TrendPoint] = {}
    now = _naive(dt.datetime.now(dt.UTC))
    with conn.cursor() as cur:
        cur.execute(
            "select point_id::text, row from point_stream where point_id = any(%s::uuid[])",
            (points,),
        )
        known = dict(cur.fetchall())
        cur.execute(
            "select e.id::text, e.name from entity e where e.id = any(%s::uuid[])", (points,)
        )
        names = dict(cur.fetchall())
        for pid in points:
            pub = known.get(pid)
            if pub is None:
                p = TrendPoint(pid, names.get(pid, ""))
                p.problem = (
                    "it has no samples in the analytics store: its building's point data "
                    "is not published yet"
                    if pid in names
                    else "there is no such point"
                )
            else:
                p = TrendPoint(
                    pid,
                    pub.get("point_name") or names.get(pid, ""),
                    pub.get("owner_name") or "",
                    pub.get("owner_kind") or "",
                    pub.get("building_name") or "",
                    pub.get("class_label") or "",
                    pub.get("unit"),
                    pub.get("kind") or "number",
                    pub.get("origin") == "generated",
                )
                if p.kind not in ("number", "bool"):
                    p.problem = "its values are text: Trends draws numbers and on/off"
            by_id[pid] = p
            result.points.append(p)
        cur.execute(
            "select id::text, point_id::text, kind, started_at, ended_at, samples, detail, "
            "outcome from quality_finding where point_id = any(%s::uuid[]) "
            "and started_at <= %s and coalesce(ended_at, 'infinity') >= %s order by started_at",
            (points, result.end, result.start),
        )
        for fid, pid, kind, s, e, samples, detail, said in cur.fetchall():
            p = by_id[pid]
            words = _words(kind, p.unit, samples, detail, ((e or now) - s).total_seconds())
            p.findings.append(
                TrendFinding(fid, kind, s, e, words, said, OUTCOME_WORDS.get(said, ""))
            )
    conn.rollback()

    drawn = [p for p in result.points if p.problem is None]
    if not drawn:
        return result
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "trends")
        except StoreError as exc:
            result.problems.append(str(exc))
            return result
    rows = (
        f"FROM {{db}}.point_data WHERE point_id IN ({_ids([p.id for p in drawn])}) "
        f"AND ts > {_T % 'a'} AND ts <= {_T % 't'}"
    )
    args = {"a": _text(result.start), "t": _text(result.end)}
    try:
        counts = store.query(
            f"SELECT toString(point_id), count() {rows} GROUP BY point_id",  # noqa: S608
            args,
        )
        for pid, n in counts:
            by_id[pid].samples = int(n)
        if result.interval_s == 0:
            total = sum(p.samples for p in drawn)
            if total > MAX_SAMPLES:
                result.problems.append(
                    f"{total:,} samples in this range: every sample is shown up to "
                    f"{MAX_SAMPLES:,}. Choose an interval or a shorter range."
                )
                return result
            got = store.query(
                f"SELECT toString(point_id), ts, {_VALUE}, quality {rows} "  # noqa: S608
                "ORDER BY point_id, ts, sent_at",
                args,
            )
            for pid, ts, v, mark in got:
                by_id[pid].values.append([_naive(ts).isoformat(), _num(v), None, None, mark])
        else:
            # a day starts where the person looking is; shorter intervals
            # fall the same in every zone that is whole hours from UTC
            step = (
                f"toTimeZone(toStartOfDay(toTimeZone(ts, '{result.time_zone}')), 'UTC')"
                if result.interval_s == 86400
                else f"toStartOfInterval(ts, INTERVAL {result.interval_s} second)"
            )
            got = store.query(
                f"SELECT toString(point_id), {step} AS b, avg({_VALUE}), min({_VALUE}), "  # noqa: S608
                f"max({_VALUE}), argMax({_VALUE}, ts), countIf(quality = 'estimated'), "
                f"countIf(quality = 'excluded') {rows} GROUP BY point_id, b ORDER BY point_id, b",
                args,
            )
            for pid, b, mean, lo, hi, last, estimated, excluded in got:
                p = by_id[pid]
                mark = "excluded" if excluded else "estimated" if estimated else None
                value = _num(last) if p.kind == "bool" else _num(mean)
                p.values.append([_naive(b).isoformat(), value, _num(lo), _num(hi), mark])
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if opened is not None:
            opened.close()
    return result


def trend_points(conn: psycopg.Connection, under: str | None = None) -> TrendPointsResult:
    """For the Trends picker: the points of the meters (the Utilities list;
    the Mechanical lists carry their own), and the ids of every point with
    samples in the store."""
    from plenum.ops.utilities import utilities

    result = TrendPointsResult()
    try:
        meters = [m.id for m in utilities(conn, under=under).meters]
    except ValueError as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    with conn.cursor() as cur:
        cur.execute(
            """
            select e.id::text, e.name, b.curie,
                   coalesce(b.label, replace(b.local_name, '_', ' ')),
                   p.equipment_id::text, cp.name, c.label, p.unit
            from point p
            join entity e on e.id = p.id
            join brick_class b on b.iri = e.brick_class
            left join connection_point cp on cp.id = p.connection_point_id
            left join connection c on c.id = cp.connection_id
            where e.origin <> 'operator-removed' and p.equipment_id = any(%s::uuid[])
            order by e.name
            """,
            (meters,),
        )
        result.meter_points = [
            {
                "id": pid,
                "name": name,
                "curie": curie,
                "label": label,
                "owner": owner,
                "owner_kind": "equipment",
                "source_name": source,
                "connection": device,
                "unit": unit,
                "located_in": None,
            }
            for pid, name, curie, label, owner, source, device, unit in cur.fetchall()
        ]
        cur.execute("select point_id::text from point_stream where removed_at is null")
        result.stored = [r[0] for r in cur.fetchall()]
    conn.rollback()
    return result
