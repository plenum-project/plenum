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

Plenum suggests one by the kind of point and the length of the range. The
person chooses. Number points only in this release.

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

import datetime as dt
import math
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops import quality
from plenum.ops.results import Result
from plenum.publish import design
from plenum.publish.clickhouse import Store, StoreError

METHODS = ("manual", "hold", "line", "spread")
METHOD_WORDS = {
    "manual": "Manual value",
    "hold": "Hold last good value",
    "line": "Straight line",
    "spread": "Counter spread",
}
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


def _finding(cur: psycopg.Cursor, finding_id: str) -> _Finding | None:
    try:
        fid = str(uuid.UUID(str(finding_id)))
    except ValueError:
        return None
    cur.execute(
        "select f.id::text, f.building_id::text, f.point_id::text, f.kind, f.started_at, "
        "f.ended_at, f.outcome, ps.row, q.rolls_over_at "
        "from quality_finding f left join point_stream ps on ps.point_id = f.point_id "
        "left join quality_point q on q.point_id = f.point_id where f.id = %s",
        (fid,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    f = _Finding(*row[:7], rolls=row[8])
    pub = row[7]
    if pub:
        f.there = True
        f.name, f.owner = pub.get("point_name") or "", pub.get("owner_name") or ""
        f.value_kind, f.unit = pub.get("kind") or "number", pub.get("unit")
        f.expect_s = int(pub.get("sample_interval_s") or pub.get("heartbeat_s") or 0)
        for p in quality._points(cur, f.building, only=f.point):
            f.counter, f.sensor = p.counter, p.flat_s > 0
    return f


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


def _target(store: Store, f: _Finding) -> _Target:
    """The samples a correction of this finding covers, and the good sample
    either side of them."""
    t = _Target()
    if f.kind == "missing":
        # the gap is between two samples that arrived: neither is touched
        t.added = True
        step = dt.timedelta(seconds=f.expect_s)
        at = f.start + step
        while at < f.end - step / 2 and len(t.times) <= MAX_SAMPLES:
            t.times.append(at)
            at += step
        t.before = _anchor(store, f, f.start, before=True, with_at=True)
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


def _values(
    method: str, f: _Finding, t: _Target, value: float | None
) -> tuple[list[float] | None, str | None]:
    """A method's value for each sample, or why it cannot be used here."""
    n = len(t.times)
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
    first: float | None = None
    last: float | None = None
    # [time (UTC, ISO), value], thinned for a graph; the first and last are always there
    values: list[list[Any]] = field(default_factory=list)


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
    note: str = ""
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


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
) -> PreviewResult:
    """What each way to fill would put in a finding's range, to draw over
    the graph before one is chosen. `value` is the manual method's. Nothing
    is changed."""
    result = PreviewResult()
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
        t = _target(store, f)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    finally:
        if opened is not None:
            opened.close()
    result.finding, result.kind, result.unit = f.id, f.kind, f.unit
    result.point = f"{f.owner} {f.name}".strip()
    result.samples, result.added = len(t.times), t.added
    if not t.times:
        result.problems.append("there are no measured samples in this range to fill")
        return result
    if len(t.times) > MAX_SAMPLES:
        result.problems.append(
            f"the range has more than {MAX_SAMPLES:,} samples: too long for one correction"
        )
        return result
    with conn.cursor() as cur:
        held = _active(cur, f, t.times[0], t.times[-1])
    conn.rollback()
    if held:
        result.problems.append(held)
        return result
    result.first_ts, result.last_ts = t.times[0], t.times[-1]
    result.before = [t.before[0].isoformat(), t.before[1]] if t.before else None
    result.after = [t.after[0].isoformat(), t.after[1]] if t.after else None
    for m in METHODS:
        got, why = _values(m, f, t, value)
        one = Method(m, METHOD_WORDS[m], usable=got is not None, why_not=why)
        if got:
            one.first, one.last, one.values = got[0], got[-1], _thin(t.times, got)
        result.methods.append(one)
    usable = {m.method for m in result.methods if m.usable}
    # manual is always possible once a value is given: it is never the suggestion
    result.suggested = _suggest(f, t, usable)
    for m in result.methods:
        m.suggested = m.method == result.suggested
    result.note = (
        f"{len(t.times):,} sample{'' if len(t.times) == 1 else 's'} would be added to the gap"
        if t.added
        else f"{len(t.times):,} measured sample{'' if len(t.times) == 1 else 's'} would be "
        "replaced; what was measured is kept in point_data_measured"
    ) + ", marked estimated. It can be undone."
    return result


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
) -> None:
    """Fill (`method`) or exclude (None) one finding. Problems go on `result`."""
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
        values, why = _values(method, f, t, value)
        if values is None:
            result.problems.append(f"{METHOD_WORDS[method]}: {why}")
            return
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
            "method, value, first_ts, last_ts, samples, added, made_by) "
            "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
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
) -> FixResult:
    """Fill a finding's range by `method` (manual, hold, line or spread;
    `value` is manual's). The samples are written to `point_data` marked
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
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        _correct(conn, store, f, method, value, by, note, commit, result)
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


def undo(
    conn: psycopg.Connection,
    correction_id: str | None = None,
    finding_id: str | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> UndoResult:
    """Undo a correction (by its id), or the corrections of a finding: the
    measured rows go back into `point_data`, the rows a fill added are taken
    out, and the finding is undecided again. The record of the correction
    stays, marked undone. Dry run unless `commit`."""
    result = UndoResult()
    try:
        ref = str(uuid.UUID(str(correction_id or finding_id)))
    except ValueError:
        result.problems.append("give a correction's id, or a finding's")
        return result
    with conn.cursor() as cur:
        cur.execute(
            "select id::text, finding_id::text, point_id::text, first_ts, last_ts, added, samples "
            "from quality_correction where (id = %s or finding_id = %s) "
            "and state <> 'undone' order by made_at desc",
            (ref if correction_id else None, None if correction_id else ref),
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
        for cid, fid, point, first, last, added, _n in rows:
            try:
                _unwrite(store, point, first, last, added)
            except StoreError as exc:
                result.problems.append(f"the store refused: {exc}")
                break
            with conn.cursor() as cur:
                cur.execute(
                    "update quality_correction set state = 'undone', undone_by = %s, "
                    "undone_at = now() where id = %s",
                    (by, cid),
                )
                cur.execute(
                    "update quality_finding set outcome = null, decided_by = null, "
                    "decided_at = null, note = null "
                    "where id = %s and outcome in ('fill', 'exclude')",
                    (fid,),
                )
                from plenum.ops import virtual_calc

                virtual_calc.mark(cur, point, first, last)
            conn.commit()
            result.committed = True
    finally:
        if opened is not None:
            opened.close()
    if result.ok:
        result.note = "The measured samples are back, and the finding is undecided again."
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


@dataclass
class HistoryResult(Result):
    corrections: list[Correction] = field(default_factory=list)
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
            "c.undone_by, c.undone_at, c.value, c.error, c.auto "
            "from quality_correction c left join point_stream ps on ps.point_id = c.point_id "
            "where c.building_id = %s order by c.made_at desc limit %s",
            (bid, limit),
        )
        for r in cur.fetchall():
            words = METHOD_WORDS[r[5]] if r[4] == "fill" else "Excluded"
            result.corrections.append(Correction(*r[:5], words, *r[6:]))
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
