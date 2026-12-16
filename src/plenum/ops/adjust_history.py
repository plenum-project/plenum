"""Samples already in the analytics store, put right after a point's
adjustment changed (0.21.0, migration 0059; docs/data-integration.md,
Scaling and unit conversion).

`adjust_point` changes what a point's samples read from the next publish
on. The samples sent before it are still in the store as they were sent:
a meter that was a factor of ten out for a month is still a factor of ten
out for that month. This puts them right, when a person asks for it.

Plenum knows which setting each stretch of a point's samples was sent
under (`point_value_setting`, written by every publish of a building's
points). A correction takes every stretch that was sent under another
setting than the present one, from a chosen date or from the first sample,
and rewrites its numbers to the present setting. Every adjustment is a
straight line (finished = a x value + b), so one line takes a stretch from
the old setting to the new one, and the store does the arithmetic.

What happens in the store, per stretch, each step safe to do again:

    1. the rows as they are go to `point_data_measured`, unless the sample
       already has a row there (what was first sent is what is kept)
    2. the rewritten rows are added to `point_data` with one `sent_at`,
       the correction's stamp
    3. the rows they replace are deleted

The record (`point_history_correction`) is written to Postgres before the
store is touched, as a fill's is. A correction that stopped part way is
finished, or taken back, before anything else is done to the point.

Undo works back through the same line and leaves the record, marked
undone. Only a point's newest correction can be undone.

Imported history (0.29.0, `ops.history`) is left alone: those samples were
copied in the point's unit and never went through its adjustment.

Not done here: samples a person filled or excluded in the stretch. Their
measured copies are in the old setting, so the correction is refused until
those are undone. Findings are not judged again.
"""

from __future__ import annotations

import datetime as dt
import json
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import adjust, quality
from plenum.ops import publish as core
from plenum.ops.mechanical import _resolve
from plenum.ops.results import Result
from plenum.publish import design
from plenum.publish.clickhouse import Store, StoreError

MAX_SAMPLES = 5_000_000  # one correction rewrites at most this many samples
EPOCH = dt.datetime(1970, 1, 1)  # noqa: DTZ001  "from the first sample" (UTC, as the store keeps it)
_COLS = design.POINT_DATA.column_names
_T3 = "toDateTime64({%s:String}, 3, 'UTC')"
_T6 = "toDateTime64({%s:String}, 6, 'UTC')"
# a stretch: after `a`, up to and with `t`. History imported from another
# system (0.29.0, ops/history.py) is not part of any stretch: it was never
# sent under a setting of the point's, it arrived in the point's unit.
_RANGE = (
    f"point_id = {{p:UUID}} AND ts > {_T6 % 'a'} AND ts <= {_T6 % 't'} AND source != 'historian'"
)
_STAMP = _T3 % "s"


def _t(t: dt.datetime) -> str:
    return quality._naive(t).strftime("%Y-%m-%d %H:%M:%S.%f")


def _stamp(t: dt.datetime) -> str:
    return quality._naive(t).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


def _now() -> dt.datetime:
    """A stamp the store can hold exactly (milliseconds)."""
    now = dt.datetime.now(dt.UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


# --- which setting a stretch of samples was sent under ----------------------------


def setting_of(cur: psycopg.Cursor, adj: adjust.Adjustment, unit: str | None) -> dict[str, float]:
    """An adjustment as the line it is. {} is "as the device sends it"."""
    if not adj.any:
        return {}
    a, b = adjust.linear(cur, adj, unit)
    return {} if (a, b) == (1.0, 0.0) else {"a": a, "b": b}


def _line(setting: dict[str, Any]) -> tuple[float, float]:
    return float(setting.get("a", 1.0)), float(setting.get("b", 0.0))


def record_settings(cur: psycopg.Cursor, building_id: str, point_ids: list[str]) -> None:
    """Called by a publish of a building's points: a point whose adjustment
    is not the one its samples were last sent under gets a row saying from
    which sample on the new one holds (everything not yet sent)."""
    if not point_ids:
        return
    cur.execute(
        """
        select p.id::text, p.adjust_mul, p.adjust_div, p.adjust_add, p.convert_from, p.unit,
               ps.sent_through,
               (select s.setting from point_value_setting s where s.point_id = p.id
                order by s.from_ts desc limit 1)
        from point p
        left join point_stream ps on ps.point_id = p.id
        where p.id = any(%s::uuid[])
        """,
        (point_ids,),
    )
    for pid, mul, div, add, conv, unit, sent, last in cur.fetchall():
        adj = adjust.Adjustment(mul, div, add, conv)
        now = setting_of(cur, adj, unit)
        if _line(now) == _line(last or {}):
            continue
        cur.execute(
            "insert into point_value_setting (point_id, from_ts, setting, unit, words) "
            "values (%s, %s, %s, %s, %s) on conflict (point_id, from_ts) do update "
            "set setting = excluded.setting, unit = excluded.unit, words = excluded.words",
            (
                pid,
                quality._naive(sent) if sent is not None else EPOCH,
                json.dumps(now),
                unit,
                adj.words(unit) or None,
            ),
        )


@dataclass
class Stretch:
    """Samples after `after`, up to `through` (None: still being sent), and
    the setting they were sent under."""

    after: dt.datetime
    through: dt.datetime | None
    setting: dict[str, Any]
    unit: str | None = None
    words: str | None = None  # None: as the device sends it

    @property
    def from_first(self) -> bool:
        return self.after <= EPOCH


def _stretches(rows: list[tuple]) -> list[Stretch]:
    """`point_value_setting` rows (from_ts, setting, unit, words), oldest
    first, as stretches. Before the first row the device's own number was sent."""
    out: list[Stretch] = []
    if not rows or rows[0][0] > EPOCH:
        out.append(Stretch(EPOCH, None, {}))
    for from_ts, setting, unit, words in rows:
        out.append(Stretch(from_ts, None, setting or {}, unit, words))
    for i in range(len(out) - 1):
        out[i].through = out[i + 1].after
    return out


def _rows(cur: psycopg.Cursor, point_id: str) -> list[tuple]:
    cur.execute(
        "select from_ts, setting, unit, words from point_value_setting "
        "where point_id = %s order by from_ts",
        (point_id,),
    )
    return cur.fetchall()


def _as_json(rows: list[tuple]) -> list[dict[str, Any]]:
    return [
        {"from_ts": r[0].isoformat(), "setting": r[1] or {}, "unit": r[2], "words": r[3]}
        for r in rows
    ]


def _from_json(was: list[dict[str, Any]]) -> list[tuple]:
    return [
        (dt.datetime.fromisoformat(w["from_ts"]), w["setting"], w.get("unit"), w.get("words"))
        for w in was
    ]


@dataclass
class _Piece:
    """One stretch to rewrite: new = k x old + c."""

    after: dt.datetime
    through: dt.datetime
    k: float
    c: float


def _after(since: dt.datetime) -> dt.datetime:
    """A stretch is the samples after a time. "From `since`" takes the
    sample at `since` too: the store keeps milliseconds, so one less."""
    return since - dt.timedelta(milliseconds=1) if since > EPOCH else EPOCH


def _pieces(was: list[tuple], target: dict[str, Any], since: dt.datetime) -> list[_Piece]:
    """What a correction to `target` rewrites: every finished stretch sent
    under another setting, from `since` on."""
    a1, b1 = _line(target)
    out = []
    since = _after(since)
    for s in _stretches(was):
        if s.through is None or s.through <= since:
            continue
        a0, b0 = _line(s.setting)
        if (a0, b0) == (a1, b1):
            continue
        # back to the device's number, then forward: a1 * ((v - b0) / a0) + b1
        out.append(_Piece(max(s.after, since), s.through, a1 / a0, b1 - a1 * b0 / a0))
    return out


# --- the store -------------------------------------------------------------------


def _args(point: str, p: _Piece) -> dict[str, Any]:
    return {"p": point, "a": _t(p.after), "t": _t(p.through)}


def _count(store: Store, point: str, p: _Piece, where: str, extra: dict | None = None) -> int:
    got = store.query(
        f"SELECT count() FROM {{db}}.point_data WHERE {_RANGE} AND {where}",  # noqa: S608
        {**_args(point, p), **(extra or {})},
    )
    return int(got[0][0])


def _rewrite(
    store: Store,
    point: str,
    p: _Piece,
    stamp: dt.datetime,
    source: str,
    keep_measured: bool,
) -> None:
    """One stretch's rows matching `source`, rewritten along the piece's line
    and stamped. Safe to do again: a sample that already has its stamped row
    is not written twice, and the delete finds nothing the second time."""
    plain = {**_args(point, p), "s": _stamp(stamp)}  # only what a statement names
    args = {**plain, "k": p.k, "c": p.c}
    if keep_measured:
        store.append_rows(design.POINT_DATA_MEASURED, [])  # the table is there
        store.change(
            "INSERT INTO {db}.point_data_measured SELECT * FROM {db}.point_data "  # noqa: S608
            f"WHERE {_RANGE} AND quality IS NULL AND {source} AND ts NOT IN "
            f"(SELECT ts FROM {{db}}.point_data_measured WHERE {_RANGE})",
            plain,
        )
    # by position, with no names given: a name that is also a column would
    # be read as the new value in the WHERE below
    select = ", ".join(
        "{k:Float64} * val_num + {c:Float64}" if c == "val_num" else _STAMP if c == "sent_at" else c
        for c in _COLS
    )
    store.change(
        f"INSERT INTO {{db}}.point_data ({', '.join(_COLS)}) SELECT {select} "  # noqa: S608
        f"FROM {{db}}.point_data WHERE {_RANGE} AND quality IS NULL AND {source} AND ts NOT IN "
        f"(SELECT ts FROM {{db}}.point_data WHERE {_RANGE} AND sent_at = {_STAMP})",
        args,
    )
    store.change(
        f"DELETE FROM {{db}}.point_data WHERE {_RANGE} AND quality IS NULL AND {source}",  # noqa: S608
        plain,
    )


def _apply(store: Store, point: str, pieces: list[_Piece], stamp: dt.datetime) -> int:
    done = 0
    for p in pieces:
        _rewrite(store, point, p, stamp, f"sent_at != {_STAMP}", keep_measured=True)
        done += _count(store, point, p, f"sent_at = {_STAMP}", {"s": _stamp(stamp)})
    return done


def _unapply(
    store: Store, point: str, pieces: list[_Piece], stamp: dt.datetime, undo_stamp: dt.datetime
) -> None:
    """The rows a correction wrote, taken back along the same line. Rows it
    had not reached are left as they are."""
    for p in pieces:
        back = _Piece(p.after, p.through, 1.0 / p.k, -p.c / p.k)
        args = {**_args(point, back), "s": _stamp(undo_stamp), "k": back.k, "c": back.c}
        was = _T3 % "w"
        args["w"] = _stamp(stamp)
        select = ", ".join(
            "{k:Float64} * val_num + {c:Float64}"
            if c == "val_num"
            else _STAMP
            if c == "sent_at"
            else c
            for c in _COLS
        )
        store.change(
            f"INSERT INTO {{db}}.point_data ({', '.join(_COLS)}) SELECT {select} "  # noqa: S608
            f"FROM {{db}}.point_data WHERE {_RANGE} AND quality IS NULL AND sent_at = {was} "
            f"AND ts NOT IN (SELECT ts FROM {{db}}.point_data WHERE {_RANGE} "
            f"AND sent_at = {_STAMP})",
            args,
        )
        store.change(
            f"DELETE FROM {{db}}.point_data WHERE {_RANGE} AND quality IS NULL "  # noqa: S608
            f"AND sent_at = {was}",
            {**_args(point, back), "w": _stamp(stamp)},
        )


def _open(conn: psycopg.Connection, store: Store | None) -> tuple[Store, Store | None]:
    if store is not None:
        return store, None
    opened = core.open_store(conn, "adjust")
    return opened, opened


# --- what a person sees ----------------------------------------------------------


@dataclass
class Correction:
    id: str
    since: dt.datetime | None  # None: from the first sample
    through: dt.datetime
    samples: int
    words: str | None  # what they were rewritten to
    state: str
    by: str | None
    at: dt.datetime
    undone_by: str | None = None
    undone_at: dt.datetime | None = None
    can_undo: bool = False


@dataclass
class HistoryResult(Result):
    action: str = "point_history"
    point: str = ""
    point_id: str = ""
    unit: str | None = None
    now: str | None = None  # the present adjustment in words; None: as the device sends it
    stretches: list[Stretch] = field(default_factory=list)
    corrections: list[Correction] = field(default_factory=list)
    can_correct: bool = False
    why_not: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class _Point:
    id: str
    name: str
    building_id: str
    unit: str | None
    adj: adjust.Adjustment
    live: dict[str, float]
    published: bool
    was: list[tuple]

    @property
    def held(self) -> bool:
        """Changed since the building's points were last published."""
        last = self.was[-1][1] if self.was else {}
        return _line(self.live) != _line(last or {})


def _point(cur: psycopg.Cursor, point: str, problems: list[str]) -> _Point | None:
    try:
        pid, name, _curie = _resolve(cur, point, kinds=("point",))
    except ValueError as exc:
        problems.append(str(exc))
        return None
    cur.execute(
        "select p.kind, ps.building_id::text from point p "
        "left join point_stream ps on ps.point_id = p.id where p.id = %s",
        (pid,),
    )
    kind, bid = cur.fetchone()
    published = bid is not None
    if kind != "number":
        problems.append(f"{name} is a {kind} point: only a number is adjusted")
        return None
    adj, unit = adjust.read(cur, pid)
    return _Point(pid, name, bid, unit, adj, setting_of(cur, adj, unit), published, _rows(cur, pid))


def _why_not(p: _Point, pieces: list[_Piece]) -> str | None:
    if not p.published:
        return "none of its samples are in the analytics store"
    if p.held:
        return (
            "its adjustment changed since the building's points were published: "
            "publish them first, then correct the earlier samples"
        )
    if not pieces:
        return "every sample in the store was sent under the present setting"
    return None


def _unfinished(cur: psycopg.Cursor, point_id: str) -> tuple | None:
    cur.execute(
        "select id::text, state, since_ts, stamp, undo_stamp, setting, was, error "
        "from point_history_correction where point_id = %s "
        "and state in ('writing', 'undoing', 'failed') order by made_at desc limit 1",
        (point_id,),
    )
    return cur.fetchone()


def history(conn: psycopg.Connection, point: str) -> HistoryResult:
    """Which setting each stretch of a point's samples was sent under, the
    corrections made to it, and whether there is anything to correct."""
    result = HistoryResult()
    with conn.cursor() as cur:
        p = _point(cur, point, result.problems)
        if p is None:
            conn.rollback()
            return result
        result.point, result.point_id, result.unit = p.name, p.id, p.unit
        result.now = p.adj.words(p.unit) or None
        result.stretches = _stretches(p.was)
        cur.execute(
            "select id::text, since_ts, through_ts, samples, words, state, made_by, made_at, "
            "undone_by, undone_at from point_history_correction where point_id = %s "
            "order by made_at desc limit 50",
            (p.id,),
        )
        for i, r in enumerate(cur.fetchall()):
            result.corrections.append(
                Correction(
                    id=r[0],
                    since=None if r[1] <= EPOCH else r[1],
                    through=r[2],
                    samples=r[3],
                    words=r[4],
                    state=r[5],
                    by=r[6],
                    at=r[7],
                    undone_by=r[8],
                    undone_at=r[9],
                    can_undo=r[5] != "undone"
                    and not any(c.state != "undone" for c in result.corrections[:i]),
                )
            )
        result.why_not = _why_not(p, _pieces(p.was, p.live, EPOCH))
        if _unfinished(cur, p.id):
            result.why_not = None  # correcting again finishes it
        result.can_correct = result.why_not is None
    conn.rollback()
    return result


@dataclass
class CorrectResult(Result):
    action: str = "correct_point_history"
    point: str = ""
    correction: str | None = None
    since: dt.datetime | None = None  # None: from the first sample
    through: dt.datetime | None = None
    samples: int = 0
    words: str | None = None
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _settle(cur: psycopg.Cursor, p_id: str, was: list[tuple], since: dt.datetime) -> None:
    """`point_value_setting` after a correction: from `since` on, one setting
    (the newest row's)."""
    last = was[-1]
    since = _after(since)
    keep = [r for r in was if r[0] < since]
    before = keep[-1][1] if keep else {}
    cur.execute("delete from point_value_setting where point_id = %s", (p_id,))
    if _line(before or {}) != _line(last[1] or {}):
        keep.append((since, last[1], last[2], last[3]))
    for from_ts, setting, unit, words in keep:
        cur.execute(
            "insert into point_value_setting (point_id, from_ts, setting, unit, words) "
            "values (%s, %s, %s, %s, %s)",
            (p_id, from_ts, json.dumps(setting or {}), unit, words),
        )


def _mark(cur: psycopg.Cursor, point_id: str, pieces: list[_Piece]) -> None:
    """The virtual points that read this one work the rewritten stretch out again."""
    from plenum.ops import virtual_calc

    if pieces:
        virtual_calc.mark(
            cur, point_id, min(x.after for x in pieces), max(x.through for x in pieces)
        )


def _finish_unfinished(
    conn: psycopg.Connection, store: Store, point_id: str, row: tuple, by: str | None
) -> str:
    """A correction that stopped part way: finished if it was being made,
    taken back if it was being undone. Returns what was done, in words."""
    cid, state, since, stamp, undo_stamp, setting, was_json, _error = row
    was = _from_json(was_json)
    pieces = _pieces(was, setting, since)
    if state == "undoing":
        _unapply(store, point_id, pieces, stamp, undo_stamp)
        with conn.cursor() as cur:
            _restore(cur, point_id, cid, was, by)
            _mark(cur, point_id, pieces)
        conn.commit()
        return "An undo that had stopped part way was finished."
    n = _apply(store, point_id, pieces, stamp)
    with conn.cursor() as cur:
        _settle(cur, point_id, was, since)
        cur.execute(
            "update point_history_correction set state = 'done', samples = %s, error = null "
            "where id = %s",
            (n, cid),
        )
        _mark(cur, point_id, pieces)
    conn.commit()
    return f"A correction that had stopped part way was finished ({n:,} samples)."


def correct_history(
    conn: psycopg.Connection,
    point: str,
    since: dt.datetime | None = None,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> CorrectResult:
    """Rewrite a point's samples already in the analytics store to its
    present adjustment: every stretch sent under another setting, from
    `since` (UTC) or from the first sample. What was first sent is kept in
    `point_data_measured`, and the correction can be undone.

    A dry run (the default) counts the samples and changes nothing."""
    result = CorrectResult()
    since = quality._naive(since) if since is not None else EPOCH
    with conn.cursor() as cur:
        p = _point(cur, point, result.problems)
        unfinished = _unfinished(cur, p.id) if p is not None else None
    conn.rollback()
    if p is None:
        return result
    result.point, result.words = p.name, p.adj.words(p.unit) or None
    result.since = None if since <= EPOCH else since
    pieces = _pieces(p.was, p.live, since)
    why = None if unfinished else _why_not(p, pieces)
    if why:
        result.problems.append(why)
        return result
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        if unfinished:
            if not commit:
                result.note = (
                    "An earlier correction of this point stopped part way. "
                    "Correcting finishes it first."
                )
                return result
            result.note = _finish_unfinished(conn, store, p.id, unfinished, by)
            result.correction, result.committed = unfinished[0], True
            return result
        marked = sum(_count(store, p.id, x, "quality IS NOT NULL") for x in pieces)
        if marked:
            result.problems.append(
                f"{marked:,} samples in that range were filled or excluded on Data quality: "
                "undo those corrections first (their measured values are in the old setting)"
            )
            return result
        result.samples = sum(_count(store, p.id, x, "quality IS NULL") for x in pieces)
        result.through = max(x.through for x in pieces)
        if result.samples == 0:
            result.problems.append("there are no samples in that range to correct")
            return result
        if result.samples > MAX_SAMPLES:
            result.problems.append(
                f"that is {result.samples:,} samples; one correction rewrites at most "
                f"{MAX_SAMPLES:,}. Choose a later date to start from"
            )
            return result
        if not commit:
            return result
        stamp = _now()
        with conn.cursor() as cur:
            cur.execute(
                "insert into point_history_correction (point_id, building_id, since_ts, "
                "through_ts, stamp, setting, words, was, made_by) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s) returning id::text",
                (
                    p.id,
                    p.building_id,
                    since,
                    result.through,
                    stamp,
                    json.dumps(p.live),
                    result.words,
                    json.dumps(_as_json(p.was)),
                    by,
                ),
            )
            result.correction = cur.fetchone()[0]
        conn.commit()  # the record first: the store is never ahead of it
        try:
            result.samples = _apply(store, p.id, pieces, stamp)
        except StoreError as exc:
            with conn.cursor() as cur:
                cur.execute(
                    "update point_history_correction set state = 'failed', error = %s "
                    "where id = %s",
                    (str(exc)[:500], result.correction),
                )
            conn.commit()
            result.problems.append(f"the store refused part way: {exc}. Correct again to finish it")
            return result
        with conn.cursor() as cur:
            _settle(cur, p.id, p.was, since)
            cur.execute(
                "update point_history_correction set state = 'done', samples = %s where id = %s",
                (result.samples, result.correction),
            )
            _mark(cur, p.id, pieces)
        conn.commit()
        result.committed = True
        result.note = (
            "The samples read as the point does now. What was first sent is kept, "
            "and this can be undone."
        )
    finally:
        if opened is not None:
            opened.close()
    return result


def _restore(
    cur: psycopg.Cursor, point_id: str, cid: str, was: list[tuple], by: str | None
) -> None:
    """Postgres after an undo: the settings as they were before the
    correction, with whatever was published since kept."""
    cur.execute("select through_ts from point_history_correction where id = %s", (cid,))
    through = cur.fetchone()[0]
    cur.execute(
        "delete from point_value_setting where point_id = %s and from_ts <= %s",
        (point_id, through),
    )
    for from_ts, setting, unit, words in was:
        cur.execute(
            "insert into point_value_setting (point_id, from_ts, setting, unit, words) "
            "values (%s, %s, %s, %s, %s) on conflict (point_id, from_ts) do nothing",
            (point_id, from_ts, json.dumps(setting or {}), unit, words),
        )
    cur.execute(
        "update point_history_correction set state = 'undone', undone_by = %s, "
        "undone_at = now(), error = null where id = %s",
        (by, cid),
    )


def undo_history(
    conn: psycopg.Connection,
    correction_id: str,
    by: str | None = None,
    commit: bool = False,
    store: Store | None = None,
) -> CorrectResult:
    """Take a correction of a point's earlier samples back: they read again
    as they were sent. Only the point's newest correction can be undone. The
    record stays, marked undone. Dry run unless `commit`."""
    result = CorrectResult(action="undo_point_history")
    with conn.cursor() as cur:
        try:
            cur.execute(
                "select c.id::text, c.point_id::text, c.since_ts, c.through_ts, c.samples, "
                "c.stamp, c.setting, c.was, c.state, c.words, e.name "
                "from point_history_correction c left join entity e on e.id = c.point_id "
                "where c.id = %s",
                (correction_id,),
            )
            row = cur.fetchone()
        except psycopg.errors.DataError:  # not an id at all
            row = None
        conn.rollback()
        if row is None:
            result.problems.append("there is no such correction")
            return result
        cid, pid, since, through, samples, stamp, setting, was_json, state, words, name = row
        result.point, result.correction, result.words = name or pid, cid, words
        result.since, result.through = (None if since <= EPOCH else since), through
        result.samples = samples
        if state == "undone":
            result.problems.append("that correction was already undone")
            return result
        cur.execute(
            "select 1 from point_history_correction where point_id = %s and state <> 'undone' "
            "and made_at > (select made_at from point_history_correction where id = %s)",
            (pid, cid),
        )
        if cur.fetchone():
            result.problems.append(
                "the point was corrected again since: undo the newer correction first"
            )
        conn.rollback()
    if result.problems or not commit:
        return result
    was = _from_json(was_json)
    pieces = _pieces(was, setting, since)
    try:
        store, opened = _open(conn, store)
    except StoreError as exc:
        result.problems.append(str(exc))
        return result
    try:
        marked = sum(_count(store, pid, x, "quality IS NOT NULL") for x in pieces)
        if marked:
            result.problems.append(
                f"{marked:,} samples in that range were filled or excluded since: "
                "undo those corrections on Data quality first"
            )
            return result
        undo_stamp = _now()
        with conn.cursor() as cur:
            cur.execute(
                "update point_history_correction set state = 'undoing', undo_stamp = %s "
                "where id = %s",
                (undo_stamp, cid),
            )
        conn.commit()
        try:
            _unapply(store, pid, pieces, stamp, undo_stamp)
        except StoreError as exc:
            result.problems.append(f"the store refused part way: {exc}. Undo again to finish it")
            return result
        with conn.cursor() as cur:
            _restore(cur, pid, cid, was, by)
            _mark(cur, pid, pieces)
        conn.commit()
        result.committed = True
        result.note = "The samples read again as they were sent."
    finally:
        if opened is not None:
            opened.close()
    return result
