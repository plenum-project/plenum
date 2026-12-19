"""History import: a building's past samples, copied into point data
(0.29.0, migration 0068; docs/publish.md, History import).

A building that starts streaming has its samples from that day on. The
years before are in whatever held them: another historian, a file. This
brings them in, once, without their passing through Postgres or the web
service: at a large owner's volume they have to move at the speed of the
store.

    a sender                the store                       the store
    (a file, or anything    history_landing            ->   point_data
    that can insert)   ->   source id, time, value          point id, time, value

- **The landing table** (`design.HISTORY_LANDING`) is the one table of the
  store that something other than Plenum writes to. A row is an id in the
  system it came from, a time and a value. Plenum makes the table; `load`
  here is the first sender, a file read on the Plenum host.
- **The copy** runs inside the store, one building and one month at a time.
  A landing row is copied when a published point of the building claims its
  source id: the point's historian id, as it was last published. It is
  written under the point's id with `source = historian`. A month that
  fails is run again alone.

The rules (docs/publish.md has the reasons):

- only a point that is published, and only under the historian id that was
  published with it;
- no overlap: for each point the copy stops at that point's first sample
  of its own (any row in `point_data` whose source is not `historian`);
- one point, one unit: a number held in another unit is converted, or the
  point is left out and the result says why;
- safe to repeat: a row already in `point_data` is not written again, so
  copying a month twice, or after more of it arrived, adds only what is
  missing. Nothing is ever replaced by a copy;
- a point whose source id meant something else before a date takes its
  history only from that date (`set_history_start`);
- imported samples carry no status flags.

A wrong match is the mistake that matters: it puts another point's history
under a point. `remove_history` takes a point's imported samples out again,
so the historian id can be put right and the copy run again.

Not done here, and said in the docs: data quality checks are not run again
over an imported range, and rows no point claims stay in the landing table
until someone removes them in the store. A virtual point reading a point is
worked out again over each month that the copy added samples to (0.45.2).
"""

from __future__ import annotations

import csv
import datetime as dt
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.ops import adjust
from plenum.ops import publish as core
from plenum.ops.edit import Ambiguous, _resolve
from plenum.ops.results import Result, Sample
from plenum.ops.units import resolve as resolve_unit
from plenum.publish import design
from plenum.publish.clickhouse import Given, Store, StoreError

_LOCK = 0x706C6E68  # one copy, clear or removal at a time (pg advisory lock; "plnh")
LOAD_BATCH = 100_000  # rows of a file sent to the store at a time
SLICE_ROWS = 5_000_000  # about how many landing rows one statement of a copy reads
SHOWN = 50  # how many of a list a result carries; the count is always the whole
FAR = dt.datetime(2200, 1, 1)  # noqa: DTZ001  "no end" (UTC, as the store keeps it)
EPOCH = dt.datetime(1970, 1, 1)  # noqa: DTZ001  "from the first sample"
_T = "toDateTime64({%s:String}, 3, 'UTC')"
_COLS = ", ".join(design.POINT_DATA.column_names)

# Which landing rows a copy takes: see `_COPY`. `%(map)s` is the list of which id
# feeds which point: the store's table for a copy, a table sent along for a count.
_TAKES = (
    "FROM {db}.history_landing AS l FINAL "  # noqa: S608 - constants; values are parameters
    "INNER JOIN %(map)s AS m ON m.source_id = l.source_id "
    f"WHERE l.ts >= {_T % 'a'} AND l.ts < {_T % 't'} "
    "AND l.ts >= m.from_ts AND l.ts < m.until_ts AND m.source_id != '' "
    "AND multiIf(m.kind = 'number', l.val_num IS NOT NULL, "
    "m.kind = 'bool', l.val_bool IS NOT NULL OR l.val_num IS NOT NULL, "
    "m.kind = 'string', l.val_str IS NOT NULL, "
    "l.val_num IS NOT NULL OR l.val_str IS NOT NULL) "
    "AND (m.point_id, l.ts) NOT IN (SELECT point_id, ts FROM {db}.point_data "
    f"WHERE ts >= {_T % 'a'} AND ts < {_T % 't'} "
    "AND point_id IN (SELECT point_id FROM %(map)s) "
    "AND (source = 'historian' OR quality IS NOT NULL))"
)
# The copy of one stretch of time. `l` is a landing row, `m` the point that
# claims it. The value goes to the column the point's kind reads; a row with
# no value of that kind is not copied. The last condition is what makes a
# repeat safe: a time the point already has is left as it is.
_COPY = (
    f"INSERT INTO {{db}}.point_data ({_COLS}) "  # noqa: S608 - constants; values are parameters
    "SELECT m.point_id, l.ts, "
    "multiIf(m.kind = 'number', l.val_num * m.mul + m.add, m.kind = 'enum', l.val_num, NULL), "
    "if(m.kind = 'bool', if(l.val_bool IS NOT NULL, l.val_bool, "
    "CAST(l.val_num != 0 AS Nullable(Bool))), NULL), "
    "if(m.kind = 'string' OR (m.kind = 'enum' AND l.val_num IS NULL), l.val_str, NULL), "
    f"NULL, NULL, NULL, NULL, NULL, 'historian', {_T % 's'} " + _TAKES % {"map": "{db}.history_map"}
)
# What a copy would add, by month, without writing anything: the same rows
# the copy takes, counted. The map is sent along with the query (`hm`), so a
# dry run leaves the store's own map as it is (0.41.0).
_WOULD = (
    "SELECT toYYYYMM(l.ts) AS k, count() "  # noqa: S608 - constants
    + _TAKES % {"map": "hm"}
    + " GROUP BY k"
)
_COPIED = (
    "SELECT count() FROM {db}.point_data "  # noqa: S608 - constants
    f"WHERE ts >= {_T % 'a'} AND ts < {_T % 't'} AND sent_at = {_T % 's'} "
    "AND point_id IN (SELECT point_id FROM {db}.history_map)"
)
# Copied samples at or after a point's first sample of its own, in a stretch of
# time: there should be none. A copy made by a release before 0.41.1 on a host
# not kept in UTC stopped late by the host's offset and left some; the copy of
# a month now takes them out (`_trim`). `%(map)s` as in `_TAKES`.
_OVER = (
    "FROM {db}.point_data AS d INNER JOIN %(map)s AS m ON m.point_id = d.point_id "  # noqa: S608
    f"WHERE d.source = 'historian' AND d.ts >= {_T % 'a'} AND d.ts < {_T % 't'} "
    "AND d.ts >= m.until_ts AND m.source_id != ''"
)
_OVER_COUNT = "SELECT count() " + _OVER
_TRIM = (
    "DELETE FROM {db}.point_data "  # noqa: S608 - constants; values are parameters
    f"WHERE source = 'historian' AND ts >= {_T % 'a'} AND ts < {_T % 't'} "
    "AND (point_id, ts) IN (SELECT d.point_id, d.ts " + _OVER % {"map": "{db}.history_map"} + ")"
)
# What of a set of source ids (`p`) is in the landing table, by month ...
_MONTHS = (
    "SELECT toYYYYMM(ts) AS m, count(), max(loaded_at) FROM {db}.history_landing "  # noqa: S608
    "WHERE source_id IN (SELECT source_id FROM p) GROUP BY m ORDER BY m"
)
# ... and by id, with every unit it is held in
_SOURCES = (
    "SELECT source_id, groupUniqArrayIf(toString(unit), unit IS NOT NULL) "  # noqa: S608
    "FROM {db}.history_landing WHERE source_id IN (SELECT source_id FROM p) GROUP BY source_id"
)
# A point's first sample of its own: where its imported history stops
_FIRST_OWN = (
    "SELECT toString(point_id), min(ts) FROM {db}.point_data "  # noqa: S608 - constants
    "WHERE point_id IN (SELECT point_id FROM p) AND source != 'historian' GROUP BY point_id"
)
_UNCLAIMED = (
    "SELECT source_id, count(), min(ts), max(ts) FROM {db}.history_landing "  # noqa: S608
    "%s GROUP BY source_id ORDER BY count() DESC, source_id LIMIT {n:UInt32}"
)
_UNCLAIMED_ALL = "SELECT uniqExact(source_id), count() FROM {db}.history_landing %s"  # noqa: S608 - constants
_NOT_CLAIMED = "WHERE source_id NOT IN (SELECT source_id FROM p)"


def _text(t: dt.datetime) -> str:
    if t.tzinfo is not None:
        t = t.astimezone(dt.UTC).replace(tzinfo=None)
    return t.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _naive(t: dt.datetime) -> dt.datetime:
    return t.astimezone(dt.UTC).replace(tzinfo=None) if t.tzinfo else t


def _now_ms() -> dt.datetime:
    """Now, UTC with no zone, to the millisecond: as the store keeps a time."""
    t = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    return t.replace(microsecond=t.microsecond // 1000 * 1000)


def _month_of(key: int) -> dt.date:
    return dt.date(key // 100, key % 100, 1)


def _next_month(d: dt.date) -> dt.date:
    return dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)


def _start(d: dt.date) -> dt.datetime:
    return dt.datetime(d.year, d.month, d.day)  # noqa: DTZ001  UTC, as the store keeps it


def parse_month(text: str) -> dt.date:
    """'2025-03' -> the first of that month. Raises ValueError otherwise."""
    try:
        y, m = text.strip().split("-")[:2]
        return dt.date(int(y), int(m), 1)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"{text!r} is not a month: write it as 2025-03") from exc


# --- the building's points, as published ------------------------------------------


@dataclass
class _Point:
    id: str
    name: str
    kind: str
    unit: str | None
    source_id: str | None  # its historian id, as last published
    from_ts: dt.datetime = EPOCH


@dataclass
class _Building:
    id: str
    name: str
    curie: str
    started: bool
    points: list[_Point]

    @property
    def claimed(self) -> list[_Point]:
        return [p for p in self.points if p.source_id]


def _building(cur: psycopg.Cursor, building: str) -> _Building:
    """Raises ValueError (or Ambiguous) with what to say when it is not one."""
    bid, name, curie = _resolve(cur, building, kinds=("location",))
    cur.execute("select 1 from point_stream_building where building_id = %s", (bid,))
    started = cur.fetchone() is not None
    cur.execute(
        "select ps.point_id::text, ps.row ->> 'point_name', ps.row ->> 'kind', "
        "ps.row ->> 'unit', nullif(btrim(ps.row ->> 'historian_id'), ''), hs.from_ts "
        "from point_stream ps left join history_start hs on hs.point_id = ps.point_id "
        "where ps.building_id = %s and ps.removed_at is null order by 2, 1",
        (bid,),
    )
    points = [_Point(r[0], r[1], r[2], r[3], r[4], r[5] or EPOCH) for r in cur.fetchall()]
    return _Building(bid, name, curie, started, points)


def _why_not(b: _Building) -> str | None:
    if not b.started or not b.points:
        return (
            f"{b.name}'s point data has not been started: history lands under published "
            "points, so start streaming first (Publish, Point data)"
        )
    if not b.claimed:
        return (
            f"none of {b.name}'s published points has a historian id: that id is how a "
            "row of history finds its point. Give the points theirs and publish them again"
        )
    return None


def _sources(points: list[_Point]) -> Given:
    return Given("p", (("source_id", "String"),), [(p.source_id,) for p in points])


def _open(conn: psycopg.Connection, store: Store | None, actor: str) -> tuple[Store, Store | None]:
    if store is not None:
        return store, None
    opened = core.open_store(conn, actor)
    return opened, opened


def _ready(store: Store) -> None:
    """The landing table and point_data are there (made when first needed)."""
    store.append_rows(design.HISTORY_LANDING, [])
    store.append_rows(design.POINT_DATA, [])


# --- what a person sees -----------------------------------------------------------


@dataclass
class Month:
    month: str  # 2025-03
    landed: int  # rows of it in the landing table
    state: str  # waiting | copied | failed | copying
    copied: int | None = None  # samples the last copy of it added
    would_add: int | None = None  # a dry run of a copy: samples it would add now
    copied_at: dt.datetime | None = None
    copied_by: str | None = None
    cleared_at: dt.datetime | None = None
    error: str | None = None


@dataclass
class Unclaimed:
    source_id: str
    samples: int
    first: dt.datetime
    last: dt.datetime


@dataclass
class LeftOut:
    point: str
    why: str


@dataclass
class BuildingLine:
    id: str
    name: str
    points: int
    with_id: int


@dataclass
class HistoryStatus(Result):
    action: str = "history_status"
    target: Sample | None = None  # None: the whole install
    # the building
    points: int = 0  # published points
    with_id: int = 0  # of them, how many carry a historian id
    landed: int = 0  # rows waiting in the landing table under those ids
    sources: int = 0  # how many of the ids have rows there
    months: list[Month] = field(default_factory=list)
    no_history: list[str] = field(default_factory=list)  # points with an id and no rows
    no_history_count: int = 0
    left_out: list[LeftOut] = field(default_factory=list)  # points a copy would not take
    waiting: int = 0  # months a copy would do now
    can_clear: bool = False
    why_not: str | None = None  # why nothing can be copied
    # the install (always)
    buildings: list[BuildingLine] = field(default_factory=list)
    unclaimed: list[Unclaimed] = field(default_factory=list)
    unclaimed_count: int = 0
    unclaimed_samples: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _unit_lines(
    cur: psycopg.Cursor, points: list[_Point], held: dict[str, list[str]]
) -> tuple[dict[str, tuple[float, float]], list[LeftOut]]:
    """For each point with rows waiting: the line from the unit the source
    holds it in to the point's (mul, add), or why it is left out."""
    lines: dict[str, tuple[float, float]] = {}
    out: list[LeftOut] = []
    known: dict[str, str | None] = {}
    for p in points:
        raw = held.get(p.source_id or "")
        if raw is None:
            continue  # nothing of it has arrived
        if p.kind != "number" or not raw or p.unit is None:
            lines[p.id] = (1.0, 0.0)
            continue
        symbols = set()
        for text in raw:
            if text not in known:
                known[text] = resolve_unit(cur, text)[0]
            symbols.add(known[text] or text)
        if symbols == {p.unit}:
            lines[p.id] = (1.0, 0.0)
        elif len(symbols) > 1:
            out.append(
                LeftOut(p.name, f"its history is in more than one unit ({', '.join(sorted(raw))})")
            )
        else:
            (was,) = symbols
            why = adjust.convertible(cur, was, p.unit)
            if why:
                out.append(
                    LeftOut(p.name, f"its history is in {was} and the point in {p.unit}: {why}")
                )
            else:
                lines[p.id] = adjust.linear(cur, adjust.Adjustment(convert_from=was), p.unit)
    return lines, out


def _months(
    cur: psycopg.Cursor, store: Store, b: _Building
) -> tuple[list[Month], dict[int, dt.datetime]]:
    """The building's months: what is in the landing table and what was
    copied. Also each month's newest arrival, for the copy to record."""
    got = store.query(_MONTHS, given=_sources(b.claimed)) if b.claimed else []
    landed = {int(k): (int(n), _naive(newest)) for k, n, newest in got}
    cur.execute(
        "select month, state, samples, landed_at, error, copied_by, copied_at, cleared_at "
        "from history_copy where building_id = %s",
        (b.id,),
    )
    was = {r[0].year * 100 + r[0].month: r[1:] for r in cur.fetchall()}
    months = []
    for key in sorted(set(landed) | set(was)):
        n, newest = landed.get(key, (0, None))
        m = Month(month=_month_of(key).strftime("%Y-%m"), landed=n, state="waiting")
        if key in was:
            state, samples, landed_at, error, by, at, cleared = was[key]
            m.copied, m.copied_at, m.copied_by, m.cleared_at, m.error = (
                samples,
                at,
                by,
                cleared,
                error,
            )
            m.state = state
            if (
                state == "copied"
                and newest is not None
                and (landed_at is None or newest > landed_at)
            ):
                m.state = "waiting"  # more of it arrived since
        months.append(m)
    return months, {k: v[1] for k, v in landed.items()}


def history_status(
    conn: psycopg.Connection, building: str | None = None, store: Store | None = None
) -> HistoryStatus:
    """Where history import stands: for one building, how many of its
    published points carry a historian id, what is waiting in the landing
    table for them by month, what was copied, and what a copy would leave
    out; for the install, which buildings could take history and which
    source ids in the landing table no published point claims."""
    result = HistoryStatus()
    b = None
    with conn.cursor() as cur:
        if building is not None:
            try:
                b = _building(cur, building)
            except (ValueError, Ambiguous) as exc:
                conn.rollback()
                result.problems.append(str(exc))
                return result
            result.target = Sample(b.id, b.name, b.curie)
            result.points, result.with_id = len(b.points), len(b.claimed)
            result.why_not = _why_not(b)
        cur.execute(
            "select ps.building_id::text, e.name, count(*), "
            "count(*) filter (where nullif(btrim(ps.row ->> 'historian_id'), '') is not null) "
            "from point_stream ps join entity e on e.id = ps.building_id "
            "where ps.removed_at is null group by 1, 2 order by 2"
        )
        result.buildings = [BuildingLine(*r) for r in cur.fetchall()]
        cur.execute(
            "select distinct btrim(row ->> 'historian_id') from point_stream "
            "where removed_at is null and nullif(btrim(row ->> 'historian_id'), '') is not null"
        )
        claimed = [r[0] for r in cur.fetchall()]
        try:
            store, opened = _open(conn, store, "history")
        except StoreError as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        try:
            _ready(store)
            given = Given("p", (("source_id", "String"),), [(s,) for s in claimed])
            where = _NOT_CLAIMED if claimed else ""
            got = store.query(_UNCLAIMED % where, {"n": SHOWN}, given if claimed else None)
            result.unclaimed = [Unclaimed(s, int(n), _naive(a), _naive(t)) for s, n, a, t in got]
            ((ids, rows),) = store.query(_UNCLAIMED_ALL % where, given=given if claimed else None)
            result.unclaimed_count, result.unclaimed_samples = int(ids), int(rows)
            if b is not None and b.claimed:
                result.months, _ = _months(cur, store, b)
                held = {s: list(u) for s, u in store.query(_SOURCES, given=_sources(b.claimed))}
                result.landed = sum(m.landed for m in result.months)
                result.sources = len(held)
                none = [p.name for p in b.claimed if p.source_id not in held]
                result.no_history, result.no_history_count = none[:SHOWN], len(none)
                _, result.left_out = _unit_lines(cur, b.claimed, held)
                result.waiting = sum(1 for m in result.months if m.landed and m.state != "copied")
                result.can_clear = bool(result.landed) and not result.waiting
        except StoreError as exc:
            result.problems.append(str(exc))
        finally:
            if opened is not None:
                opened.close()
    conn.rollback()
    return result


# --- a file as the sender ---------------------------------------------------------

_HEADERS = {
    "source_id": ("source_id", "source id", "id", "point", "point_id", "historian_id"),
    "ts": ("ts", "time", "timestamp", "datetime", "date"),
    "value": ("value", "val", "v"),
    "unit": ("unit", "units"),
}
_TRUE, _FALSE = ("true", "t", "on", "active"), ("false", "f", "off", "inactive")


def history_file_template() -> dict[str, Any]:
    return {
        "columns": {
            "source_id": "The point's id in the system the history comes from: what the "
            "Plenum point carries as its historian id.",
            "ts": "When it was sampled, ISO 8601 (2025-03-01T00:15:00Z). A time with no "
            "offset is taken as UTC.",
            "value": "A number, true or false, or text.",
            "unit": "Optional. The unit a number is in, when it is not the point's.",
        },
        "required": ["source_id", "ts", "value"],
        "example_csv": (
            "source_id,ts,value,unit\n"
            "p:demo:r:2a1f-01,2025-03-01T00:00:00Z,71.6,°F\n"
            "p:demo:r:2a1f-01,2025-03-01T00:15:00Z,71.8,°F\n"
            "p:demo:r:2a1f-02,2025-03-01T00:00:00Z,true,\n"
        ),
        "note": (
            "One row a sample. The file is read on the Plenum host, so it suits a "
            "building's worth; a sender that writes to the landing table itself is the "
            "way for years of a large site."
        ),
    }


@dataclass
class LoadResult(Result):
    action: str = "load_history"
    file: str = ""
    sender: str = ""
    samples: int = 0
    sources: int = 0
    first: dt.datetime | None = None
    last: dt.datetime | None = None
    skipped: int = 0  # rows with no id, no time or no value
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _when(text: str) -> dt.datetime:
    t = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    return _naive(t)


def _value(text: str) -> tuple[float | None, bool | None, str | None]:
    low = text.lower()
    if low in _TRUE:
        return None, True, None
    if low in _FALSE:
        return None, False, None
    try:
        n = float(text)
    except ValueError:
        return None, None, text
    return (n, None, None) if math.isfinite(n) else (None, None, None)


def _rows(path: Path, result: LoadResult, sender: str, stamp: dt.datetime):
    """The file's rows as landing rows, in batches. Counts into `result`;
    raises ValueError at a row that cannot be read."""
    sources: set[str] = set()
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        head = [h.strip().lower() for h in next(reader, [])]
        at = {
            k: next((head.index(a) for a in names if a in head), None)
            for k, names in _HEADERS.items()
        }
        missing = [k for k in ("source_id", "ts", "value") if at[k] is None]
        if missing:
            raise ValueError(
                f"the file has no {' or '.join(missing)} column: its first line must name "
                "source_id, ts and value (and may name unit)"
            )
        batch: list[tuple] = []
        for line, r in enumerate(reader, start=2):
            if not any(c.strip() for c in r):
                continue

            def cell(k: str, r: list[str] = r) -> str:
                i = at[k]
                return r[i].strip() if i is not None and i < len(r) else ""

            sid, when, val = cell("source_id"), cell("ts"), cell("value")
            if not sid or not when or not val:
                result.skipped += 1
                continue
            try:
                ts = _when(when)
            except ValueError:
                raise ValueError(
                    f"line {line}: {when!r} is not a time (write 2025-03-01T00:15:00Z)"
                ) from None
            num, flag, text = _value(val)
            if num is None and flag is None and text is None:
                result.skipped += 1
                continue
            batch.append((sid, ts, num, flag, text, cell("unit") or None, sender, stamp))
            sources.add(sid)
            result.samples += 1
            result.first = ts if result.first is None else min(result.first, ts)
            result.last = ts if result.last is None else max(result.last, ts)
            if len(batch) >= LOAD_BATCH:
                yield batch
                batch = []
        if batch:
            yield batch
    result.sources = len(sources)


def load_history(
    conn: psycopg.Connection,
    file: str | Path,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> LoadResult:
    """Send a file of past samples to the landing table: one row a sample,
    with columns source_id, ts, value and optionally unit
    (`history_file_template`). Nothing reaches point data by this: the copy
    does that, for the points that claim the ids. Loading a file twice adds
    nothing. A dry run (the default) reads the whole file and counts."""
    path = Path(file)
    result = LoadResult(file=path.name, sender=f"file:{path.name}")
    if not path.is_file():
        result.problems.append(f"no file {path.name!r}")
        return result
    stamp = _now_ms()
    opened = None
    try:
        if commit:
            store, opened = _open(conn, store, "history")
        for batch in _rows(path, result, result.sender, stamp):
            if commit:
                store.append_rows(design.HISTORY_LANDING, batch)
    except (ValueError, UnicodeDecodeError, csv.Error) as exc:
        result.problems.append(str(exc))
    except StoreError as exc:
        result.problems.append(
            f"the store refused after {result.samples:,} samples: {exc}. "
            "Load the file again: what arrived is not counted twice"
        )
    finally:
        if opened is not None:
            opened.close()
    if result.ok and result.samples == 0:
        result.problems.append("the file has no samples")
    if commit and result.ok:
        with conn.cursor() as cur:
            cur.execute(
                "insert into history_load (file, sender, samples, sources, first_ts, last_ts, "
                "loaded_by) values (%s, %s, %s, %s, %s, %s, %s)",
                (
                    result.file,
                    result.sender,
                    result.samples,
                    result.sources,
                    result.first,
                    result.last,
                    by,
                ),
            )
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- the copy ---------------------------------------------------------------------


@dataclass
class CopyResult(Result):
    action: str = "copy_history"
    target: Sample | None = None
    months: list[Month] = field(default_factory=list)  # the months of this run
    landed: int = 0  # landing rows in those months
    samples: int = 0  # samples added to point data
    # a dry run: samples the copy would add (what the points do not already have)
    would_add: int | None = None
    # copied samples at or after a point's first sample of its own, in those months:
    # taken out by the copy (a dry run counts them). None from a copy before 0.41.1
    overlap: int = 0
    points: int = 0  # points history is copied for
    left_out: list[LeftOut] = field(default_factory=list)
    no_history: list[str] = field(default_factory=list)
    no_history_count: int = 0
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _lock(conn: psycopg.Connection) -> bool:
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (_LOCK,))
        got = cur.fetchone()[0]
    conn.commit()
    return bool(got)


def _unlock(conn: psycopg.Connection) -> None:
    try:
        conn.rollback()
        with conn.cursor() as cur:
            cur.execute("select pg_advisory_unlock(%s)", (_LOCK,))
        conn.commit()
    except psycopg.Error:
        pass  # the lock goes with the connection


def _map_rows(
    store: Store, b: _Building, lines: dict[str, tuple[float, float]] | None = None
) -> list[dict[str, Any]]:
    """Which id feeds which point, for this building. `lines` None: every
    claimed point as it is (for a clear, which only needs the ids).
    Otherwise only the points in `lines`, each stopped at its first sample
    of its own."""
    own: dict[str, dt.datetime] = {}
    if lines:
        given = Given("p", (("point_id", "UUID"),), [(p,) for p in lines])
        own = {p: _naive(t) for p, t in store.query(_FIRST_OWN, given=given)}
    rows = []
    for p in b.points:
        takes = p.source_id and (lines is None or p.id in lines)
        mul, add = (lines or {}).get(p.id, (1.0, 0.0))
        rows.append(
            {
                "point_id": p.id,
                "source_id": p.source_id if takes else "",
                "kind": p.kind,
                "mul": mul,
                "add": add,
                "from_ts": p.from_ts,
                "until_ts": own.get(p.id, FAR),
            }
        )
    return rows


def _write_map(
    store: Store, b: _Building, lines: dict[str, tuple[float, float]] | None = None
) -> None:
    """The store's list of which id feeds which point (`_map_rows`)."""
    store.replace_table(design.HISTORY_MAP, _map_rows(store, b, lines))


_HM = (
    ("point_id", "UUID"),
    ("source_id", "String"),
    ("kind", "String"),
    ("from_ts", "DateTime64(3, 'UTC')"),
    ("until_ts", "DateTime64(3, 'UTC')"),
)


def _would_add(
    store: Store, b: _Building, lines: dict[str, tuple[float, float]], months: list[Month]
) -> int:
    """What a copy of `months` would add now, counted in the store and
    written on each month. Nothing is written: the map goes with the query."""
    rows = [r for r in _map_rows(store, b, lines) if r["source_id"]]
    firsts = [parse_month(m.month) for m in months]
    given = Given("hm", _HM, [tuple(r[c] for c, _ in _HM) for r in rows])
    got = store.query(
        _WOULD,
        {"a": _text(_start(min(firsts))), "t": _text(_start(_next_month(max(firsts))))},
        given,
    )
    by_month = {_month_of(int(k)).strftime("%Y-%m"): int(n) for k, n in got}
    for m in months:
        m.would_add = by_month.get(m.month, 0)
    return sum(m.would_add or 0 for m in months)


def _copy_month(store: Store, month: dt.date, landed: int, stamp: dt.datetime) -> tuple[int, int]:
    """Copy one month, in stretches of about SLICE_ROWS landing rows so that
    no one statement runs long, then take out any copied sample that lies at
    or after its point's first sample of its own (`_trim`). Returns the
    samples it added and the samples it took out."""
    a, t = _start(month), _start(_next_month(month))
    n = max(1, math.ceil(landed / SLICE_ROWS))
    step = (t - a) / n
    for i in range(n):
        lo, hi = a + step * i, (t if i == n - 1 else a + step * (i + 1))
        store.change(_COPY, {"a": _text(lo), "t": _text(hi), "s": _text(stamp)})
    ((added,),) = store.query(_COPIED, {"a": _text(a), "t": _text(t), "s": _text(stamp)})
    return int(added), _trim(store, month)


def _trim(store: Store, month: dt.date) -> int:
    """Take out of one month the copied samples that overlap a point's own.
    The map in the store says where each point's own samples begin. There are
    none to take out after a copy by this release; nothing is deleted then."""
    span = {"a": _text(_start(month)), "t": _text(_start(_next_month(month)))}
    ((over,),) = store.query(_OVER_COUNT % {"map": "{db}.history_map"}, span)
    if over:
        store.change(_TRIM, span)
    return int(over)


def _overlap(
    store: Store, b: _Building, lines: dict[str, tuple[float, float]], months: list[Month]
) -> int:
    """What `_trim` would take out of `months`, counted with the map sent
    along: a dry run writes nothing."""
    rows = [r for r in _map_rows(store, b, lines) if r["source_id"]]
    given = Given("hm", _HM, [tuple(r[c] for c, _ in _HM) for r in rows])
    total = 0
    for m in months:
        first = parse_month(m.month)
        span = {"a": _text(_start(first)), "t": _text(_start(_next_month(first)))}
        ((over,),) = store.query(_OVER_COUNT % {"map": "hm"}, span, given)
        total += int(over)
    return total


def copy_history(
    conn: psycopg.Connection,
    building: str,
    month: str | None = None,
    again: bool = False,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> CopyResult:
    """Copy a building's history from the landing table into point data,
    a month at a time: every month that is waiting (never copied, failed,
    or with rows that arrived since), or only `month` ('2025-03'). `again`
    takes every month that has rows, copied or not: for after a historian
    id was put right. Only what a point does not already have is added, so
    a repeat is safe. A dry run (the default) says which months, how many
    landing rows, how many samples the copy would add (`would_add`: less
    than the rows when the points already have some), and which points
    would be left out and why."""
    result = CopyResult()
    with conn.cursor() as cur:
        try:
            b = _building(cur, building)
            only = parse_month(month).strftime("%Y-%m") if month else None
        except (ValueError, Ambiguous) as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
    conn.rollback()
    result.target = Sample(b.id, b.name, b.curie)
    why = _why_not(b)
    if why:
        result.problems.append(why)
        return result
    try:
        store, opened = _open(conn, store, "history")
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    locked = False
    try:
        _ready(store)
        with conn.cursor() as cur:
            months, newest = _months(cur, store, b)
            held = {s: list(u) for s, u in store.query(_SOURCES, given=_sources(b.claimed))}
            lines, result.left_out = _unit_lines(cur, b.claimed, held)
        conn.rollback()
        none = [p.name for p in b.claimed if p.source_id not in held]
        result.no_history, result.no_history_count = none[:SHOWN], len(none)
        result.points = len(lines)
        todo = [
            m
            for m in months
            if m.landed and (m.month == only if only else again or m.state != "copied")
        ]
        result.months, result.landed = todo, sum(m.landed for m in todo)
        if not todo:
            if only and not any(m.month == only for m in months):
                result.problems.append(f"nothing of {only} is in the landing table for {b.name}")
            elif only:
                result.problems.append(f"{only} holds no rows in the landing table any more")
            elif not held:
                result.problems.append(
                    f"nothing is in the landing table for {b.name}'s points: send its history "
                    "first, under the ids its points carry as their historian id"
                )
            else:
                result.problems.append(
                    "every month in the landing table has been copied. To copy them again "
                    "(after a historian id was put right), ask for it again"
                )
            return result
        if not lines:
            result.problems.append(
                "no point can take its history: "
                + "; ".join(f"{x.point}: {x.why}" for x in result.left_out[:5])
            )
            return result
        if not commit:
            # count what it would add: the landing rows are not the answer when
            # the points already have some of them (a month copied before)
            result.would_add = _would_add(store, b, lines, todo)
            result.note = f"A copy would add {result.would_add:,} samples to point data" + (
                f"; the other {result.landed - result.would_add:,} landing rows are "
                "there already, were sent twice, are of a point that is left out, or fall "
                "after a point's first sample of its own."
                if result.landed > result.would_add
                else "."
            )
            result.overlap = _overlap(store, b, lines, todo)
            if result.overlap:
                result.note += (
                    f" It would also take out {result.overlap:,} copied samples that lie at or "
                    "after a point's first sample of its own (left by a copy before 0.41.1)."
                )
            return result
        locked = _lock(conn)
        if not locked:
            result.problems.append("another history copy is running: wait for it to end")
            return result
        _write_map(store, b, lines)
        for m in todo:
            first = parse_month(m.month)
            key = first.year * 100 + first.month
            stamp = _now_ms()
            with conn.cursor() as cur:
                cur.execute(
                    "insert into history_copy (building_id, month, state, stamp, copied_by) "
                    "values (%s, %s, 'copying', %s, %s) on conflict (building_id, month) do "
                    "update set state = 'copying', stamp = excluded.stamp, error = null, "
                    "copied_by = excluded.copied_by, copied_at = now(), cleared_at = null, "
                    "cleared_by = null",
                    (b.id, first, stamp.replace(tzinfo=dt.UTC), by),
                )
            conn.commit()  # the record first: the store is never ahead of it
            try:
                added, over = _copy_month(store, first, m.landed, stamp)
                result.overlap += over
            except StoreError as exc:
                with conn.cursor() as cur:
                    cur.execute(
                        "update history_copy set state = 'failed', error = %s "
                        "where building_id = %s and month = %s",
                        (str(exc)[:500], b.id, first),
                    )
                conn.commit()
                m.state, m.error = "failed", str(exc)
                result.problems.append(f"{m.month} failed: {exc}. Copy that month again")
                continue
            with conn.cursor() as cur:
                # `samples` is what the month has had added in all its copies
                cur.execute(
                    "update history_copy set state = 'copied', samples = samples + %s, "
                    "landed_at = %s where building_id = %s and month = %s returning samples",
                    (added, newest.get(key), b.id, first),
                )
                m.copied = cur.fetchone()[0]
                if added:
                    # the virtual points reading these points work the month out
                    # again on their next run (0.45.2): a gap that waited for a
                    # reading is filled by the copied one
                    from plenum.ops import virtual_calc

                    end = _start(_next_month(first)) - dt.timedelta(milliseconds=1)
                    for pid in lines:
                        virtual_calc.mark(cur, pid, _start(first), end)
            conn.commit()
            m.state = "copied"
            result.samples += added
        result.committed = any(m.state == "copied" for m in todo)
        if result.ok:
            result.note = (
                f"{result.samples:,} samples were added to point data. Look at the building "
                "in Trends, then clear its landing rows."
            )
            if result.overlap:
                result.note += (
                    f" {result.overlap:,} copied samples that lay at or after a point's first "
                    "sample of its own were taken out."
                )
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if locked:
            _unlock(conn)
        if opened is not None:
            opened.close()
    return result


# --- clearing the landing rows ----------------------------------------------------


@dataclass
class ClearResult(Result):
    action: str = "clear_history"
    target: Sample | None = None
    samples: int = 0  # landing rows the clear removes
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def clear_history(
    conn: psycopg.Connection,
    building: str,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> ClearResult:
    """Delete a building's rows from the landing table, once every month of
    them has been copied, so the store does not hold its history twice.
    What was copied into point data stays. Rows under ids no point of the
    building claims are not touched. Dry run unless `commit`."""
    result = ClearResult()
    with conn.cursor() as cur:
        try:
            b = _building(cur, building)
        except (ValueError, Ambiguous) as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
    conn.rollback()
    result.target = Sample(b.id, b.name, b.curie)
    why = _why_not(b)
    if why:
        result.problems.append(why)
        return result
    try:
        store, opened = _open(conn, store, "history")
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    locked = False
    try:
        _ready(store)
        with conn.cursor() as cur:
            months, _ = _months(cur, store, b)
        conn.rollback()
        result.samples = sum(m.landed for m in months)
        waiting = [m.month for m in months if m.landed and m.state != "copied"]
        if not result.samples:
            result.problems.append(f"nothing is in the landing table for {b.name}'s points")
        elif waiting:
            result.problems.append(
                f"{len(waiting)} {'month has' if len(waiting) == 1 else 'months have'} rows "
                f"that were not copied ({', '.join(waiting[:6])}"
                f"{', …' if len(waiting) > 6 else ''}): copy first, or they are lost"
            )
        if result.problems or not commit:
            return result
        locked = _lock(conn)
        if not locked:
            result.problems.append("a history copy is running: wait for it to end")
            return result
        _write_map(store, b)
        store.change(
            "DELETE FROM {db}.history_landing WHERE source_id IN "  # noqa: S608 - constants
            "(SELECT source_id FROM {db}.history_map WHERE source_id != '')"
        )
        with conn.cursor() as cur:
            cur.execute(
                "update history_copy set cleared_at = now(), cleared_by = %s "
                "where building_id = %s and cleared_at is null",
                (by, b.id),
            )
        conn.commit()
        result.committed = True
        result.note = "The landing rows are gone. What was copied into point data stays."
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if locked:
            _unlock(conn)
        if opened is not None:
            opened.close()
    return result


# --- one point: where its history starts, and taking it out -----------------------


@dataclass
class PointHistoryResult(Result):
    action: str = "set_history_start"
    point: str = ""
    point_id: str = ""
    since: dt.datetime | None = None  # None: from the first sample
    samples: int = 0  # remove_history: imported samples the point has
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _point(cur: psycopg.Cursor, point: str, result: PointHistoryResult) -> bool:
    try:
        result.point_id, result.point, _ = _resolve(cur, point, kinds=("point",))
    except (ValueError, Ambiguous) as exc:
        result.problems.append(str(exc))
        return False
    return True


def set_history_start(
    conn: psycopg.Connection,
    point: str,
    since: dt.datetime | None = None,
    by: str | None = None,
    commit: bool = False,
) -> PointHistoryResult:
    """Take a point's history only from `since` (UTC) on: for a point whose
    id in the old system meant something else before that date (re-ranged,
    moved to other equipment). None goes back to "from its first sample".
    It decides what later copies take; samples already copied are taken out
    with `remove_history`. Dry run unless `commit`."""
    result = PointHistoryResult(since=_naive(since) if since else None)
    with conn.cursor() as cur:
        if _point(cur, point, result) and commit:
            if result.since is None:
                cur.execute("delete from history_start where point_id = %s", (result.point_id,))
            else:
                cur.execute(
                    "insert into history_start (point_id, from_ts, set_by) values (%s, %s, %s) "
                    "on conflict (point_id) do update set from_ts = excluded.from_ts, "
                    "set_by = excluded.set_by, set_at = now()",
                    (result.point_id, result.since, by),
                )
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


_IMPORTED = "point_id = {p:UUID} AND source = 'historian' AND quality IS NULL"


def remove_history(
    conn: psycopg.Connection,
    point: str,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> PointHistoryResult:
    """Take a point's imported samples out of point data: for a point that
    was matched to the wrong id. Its own samples, and any a person filled
    or excluded, stay. Put its historian id right, publish the building's
    points, and copy again (`copy_history(..., again=True)`) while the rows
    are still in the landing table. Dry run unless `commit`: it counts."""
    result = PointHistoryResult(action="remove_history")
    with conn.cursor() as cur:
        found = _point(cur, point, result)
    conn.rollback()
    if not found:
        return result
    try:
        store, opened = _open(conn, store, "history")
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    locked = False
    try:
        _ready(store)
        args = {"p": result.point_id}
        ((n,),) = store.query(
            f"SELECT count() FROM {{db}}.point_data WHERE {_IMPORTED}",  # noqa: S608 - constants
            args,
        )
        result.samples = int(n)
        if not result.samples:
            result.problems.append(f"{result.point} has no imported samples")
        if result.problems or not commit:
            return result
        locked = _lock(conn)
        if not locked:
            result.problems.append("a history copy is running: wait for it to end")
            return result
        store.change(f"DELETE FROM {{db}}.point_data WHERE {_IMPORTED}", args)  # noqa: S608
        with conn.cursor() as cur:
            cur.execute(
                "insert into history_removal (point_id, samples, removed_by) values (%s, %s, %s)",
                (result.point_id, result.samples, by),
            )
        conn.commit()
        result.committed = True
        result.note = f"{result.samples:,} imported samples were taken out. Its own samples stay."
    except StoreError as exc:
        result.problems.append(str(exc))
    finally:
        if locked:
            _unlock(conn)
        if opened is not None:
            opened.close()
    return result
