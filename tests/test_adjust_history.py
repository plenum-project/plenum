"""0.21.0: samples already in the store, put right after a point's
adjustment changed (ops/adjust_history.py)."""

import datetime as dt

import pytest

from plenum import ops
from plenum.ops import adjust_history as ah
from plenum.ops import publish as pub
from plenum.ops import quality
from tests.test_point_data import (  # noqa: F401  (fixtures)
    T0,
    _run,
    _samples,
    _start,
    _topic,
    bound,
)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import (  # noqa: F401  (fixtures)
    MIN,
    NOW,
    START,
    _at,
    _go,
    _series,
    needs_store,
    real,
)

EPOCH = ah.EPOCH


def test_the_line_from_one_setting_to_another():
    d = dt.datetime
    was = [(d(2026, 11, 1), {"a": 0.1, "b": 0.0}, "°F", "divided by 10")]
    # sent as the device's number until 11/1, then in tenths: the first
    # stretch is a tenth of what it reads now
    (p,) = ah._pieces(was, {"a": 0.1, "b": 0.0}, EPOCH)
    assert (p.after, p.through, p.k, p.c) == (EPOCH, d(2026, 11, 1), 0.1, 0.0)
    # from a date inside it, only from that date
    (p,) = ah._pieces(was, {"a": 0.1, "b": 0.0}, d(2026, 10, 15))
    assert p.after == d(2026, 10, 15) - dt.timedelta(milliseconds=1)  # the sample at it too
    # nothing before a date after it
    assert ah._pieces(was, {"a": 0.1, "b": 0.0}, d(2026, 11, 2)) == []
    # °F kept as °F, then converted to °C: C = (F - 32) x 5/9
    a, b = 5 / 9, -32 * 5 / 9
    was = [(d(2026, 11, 1), {"a": a, "b": b}, "°C", "°F to °C")]
    (p,) = ah._pieces(was, {"a": a, "b": b}, EPOCH)
    assert p.k * 212 + p.c == pytest.approx(100)
    # and back again along the same line
    assert (1 / p.k) * 100 + (-p.c / p.k) == pytest.approx(212)
    # three settings, the middle one already the present one
    was = [
        (d(2026, 10, 1), {"a": 0.1}, None, "divided by 10"),
        (d(2026, 11, 1), {"a": 0.01}, None, "divided by 100"),
        (d(2026, 12, 1), {"a": 0.1}, None, "divided by 10"),
    ]
    got = [(p.after, p.through, round(p.k, 9)) for p in ah._pieces(was, {"a": 0.1}, EPOCH)]
    assert got == [(EPOCH, d(2026, 10, 1), 0.1), (d(2026, 11, 1), d(2026, 12, 1), 10.0)]


def test_a_publish_records_which_setting_samples_are_sent_under(bound):  # noqa: F811
    db, store, b, zat = bound["db"], bound["store"], bound["building"], bound["zat"]
    _samples(db, _topic(db, zat), [723, 724])
    _start(bound)
    assert _run(bound).rows == 2
    h = ops.point_history(db, zat)
    assert h.ok and [s.words for s in h.stretches] == [None]
    assert (h.can_correct, h.why_not) == (
        False,
        "every sample in the store was sent under the present setting",
    )
    assert ops.adjust_point(db, zat, divide=10, by="sam", commit=True).ok
    # changed but not published: nothing in the store is under the new setting yet
    h = ops.point_history(db, zat)
    assert not h.can_correct and "publish them first" in h.why_not
    r = ops.correct_history(db, zat, store=store)
    assert not r.ok and "publish them first" in r.problems[0]
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    h = ops.point_history(db, zat)
    assert [(s.from_first, s.words) for s in h.stretches] == [
        (True, None),
        (False, "divided by 10"),
    ]
    # the new setting holds for everything after what was already sent
    assert h.stretches[0].through == h.stretches[1].after == quality._naive(T0 + MIN)
    assert (h.now, h.can_correct, h.corrections) == ("divided by 10", True, [])
    # publishing again with nothing changed adds nothing
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store)
    assert len(ops.point_history(db, zat).stretches) == 2


def test_what_cannot_be_corrected_says_why(bound):  # noqa: F811
    db, store = bound["db"], bound["store"]
    r = ops.correct_history(db, bound["zat"], store=store)
    assert r.problems == ["none of its samples are in the data foundation"]
    assert ops.correct_history(db, "no such point", store=store).problems
    r = ops.undo_history(db, "00000000-0000-0000-0000-000000000000", store=store)
    assert r.problems == ["there is no such correction"]
    assert ops.undo_history(db, "not an id", store=store).problems == [
        "there is no such correction"
    ]


@needs_store
def test_a_correction_opens_the_store_itself(real, monkeypatch):  # noqa: F811
    """0.40.3: from the command line, the web app and an assistant's tools no
    store is handed in, and the correction opens it. That path looked for
    `open_store` in a module that does not have it."""
    db, store, b, zat = real["db"], real["store"], real["building"], real["zat"]
    values = [720.0 + (i % 7) for i in range(1800)]
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    assert ops.adjust_point(db, zat, divide=10, by="sam", commit=True).ok
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    opened = []
    monkeypatch.setattr(pub, "open_store", lambda conn, actor=None: opened.append(actor) or store)
    monkeypatch.setattr(store, "close", lambda: None)

    dry = ops.correct_history(db, zat)
    assert dry.ok and not dry.committed and dry.samples == 1800, dry.problems
    done = ops.correct_history(db, zat, by="sam", commit=True)
    assert done.ok and done.committed and done.samples == 1800, done.problems
    assert [v for _, v, _ in _store_rows(real, zat)] == pytest.approx([v / 10 for v in values])
    back = ops.undo_history(db, done.correction, by="sam", commit=True)
    assert back.ok and back.committed, back.problems
    assert [v for _, v, _ in _store_rows(real, zat)] == pytest.approx(values)
    assert opened == ["adjust"] * 3


def _store_rows(w, point):
    got = w["store"].query(
        "SELECT ts, val_num, quality FROM {db}.point_data "
        "WHERE point_id = {p:UUID} ORDER BY ts, sent_at",
        {"p": point},
    )
    return [(quality._naive(t), v, q) for t, v, q in got]


def _measured(w, point):
    got = w["store"].query(
        "SELECT ts, val_num FROM {db}.point_data_measured FINAL "
        "WHERE point_id = {p:UUID} ORDER BY ts",
        {"p": point},
    )
    return [(quality._naive(t), v) for t, v in got]


@needs_store
def test_earlier_samples_are_rewritten_kept_and_taken_back(real):  # noqa: F811
    db, store, b, zat = real["db"], real["store"], real["building"], real["zat"]
    # a register of tenths, bound as it comes: 723 where 72.3 was meant
    values = [720.0 + (i % 7) for i in range(1800)]
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    assert [v for _, v, _ in _store_rows(real, zat)] == values
    assert ops.adjust_point(db, zat, divide=10, by="sam", commit=True).ok
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed

    # the dry run counts, and changes nothing
    dry = ops.correct_history(db, zat, store=store)
    assert dry.ok and not dry.committed and (dry.samples, dry.since) == (1800, None)
    assert [v for _, v, _ in _store_rows(real, zat)] == values
    # from a date: only the samples after it
    half = _at(900)
    assert ops.correct_history(db, zat, since=half, store=store).samples == 900

    done = ops.correct_history(db, zat, since=half, by="sam", commit=True, store=store)
    assert done.ok and done.committed and done.samples == 900, done.problems
    rows = _store_rows(real, zat)
    assert len(rows) == 1800  # each sample once
    assert [v for _, v, _ in rows[:900]] == values[:900]
    assert [v for _, v, _ in rows[900:]] == pytest.approx([v / 10 for v in values[900:]])
    assert all(q is None for _, _, q in rows)  # still measured, not estimated
    # what was first sent is kept
    assert [v for _, v in _measured(real, zat)] == values[900:]
    # the other point was not touched
    assert [v for _, v, _ in _store_rows(real, real["zsp"])] == [72.0] * 1800

    h = ops.point_history(db, zat)
    assert [(s.from_first, s.words) for s in h.stretches] == [
        (True, None),
        (False, "divided by 10"),
    ]
    # the first half is still to do
    assert h.stretches[1].after == half - dt.timedelta(milliseconds=1) and h.can_correct
    (c,) = h.corrections
    assert (c.samples, c.state, c.by, c.can_undo, c.since) == (900, "done", "sam", True, half)

    # the rest, from the first sample: the half already right is not done twice
    rest = ops.correct_history(db, zat, by="sam", commit=True, store=store)
    assert rest.ok and rest.samples == 900, rest.problems
    rows = _store_rows(real, zat)
    assert [v for _, v, _ in rows] == pytest.approx([v / 10 for v in values])
    assert [v for _, v in _measured(real, zat)] == values
    h = ops.point_history(db, zat)
    assert [s.words for s in h.stretches] == ["divided by 10"] and not h.can_correct
    # only the newest can be undone
    assert [c.can_undo for c in h.corrections] == [True, False]
    old = ops.undo_history(db, c.id, by="sam", commit=True, store=store)
    assert "undo the newer correction first" in old.problems[0]

    back = ops.undo_history(db, rest.correction, by="sam", commit=True, store=store)
    assert back.ok and back.committed, back.problems
    rows = _store_rows(real, zat)
    assert len(rows) == 1800
    assert [v for _, v, _ in rows[:900]] == pytest.approx(values[:900])
    assert [v for _, v, _ in rows[900:]] == pytest.approx([v / 10 for v in values[900:]])
    h = ops.point_history(db, zat)
    assert h.can_correct and [c.state for c in h.corrections] == ["undone", "done"]
    assert ops.undo_history(db, rest.correction, store=store).problems == [
        "that correction was already undone"
    ]
    back = ops.undo_history(db, c.id, by="sam", commit=True, store=store)
    assert back.ok, back.problems
    assert [v for _, v, _ in _store_rows(real, zat)] == pytest.approx(values)
    assert [s.through for s in ops.point_history(db, zat).stretches][0] == quality._naive(
        START + 1799 * MIN
    )


@needs_store
def test_a_correction_that_stopped_part_way_is_finished(real, monkeypatch):  # noqa: F811
    db, store, b, zat = real["db"], real["store"], real["building"], real["zat"]
    values = [float(500 + i) for i in range(300)]
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 300)
    _go(real)
    assert ops.adjust_point(db, zat, divide=10, commit=True).ok
    assert pub.publish(db, "points", b, commit=True, store=store).committed

    class Stopping:
        """The store, refusing its third change (the delete)."""

        def __init__(self, inner):
            self.inner, self.n = inner, 0

        def __getattr__(self, name):
            return getattr(self.inner, name)

        def change(self, sql, parameters=None):
            self.n += 1
            if self.n == 3:
                raise ah.StoreError("stopped")
            return self.inner.change(sql, parameters)

    r = ops.correct_history(db, zat, commit=True, store=Stopping(store))
    assert not r.ok and "Correct again to finish it" in r.problems[0]
    assert ops.point_history(db, zat).corrections[0].state == "failed"
    again = ops.correct_history(db, zat, commit=True, store=store)
    assert again.ok and again.correction == r.correction and "was finished" in again.note
    rows = _store_rows(real, zat)
    assert len(rows) == 300  # nothing twice, nothing scaled twice
    assert [v for _, v, _ in rows] == pytest.approx([v / 10 for v in values])
    assert ops.point_history(db, zat).corrections[0].state == "done"


@needs_store
def test_filled_samples_stop_a_correction(real):  # noqa: F811
    from plenum.ops import quality_fix
    from tests.test_quality import _found

    db, store, b, zat = real["db"], real["store"], real["building"], real["zat"]
    values = [700.0 + (i % 5) for i in range(1800)]
    _series(db, zat, values, skip=range(600, 610))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    _, fs = _found(real, since=START)
    gap = next(f for f in fs if f.kind == "missing")
    assert quality_fix.fill(db, gap.id, "line", by="sam", commit=True, store=store).ok
    assert ops.adjust_point(db, zat, divide=10, commit=True).ok
    assert pub.publish(db, "points", b, commit=True, store=store).committed
    r = ops.correct_history(db, zat, commit=True, store=store)
    assert not r.ok and "filled or excluded on Data quality" in r.problems[0]


def test_a_correction_is_found_by_its_id(bound):  # noqa: F811
    """The record alone, with no store: undoing one that is already undone."""
    db, zat = bound["db"], bound["zat"]
    with db.cursor() as cur:
        cur.execute(
            "insert into point_history_correction (point_id, building_id, since_ts, through_ts, "
            "stamp, setting, was, state) values (%s, %s, '1970-01-01', '2026-12-01', now(), "
            "'{}', '[]', 'undone') returning id::text",
            (zat, bound["building"]),
        )
        cid = cur.fetchone()[0]
    db.commit()
    r = ops.undo_history(db, cid, store=bound["store"])
    assert r.problems == ["that correction was already undone"]
    assert r.point == "Zone Air Temperature Sensor"
