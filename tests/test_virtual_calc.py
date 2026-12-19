"""0.21.0: virtual points worked out in the store (ops/virtual_calc.py).
These need a real store: the calculation is the store's."""

import datetime as dt

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import quality, quality_fix, stream, virtual_calc
from tests.test_point_data import _samples, _topic, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import (  # noqa: F401  (fixtures)
    NOW,
    START,
    _at,
    _found,
    _go,
    _series,
    _wiggle,
    needs_store,
    real,
)

ZAT = "Zone Air Temperature Sensor"
ZSP = "Zone Air Temperature Setpoint"
CLS = "brick:Zone_Air_Temperature_Sensor"


def test_how_old_an_input_may_be():
    assert virtual_calc.limit_s(300, 300, None) == 900  # three steps
    assert virtual_calc.limit_s(300, 3600, None) == 7200  # an hourly input in a 5 minute point
    assert virtual_calc.limit_s(60, None, 900) == 1170  # sent on change: its heartbeat and a bit


def _make(w, text=f"[{ZAT}] - [{ZSP}]", name="Zone Temperature Error", **kw):
    r = ops.set_virtual_point(
        w["db"], owner=w["vav"], brick_class=CLS, name=name, unit="°F", formula=text,
        step_s=60, by="sam", commit=True, **kw,
    )  # fmt: skip
    assert r.ok, r.problems
    return r.target.id


def _rows(w, point):
    got = w["store"].query(
        "SELECT ts, val_num, quality, source FROM {db}.point_data "
        "WHERE point_id = {p:UUID} ORDER BY ts, sent_at",
        {"p": point},
    )
    return [(quality._naive(t), v, q, s) for t, v, q, s in got]


def _calc(w):
    r = virtual_calc.run(w["db"], store=w["store"])
    assert r.ok and not any(p.error for p in r.points), r
    return {p.name: p for p in r.points}


def _state(w, pid):
    return ops.virtual_points(w["db"], point=pid).points[0]


@needs_store
def test_a_virtual_point_is_worked_out_from_its_inputs(real):  # noqa: F811
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    values = _wiggle(1800)
    _series(db, zat, values)
    _series(db, zsp, [72.0] * 1800)
    err = _make(real)
    twice = _make(real, "[Zone Temperature Error] * 2", name="Twice The Error")
    _go(real)  # starts the building's point data, which publishes its points
    done = _calc(real)
    assert done["Zone Temperature Error"].samples == 1800
    assert done["Zone Temperature Error"].caught_up
    rows = _rows(real, err)
    assert [t for t, *_ in rows] == [_at(i) for i in range(1800)]  # one a minute, each once
    assert [v for _, v, _, _ in rows] == pytest.approx([v - 72.0 for v in values])
    assert {(q, s) for _, _, q, s in rows} == {(None, "calculated")}
    # a virtual point that reads a virtual point follows it in the same run
    assert [v for _, v, _, _ in _rows(real, twice)] == pytest.approx(
        [2 * (v - 72.0) for v in values]
    )
    assert _state(real, err).state == "up to date"
    # a second run with nothing new adds nothing
    assert _calc(real)["Zone Temperature Error"].samples == 0
    assert len(_rows(real, err)) == 1800
    # the inputs are untouched
    assert len(_rows(real, zat)) == 1800


@needs_store
def test_the_run_after_the_stream_opens_the_store_itself(real, monkeypatch):  # noqa: F811
    """0.40.3: the stream calls `run` with no store, and it opens one. That
    path looked for `open_store` in a module that does not have it, so no
    virtual point was ever worked out outside a test."""
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    values = _wiggle(1800)
    _series(db, zat, values)
    _series(db, zsp, [72.0] * 1800)
    err = _make(real)
    _go(real)
    opened = []
    monkeypatch.setattr(
        pub, "open_store", lambda conn, actor=None: opened.append(actor) or real["store"]
    )
    monkeypatch.setattr(real["store"], "close", lambda: None)
    r = virtual_calc.run(db)
    assert r.ok and not any(p.error for p in r.points), r
    assert opened == ["virtual"]
    assert [v for _, v, _, _ in _rows(real, err)] == pytest.approx([v - 72.0 for v in values])


@needs_store
def test_a_missing_input_is_a_gap_that_closes_when_it_is_filled(real):  # noqa: F811
    db, store, zat = real["db"], real["store"], real["zat"]
    values = _wiggle(1800)
    _series(db, zat, values, skip=range(600, 610))
    _series(db, real["zsp"], [72.0] * 1800)
    err = _make(real)
    _go(real)
    _calc(real)
    rows = _rows(real, err)
    # the last value holds for three steps, then there is no row, not a guess
    gone = {_at(i) for i in range(603, 610)}
    assert len(rows) == 1793 and not gone & {t for t, *_ in rows}
    assert rows[600][1] == pytest.approx(values[599] - 72.0)
    # the finding is on the input; filling it there closes the gap here
    gap = next(f for f in _found(real, since=START)[1] if f.kind == "missing")
    assert quality_fix.fill(db, gap.id, "line", by="sam", commit=True, store=store).ok
    _calc(real)
    rows = _rows(real, err)
    assert len(rows) == 1800
    marked = [t for t, _, q, _ in rows if q == "estimated"]
    assert marked == [_at(i) for i in range(600, 610)]  # worked out from an estimate
    assert all(q is None for t, _, q, _ in rows if t not in set(marked))
    # and undoing the fill opens it again
    assert quality_fix.undo(db, finding_id=gap.id, by="sam", commit=True, store=store).ok
    _calc(real)
    rows = _rows(real, err)
    assert len(rows) == 1793 and not gone & {t for t, *_ in rows}


def _late(w, point, values, first, now=NOW):
    """Samples of `point` from minute `first` reach Postgres and are sent."""
    _samples(w["db"], _topic(w["db"], point), values, start=_at(first))
    for _ in range(20):
        s = stream.stream(w["db"], store=w["store"], now=now)
        assert s.ok
        if s.buildings[0].caught_up:
            break
    return s.buildings[0]


@needs_store
def test_samples_that_come_late_are_picked_up(real):  # noqa: F811
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    values = _wiggle(1800)
    # the node that reads the temperature stops at minute 600; the setpoint's goes on
    _series(db, zat, values[:600])
    _series(db, zsp, [72.0] * 1800)
    err = _make(real)
    twice = _make(real, "[Zone Temperature Error] * 2", name="Twice The Error")
    _go(real)
    _calc(real)
    rows = _rows(real, err)
    # the last value holds for three steps, then nothing: the point went on without it
    assert [t for t, *_ in rows] == [_at(i) for i in range(603)]
    assert _state(real, err).state == "up to date"
    # the node comes back and delivers what it kept: the stream says so to the
    # virtual point that reads it, and not to the one that reads that one
    sent = _late(real, zat, values[600:], 600)
    assert sent.rows == 1200 and sent.late == 1
    assert _calc(real)["Zone Temperature Error"].samples == 1200
    rows = _rows(real, err)
    assert [t for t, *_ in rows] == [_at(i) for i in range(1800)]  # each once
    # the three that were held from minute 599 are now the real ones
    assert [v for _, v, _, _ in rows] == pytest.approx([v - 72.0 for v in values])
    # what reads it follows on the next run
    _calc(real)
    assert [v for _, v, _, _ in _rows(real, twice)] == pytest.approx(
        [2 * (v - 72.0) for v in values]
    )
    # new samples, in the ordinary way, are not late: nothing is worked out twice
    later = NOW + dt.timedelta(hours=1)
    _samples(db, _topic(db, zsp), [72.0] * 10, start=_at(1800))
    sent = _late(real, zat, [71.0] * 10, 1800, now=later)
    assert sent.rows == 20 and sent.late == 0
    assert _calc(real)["Zone Temperature Error"].samples == 10
    assert len(_rows(real, err)) == 1810


@needs_store
def test_a_changed_formula_is_held_then_worked_out_again_from_the_start(real):  # noqa: F811
    db, store, b, zat = real["db"], real["store"], real["building"], real["zat"]
    values = _wiggle(600)
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 600)
    err = _make(real)
    _go(real)
    _calc(real)
    assert len(_rows(real, err)) == 600
    assert ops.set_virtual_point(db, err, formula=f"[{ZAT}] * 2", commit=True).ok
    assert _state(real, err).state == "held"
    # held: nothing is worked out, and what is in the store stays
    assert "Zone Temperature Error" not in _calc(real)
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    assert _state(real, err).state == "waiting"
    assert _calc(real)["Zone Temperature Error"].samples == 600
    rows = _rows(real, err)
    assert len(rows) == 600  # replaced, not added to
    assert [v for _, v, _, _ in rows] == pytest.approx([2 * v for v in values])
    # dividing by zero is no value, not infinity
    assert ops.set_virtual_point(db, err, formula=f"[{ZAT}] / ([{ZSP}] - 72)", commit=True).ok
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    assert _calc(real)["Zone Temperature Error"].samples == 0
    assert _rows(real, err) == []


@needs_store
def test_a_formula_that_cannot_be_read_stops_its_own_point_not_the_run(real):  # noqa: F811
    """0.45.1: on a live install a few kept formulas were longer than the
    calculation would read, and the first of them ended the whole run, every
    run: no virtual point was worked out any more. Now that point stops, says
    why, and the others are worked out."""
    db, zat = real["db"], real["zat"]
    values = _wiggle(600)
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 600)
    broken = _make(real, name="A Broken Sum")  # worked out before the others
    reads_it = _make(real, "[A Broken Sum] * 2", name="Twice The Broken Sum")
    err = _make(real)
    with db.cursor() as cur:  # as an older version kept it: past any bound
        cur.execute(
            "update virtual_point set formula = %s where point_id = %s",
            (f"[{ZAT}]" + " + 0" * 2600, broken),
        )
    db.commit()
    _go(real, 600)
    r = virtual_calc.run(db, store=real["store"])
    got = {p.name: p for p in r.points}
    assert got["Zone Temperature Error"].samples == 600 and not got["Zone Temperature Error"].error
    assert [v for _, v, _, _ in _rows(real, err)] == pytest.approx([v - 72.0 for v in values])
    why = "its formula cannot be read: a formula is at most 10,000 characters"
    assert got["A Broken Sum"].error == why
    assert (_state(real, broken).state, _state(real, broken).words) == ("stopped", why)
    # what reads it waits for it, and says so
    assert got["Twice The Broken Sum"].error == f"it reads A Broken Sum, which is stopped: {why}"
    assert _rows(real, reads_it) == []
    # the run says it too, for Diagnostics
    assert virtual_calc._run_said(r, {})["error"] == f"A Broken Sum: {why}"


def test_the_checks_run_after_the_stream_even_when_the_virtual_points_fail(db, monkeypatch):
    """0.45.1: `plenum publish stream` sends, works the virtual points out, then
    runs the checks. An error out of the virtual points ended the command,
    so the checks did not run while the send went on every five minutes."""
    from plenum.cli import main
    from tests.conftest import TEST_URL

    ran = []

    def fails(conn, **kw):
        raise RuntimeError("no virtual point today")

    def checks(conn, **kw):
        ran.append(1)
        return quality.RunResult()

    monkeypatch.setattr(stream, "stream", lambda conn, budget_s=None: stream.StreamResult())
    monkeypatch.setattr(virtual_calc, "run", fails)
    monkeypatch.setattr(quality, "run", checks)
    assert main(["--database-url", TEST_URL, "publish", "stream"]) == 1
    assert ran == [1]


@needs_store
def test_a_long_sum_of_meters_with_long_names_is_saved_and_worked_out(real):  # noqa: F811
    """0.45.1: twelve points of meters with long names, summed: well over the
    500 characters a formula had, and an ordinary thing to write."""
    db, zat = real["db"], real["zat"]
    values = _wiggle(300)
    _series(db, zat, values)
    long = "Submeter {} for the east wing tenant floors, distribution panel"
    for i in range(12):
        m = ops.add_equipment(db, long.format(i + 1), located_in=real["building"], commit=True)
        assert m.ok, m.problems
        r = ops.set_virtual_point(
            db, owner=m.target.id, brick_class=CLS, name=ZAT, formula=f"[VAV-201: {ZAT}]",
            step_s=60, commit=True,
        )  # fmt: skip
        assert r.ok, r.problems
    text = " + ".join(f"[{long.format(i + 1)}: {ZAT}]" for i in range(12))
    assert len(text) > 1000
    total = _make(real, text, name="Sum Of The Submeters")
    assert _state(real, total).formula == text
    _go(real, 300)
    done = _calc(real)
    assert done["Sum Of The Submeters"].samples == 300
    assert [v for _, v, _, _ in _rows(real, total)] == pytest.approx([12 * v for v in values])


@needs_store
def test_a_formula_is_seen_on_the_graph_before_it_is_saved(real):  # noqa: F811
    db, store = real["db"], real["store"]
    values = _wiggle(600)
    _series(db, real["zat"], values)
    _series(db, real["zsp"], [72.0] * 600)
    _go(real)
    p = virtual_calc.preview(db, real["vav"], f"[{ZAT}] - [{ZSP}]", step_s=60, store=store)
    assert p["ok"], p["problems"]
    assert (p["samples"], p["estimated"]) == (600, 0)
    assert len(p["values"]) <= 400 and p["values"][0][1] == pytest.approx(values[0] - 72.0)
    assert [i["name"] for i in p["inputs"]] == [ZAT, ZSP]
    assert all(i["values"] for i in p["inputs"])
    # nothing was written, and nothing was made
    assert ops.virtual_points(db).points == []
    bad = virtual_calc.preview(db, real["vav"], "[No Such Point] + 1", store=store)
    assert not bad["ok"] and "there is no point" in bad["problems"][0]
