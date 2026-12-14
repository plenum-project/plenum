"""0.20.5: data quality, fix (docs/data-quality.md, Ways to fill).

Fills and exclusions are the one thing that changes samples in the store,
so this needs a real ClickHouse and is skipped without one. The building is
test_quality's."""

import datetime as dt

import pytest

from plenum.ops import quality, quality_fix
from plenum.publish import design
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import (  # noqa: F401  (fixture)
    START,
    _at,
    _found,
    _go,
    _look_again,
    _series,
    _wiggle,
    needs_store,
    real,
)


def _rows(w, point, where="1"):
    """(time, value, quality, source) of a point's rows in point_data."""
    got = w["store"].query(
        "SELECT ts, val_num, quality, source FROM {db}.point_data "  # noqa: S608
        f"WHERE point_id = {{p:UUID}} AND {where} ORDER BY ts",
        {"p": point},
    )
    return [(quality._naive(t), v, q, s) for t, v, q, s in got]


def _measured(w, point):
    got = w["store"].query(
        "SELECT ts, val_num FROM {db}.point_data_measured FINAL "
        "WHERE point_id = {p:UUID} ORDER BY ts",
        {"p": point},
    )
    return [(quality._naive(t), v) for t, v in got]


@pytest.fixture
def gap(real):  # noqa: F811
    """Ten samples of the temperature did not arrive; a spike; three at 900 °F."""
    values = _wiggle(1800)
    values[300] = 120.0
    values[400:403] = [900.0, 900.0, 900.0]
    _series(real["db"], real["zat"], values, skip=range(180, 190))
    _series(real["db"], real["zsp"], [72.0] * 1800)
    real["store"].change("DROP TABLE IF EXISTS {db}.point_data_measured")
    real["store"]._made.pop("point_data_measured", None)
    _go(real)
    real["by"] = {f.kind: f for f in _found(real, since=START)[1]}
    assert set(real["by"]) == {"missing", "spike", "range"}
    return real


@needs_store
def test_a_gap_is_filled_by_a_method_seen_first_and_taken_back(gap):
    db, zat, store = gap["db"], gap["zat"], gap["store"]
    miss = gap["by"]["missing"]
    p = quality_fix.preview(db, miss.id, store=store)
    assert p.ok, p.problems
    assert (p.samples, p.added, p.first_ts, p.last_ts) == (10, True, _at(180), _at(189))
    by = {m.method: m for m in p.methods}
    assert (by["line"].usable, by["hold"].usable) == (True, True)
    assert by["manual"].why_not == "give the value"
    assert by["spread"].why_not == "this point is not a running total"
    assert p.suggested == "line"  # a short gap in a sensor
    before, after = p.before[1], p.after[1]
    assert by["hold"].first == by["hold"].last == before
    assert len(by["line"].values) == 10
    assert before != after and min(before, after) < by["line"].first < max(before, after)
    assert _rows(gap, zat, "quality IS NOT NULL") == []  # a preview writes nothing
    # a dry run says what would happen, and writes nothing
    dry = quality_fix.fill(db, miss.id, "line", by="sam", store=store)
    assert dry.ok and not dry.committed and "would be added" in dry.note
    assert _rows(gap, zat, "quality IS NOT NULL") == []
    r = quality_fix.fill(db, miss.id, "line", by="sam", note="short", commit=True, store=store)
    assert r.ok and r.committed and r.samples == 10 and r.correction
    est = _rows(gap, zat, "quality IS NOT NULL")
    assert [t for t, *_ in est] == [_at(m) for m in range(180, 190)]
    assert {(q, s) for _, _, q, s in est} == {("estimated", "generated")}
    assert [round(v, 6) for _, v, _, _ in est] == [round(v, 6) for _, v in by["line"].values]
    assert len(_rows(gap, zat)) == 1800
    # it is decided, and the checks neither take it away nor find the fill
    again = _go(gap)
    assert again.buildings[0].found == 0
    _look_again(gap)
    all_ = _found(gap, since=START, outcome="all")[1]
    got = next(f for f in all_ if f.kind == "missing")
    assert (got.outcome, got.outcome_words, got.method) == ("fill", "Filled", "Straight line")
    assert (got.correction, got.decided_by, got.note) == (r.correction, "sam", "short")
    assert len(all_) == 3
    assert "missing" not in {f.kind for f in _found(gap, since=START)[1]}
    # "cleaned" lists what changed samples in the store: the filled and the excluded
    assert [f.id for f in _found(gap, since=START, outcome="cleaned")[1]] == [miss.id]
    s = quality.series(db, zat, _at(170), _at(200), store=store)
    assert s.corrected == [[_at(180).isoformat(), _at(189).isoformat(), "estimated"]]
    # twice is refused
    two = quality_fix.fill(db, miss.id, "hold", commit=True, store=store)
    assert two.problems == [
        "this finding already has a correction here (straight line): undo it first"
    ]
    assert quality.decide(db, [miss.id], "dismiss", commit=True, store=store).problems
    # the history, and undo
    h = quality_fix.corrections(db, gap["building"])
    assert [(c.words, c.samples, c.added, c.state, c.made_by) for c in h.corrections] == [
        ("Straight line", 10, True, "done", "sam")
    ]
    u = quality_fix.undo(db, correction_id=r.correction, by="ana", commit=True, store=store)
    assert u.ok and u.committed and u.samples == 10
    assert _rows(gap, zat, "quality IS NOT NULL") == [] and len(_rows(gap, zat)) == 1790
    h = quality_fix.corrections(db, gap["building"]).corrections[0]
    assert (h.state, h.undone_by) == ("undone", "ana")
    _look_again(gap)
    back = next(f for f in _found(gap, since=START)[1] if f.kind == "missing")
    assert (back.id, back.outcome, back.correction) == (miss.id, None, None)
    assert not quality_fix.undo(db, correction_id=r.correction, commit=True, store=store).ok


@needs_store
def test_bad_samples_are_replaced_and_what_was_measured_is_kept(gap):
    db, zat, store = gap["db"], gap["zat"], gap["store"]
    hot, spike = gap["by"]["range"], gap["by"]["spike"]
    p = quality_fix.preview(db, hot.id, value=71.0, store=store)
    assert (p.samples, p.added) == (3, False)
    assert {m.method: m.usable for m in p.methods} == {
        "manual": True,
        "hold": True,
        "line": True,
        "spread": False,
        "typical": False,  # the store holds 30 hours, not weeks
        "similar": False,  # no other point was named
        "file": False,  # no file was given
    }
    good = p.before[1]
    r = quality_fix.fill(db, hot.id, "hold", by="sam", commit=True, store=store)
    assert r.ok and r.committed, r.problems
    assert "put over the measured ones" in r.note
    at = f"ts >= '{_at(400)}' AND ts <= '{_at(402)}'"
    assert [(v, q) for _, v, q, _ in _rows(gap, zat, at)] == [(good, "estimated")] * 3
    assert _measured(gap, zat) == [(_at(m), 900.0) for m in (400, 401, 402)]
    assert len(_rows(gap, zat)) == 1790  # one row a sample, still
    # the spike, by a value given
    assert not quality_fix.fill(db, spike.id, "manual", commit=True, store=store).ok
    m = quality_fix.fill(db, spike.id, "manual", value=70.4, by="sam", commit=True, store=store)
    assert m.ok and m.samples == 1
    assert [(v, q) for _, v, q, _ in _rows(gap, zat, f"ts = '{_at(300)}'")] == [(70.4, "estimated")]
    # nothing is found in what was put there, and nothing is lost
    _look_again(gap)
    all_ = _found(gap, since=START, outcome="all")[1]
    assert sorted((f.kind, f.outcome) for f in all_) == [
        ("missing", None),
        ("range", "fill"),
        ("spike", "fill"),
    ]
    # taken back through the finding: the measured values are there again, once
    back = quality.decide(db, [hot.id], "open", by="sam", commit=True, store=store)
    assert back.ok and "undone" in back.note
    assert [(v, q) for _, v, q, _ in _rows(gap, zat, at)] == [(900.0, None)] * 3
    assert len(_rows(gap, zat)) == 1790
    # excluded: the rows stay, with no value
    ex = quality.decide(db, [hot.id], "exclude", note="sensor fault", by="sam", store=store)
    assert ex.ok and not ex.committed and "would be marked excluded" in ex.note
    assert [q for *_, q, _ in _rows(gap, zat, at)] == [None] * 3
    ex = quality.decide(db, [hot.id], "exclude", note="sensor fault", by="sam", commit=True,
                        store=store)  # fmt: skip
    assert ex.ok and ex.committed and ex.samples == 3
    assert [(v, q, s) for _, v, q, s in _rows(gap, zat, at)] == [(None, "excluded", "device")] * 3
    _look_again(gap)  # a row with no value is not "not a number"
    all_ = _found(gap, since=START, outcome="all")[1]
    assert sorted((f.kind, f.outcome) for f in all_) == [
        ("missing", None),
        ("range", "exclude"),
        ("spike", "fill"),
    ]
    words = [c.words for c in quality_fix.corrections(db, gap["building"]).corrections]
    assert words == ["Excluded", "Manual value", "Hold last good value"]
    u = quality_fix.undo(db, finding_id=hot.id, commit=True, store=store)
    assert u.ok and [(v, q) for _, v, q, _ in _rows(gap, zat, at)] == [(900.0, None)] * 3


@needs_store
def test_what_cannot_be_corrected_says_why(real):  # noqa: F811
    db, zat, store = real["db"], real["zat"], real["store"]
    # the sensor freezes and is still frozen; the setpoint's gap has ended
    _series(db, zat, _wiggle(240) + [71.3] * 1560)
    _series(db, real["zsp"], [72.0] * 1800, skip=range(180, 190))
    _go(real)
    by = {f.kind: f for f in _found(real, since=START)[1]}
    flat, miss = by["flatline"], by["missing"]
    going = quality_fix.fill(db, flat.id, "hold", commit=True, store=store)
    assert "still going on" in going.problems[0]
    assert "still going on" in quality.decide(db, [flat.id], "exclude", store=store).problems[0]
    assert not quality_fix.preview(db, flat.id, store=store).ok
    no = quality_fix.exclude(db, miss.id, commit=True, store=store)
    assert no.problems == [
        "a missing finding has no samples to exclude: fix it at the source, or fill it"
    ]
    assert quality_fix.fill(db, miss.id, "nope", store=store).problems
    assert quality_fix.fill(db, "not-an-id", "hold", store=store).problems
    assert quality_fix.undo(db, finding_id=miss.id, commit=True, store=store).problems == [
        "there is no correction to undo there"
    ]
    # a setpoint changes rarely: holding the last value is what Plenum would start with
    assert quality_fix.preview(db, miss.id, store=store).suggested == "hold"


@needs_store
def test_a_range_excluded_before_is_marked_by_the_next_run(gap):
    db, zat, store = gap["db"], gap["zat"], gap["store"]
    hot = gap["by"]["range"]
    with db.cursor() as cur:  # as 0.20.3 left it: said, and the store untouched
        cur.execute(
            "update quality_finding set outcome = 'exclude', decided_by = 'sam', "
            "decided_at = now() where id = %s",
            (hot.id,),
        )
    db.commit()
    assert quality.run(db, store=store).ok
    at = f"ts >= '{_at(400)}' AND ts <= '{_at(402)}'"
    assert [(v, q) for _, v, q, _ in _rows(gap, zat, at)] == [(None, "excluded")] * 3
    c = quality_fix.corrections(db, gap["building"]).corrections
    assert [(x.words, x.made_by, x.state) for x in c] == [("Excluded", "sam", "done")]
    assert quality.run(db, store=store).ok  # once
    assert len(quality_fix.corrections(db, gap["building"]).corrections) == 1


def _f(**kw):
    return quality_fix._Finding("f", "b", "p", "counter", START, START, None, **kw)


def test_a_counter_is_spread_to_the_exact_total():
    step = dt.timedelta(minutes=15)
    t = quality_fix._Target(
        times=[START + i * step for i in (1, 2, 3)],
        before=(START, 100.0),
        after=(START + 4 * step, 140.0),
    )
    meter = _f(counter=True)
    assert quality_fix._values("spread", meter, t, None) == ([110.0, 120.0, 130.0], None)
    assert quality_fix._values("hold", meter, t, None)[0] == [100.0] * 3
    assert quality_fix._values("line", meter, t, None)[1].startswith("this point is a running")
    assert quality_fix._values("spread", _f(), t, None)[1] == "this point is not a running total"
    assert quality_fix._suggest(meter, t, {"spread", "hold", "manual"}) == "spread"
    # it rolled over at 1,000 inside the range: 40 before the place, 20 after
    t.before, t.after = (START, 960.0), (START + 4 * step, 20.0)
    assert quality_fix._values("spread", _f(counter=True, rolls=1000.0), t, None)[0] == [
        975.0,
        990.0,
        5.0,
    ]
    assert "rolls over" in quality_fix._values("spread", meter, t, None)[1]
    # nothing good after yet: only what needs no end
    t.after = None
    assert quality_fix._values("spread", meter, t, None)[1].startswith("there is no good sample")
    assert quality_fix._values("manual", meter, t, 5.0)[0] == [5.0] * 3
    assert quality_fix._values("manual", meter, t, float("nan"))[0] is None


def test_the_store_design_keeps_what_was_measured():
    assert design.POINT_DATA_MEASURED.column_names == design.POINT_DATA.column_names
    assert design.POINT_DATA_MEASURED in design.APPEND_TABLES


@needs_store
def test_the_page_the_tools_and_the_shell_fill_the_same(gap, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    zat, b = gap["zat"], gap["building"]
    miss, spike, hot = (gap["by"][k].id for k in ("missing", "spike", "range"))
    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: gap["store"])
    monkeypatch.setattr(gap["store"], "close", lambda: None)
    go = {"finding": miss, "method": "line", "commit": True}
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        p = viewer.get("/api/quality/preview", params={"finding": miss}).json()
        assert (p["samples"], p["suggested"]) == (10, "line")
        # writing to the store is an operator's
        assert viewer.post("/api/quality/fill", json=go).status_code == 403
        assert viewer.post("/api/quality/undo", json={"finding": miss}).status_code == 403
    with signed_in(build_app(TEST_URL), "operator") as operator:
        r = operator.post("/api/quality/fill", json=go).json()
        assert r["committed"] and r["samples"] == 10
        h = operator.get("/api/quality/corrections", params={"building": b}).json()
        assert [(c["words"], c["made_by"]) for c in h["corrections"]] == [
            ("Straight line", "test-operator")
        ]
        s = operator.get(
            "/api/quality/series",
            params={"point": zat, "start": _at(170).isoformat(), "end": _at(200).isoformat()},
        ).json()
        assert s["corrected"][0][2] == "estimated"
        undo = {"correction": r["correction"], "commit": True}
        assert operator.post("/api/quality/undo", json=undo).json()["committed"]

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            for name in ("preview_data_quality_fill", "data_quality_corrections"):
                assert listed[name].annotations.read_only_hint is True
            for name in ("fill_data_quality", "undo_data_quality_correction"):
                assert listed[name].annotations.read_only_hint is False
                assert "commit" in listed[name].input_schema["properties"]
            r = await c.call_tool("preview_data_quality_fill", {"finding": spike, "value": 70.5})
            assert [m["usable"] for m in r.structured_content["methods"]][:3] == [True] * 3
            say = {"finding": spike, "method": "manual", "value": 70.5}
            r = await c.call_tool("fill_data_quality", say)
            assert not r.structured_content["committed"]
            r = await c.call_tool("fill_data_quality", {**say, "commit": True})
            assert r.structured_content["committed"]
            r = await c.call_tool("data_quality_corrections", {"building": b})
            assert [x["state"] for x in r.structured_content["corrections"]] == ["done", "undone"]
            r = await c.call_tool(
                "undo_data_quality_correction", {"finding": spike, "commit": True}
            )
            assert r.structured_content["committed"]

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["quality", "preview", hot, "--value", "71"]) == 0
    out = capsys.readouterr().out
    assert "3 measured samples would be replaced" in out and "hold    Hold last good value" in out
    assert cli.main(["quality", "fill", hot, "hold"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["quality", "fill", hot, "hold", "--commit"]) == 0
    assert "to undo it: plenum quality undo" in capsys.readouterr().out
    assert cli.main(["quality", "history", b]) == 0
    out = capsys.readouterr().out
    assert "Hold last good value, 3 samples replaced" in out and "[undone by agent]" in out
    assert cli.main(["quality", "list", b, "--since", "2026-12-01", "--outcome", "fill"]) == 0
    assert "[Filled]" in capsys.readouterr().out
    assert cli.main(["quality", "undo", hot, "--finding", "--commit"]) == 0
    assert "1 correction undone (3 samples)" in capsys.readouterr().out
    assert _rows(gap, zat, "quality IS NOT NULL") == []


# --- 0.34.1: many findings at once, each by Plenum's suggestion ------------------


@pytest.fixture
def together(real):  # noqa: F811
    """Both points lose the same six minutes (what an outage is, small); the
    temperature also has a three hour gap and a spike."""
    values = _wiggle(1800)
    values[300] = 120.0
    _series(real["db"], real["zat"], values, skip={*range(500, 506), *range(900, 1080)})
    _series(real["db"], real["zsp"], [72.0] * 1800, skip=range(500, 506))
    _go(real)
    found = _found(real, since=START)[1]
    real["gaps"] = [f for f in found if f.kind == "missing" and _at(499) <= f.started_at < _at(510)]
    real["all"] = found
    assert len(real["gaps"]) == 2 and len(found) == 4
    return real


@needs_store
def test_an_outage_is_filled_in_one_go_and_taken_back_in_one(together, monkeypatch):
    from plenum.ops import quality_auto

    w = together
    db, store, b, zat, zsp = w["db"], w["store"], w["building"], w["zat"], w["zsp"]
    ids = [f.id for f in w["gaps"]]
    # what each would get one at a time: the sensor a line, the setpoint a hold
    alone = {f.point_id: quality_fix.preview(db, f.id, store=store) for f in w["gaps"]}
    assert (alone[zat].suggested, alone[zsp].suggested) == ("line", "hold")
    # the count first: nothing is written
    dry = quality_fix.fill_suggested(db, ids=ids, store=store)
    assert dry.ok and not dry.committed and dry.batch is None
    assert (dry.asked, dry.findings, dry.points, dry.samples) == (2, 2, 2, 12)
    assert dry.by_method == {"Straight line": 1, "Hold last good value": 1} and dry.left == {}
    assert "2 points would be filled with Plenum's suggestion" in dry.note
    assert _rows(w, zat, "quality IS NOT NULL") == [] and not quality_fix.corrections(db, b).batches
    # every finding of the building: the long gap has no suggestion, the rest do
    every = quality_fix.fill_suggested(db, ids=[f.id for f in w["all"]], store=store)
    assert every.findings == 3 and every.left == {"Plenum has no suggestion for it": 1}
    assert every.left_points == 1
    # a critical point is left for a person
    assert quality_auto.set_critical(db, point=zsp, critical=True, by="sam", commit=True).ok
    dry = quality_fix.fill_suggested(db, ids=ids, store=store)
    assert (dry.findings, dry.left) == (1, {"a critical point": 1})
    # unless the person, having seen that, says to fill it too
    dry = quality_fix.fill_suggested(db, ids=ids, include_critical=True, store=store)
    assert (dry.findings, dry.critical, dry.left) == (2, 1, {})
    assert "1 of them is on a critical point" in dry.note
    assert quality_auto.set_critical(db, point=zsp, remove=True, commit=True).removed
    # said without ids: the building, and when they began
    when = {"building": b, "since": _at(495).isoformat(), "until": _at(510).isoformat()}
    assert quality_fix.fill_suggested(db, **when, store=store).findings == 2
    assert quality_fix.fill_suggested(db, **when, kind="spike", store=store).asked == 0
    assert "since and until" in quality_fix.fill_suggested(db, building=b, store=store).problems[0]
    assert quality_fix.fill_suggested(db, ids=["no"], store=store).problems
    assert quality_fix.fill_suggested(db, store=store).problems
    # filled: the same values as one at a time, under one batch
    did = quality_fix.fill_suggested(
        db, ids=ids, by="sam", note="node restart", commit=True, store=store
    )
    assert did.ok and did.committed and did.batch and (did.findings, did.samples) == (2, 12)
    assert "One undo takes it all back" in did.note
    for point, how in ((zat, "line"), (zsp, "hold")):
        rows = _rows(w, point, "quality IS NOT NULL")
        assert [(t, q, s) for t, _, q, s in rows] == [
            (_at(m), "estimated", "generated") for m in range(500, 506)
        ]
        m = next(x for x in alone[point].methods if x.method == how)
        assert [v for _, v, _, _ in rows] == pytest.approx([v for _, v in m.values])
    listed, found = _found(w, since=START, outcome="cleaned")
    assert [(f.outcome, f.batch, f.decided_by, f.note) for f in found] == [
        ("fill", did.batch, "sam", "node restart")
    ] * 2
    h = quality_fix.corrections(db, b)
    assert h.corrections == [] and len(h.batches) == 1
    one = h.batches[0]
    assert (one.id, one.findings, one.points, one.samples, one.live) == (did.batch, 2, 2, 12, 2)
    assert one.methods == {"Straight line": 1, "Hold last good value": 1} and one.made_by == "sam"
    assert one.words.startswith("2 points filled together with Plenum's suggestion")
    # asked again, there is nothing left to fill
    again = quality_fix.fill_suggested(db, ids=ids, commit=True, store=store)
    assert not again.committed and again.left == {"already decided": 2}
    # one undo takes the whole of it back
    dry = quality_fix.undo(db, batch=did.batch, store=store)
    assert (dry.corrections, dry.samples, dry.committed) == (2, 12, False)
    back = quality_fix.undo(db, batch=did.batch, by="lee", commit=True, store=store)
    assert back.ok and back.committed and "2 findings are undecided again" in back.note
    assert _rows(w, zat, "quality IS NOT NULL") == [] == _rows(w, zsp, "quality IS NOT NULL")
    assert len(_rows(w, zat)) == 1800 - 186 and len(_rows(w, zsp)) == 1794
    one = quality_fix.corrections(db, b).batches[0]
    assert (one.live, one.undone_by) == (0, "lee")
    assert [f.outcome for f in _found(w, since=START)[1] if f.id in ids] == [None, None]
    # a set at a time or a finding at a time, the store ends the same
    monkeypatch.setattr(quality_fix, "_IDS", 1)
    did = quality_fix.fill_suggested(db, ids=ids, by="sam", commit=True, store=store)
    assert did.committed and len(_rows(w, zat, "quality IS NOT NULL")) == 6
    # undone from the list (decide, open), all of them together
    r = quality.decide(db, ids, "open", by="lee", commit=True, store=store)
    assert r.ok and r.samples == 12 and _rows(w, zsp, "quality IS NOT NULL") == []
    # a spike goes with the rest: its measured sample is kept and comes back
    spike = next(f for f in w["all"] if f.kind == "spike")
    did = quality_fix.fill_suggested(db, ids=[*ids, spike.id], by="sam", commit=True, store=store)
    assert did.committed and did.findings == 3 and _measured(w, zat) == [(_at(300), 120.0)]
    assert (
        quality_fix.undo(db, batch=did.batch, by="lee", commit=True, store=store).corrections == 3
    )
    assert _rows(w, zat, "quality IS NOT NULL") == []
    assert (_at(300), 120.0, None) in [(t, v, q) for t, v, q, _ in _rows(w, zat)]


@needs_store
def test_the_count_of_automatic_cleaning_speaks_in_events(together):
    from plenum.ops import quality_auto as qa

    w = together
    db, store = w["db"], w["store"]
    on = {"on": True, "missing": True, "spike": True}
    young = qa.set_auto(db, **on, store=store, now=START + dt.timedelta(days=10)).would
    assert young.findings == 0 and young.left == {"the point is not established yet": 4}
    # four findings, three things that happened: the six minutes both points lost are one
    assert (young.left_outages, young.left_events, young.left_points) == (0, 3, 2)
    assert young.left_in["the point is not established yet"] == {
        "findings": 4,
        "outages": 0,
        "events": 3,
        "points": 2,
    }
    assert young.words == (
        "The next check would clean nothing. Left for you: 3 events, on 2 points. That is "
        "3 events on points that are too new (4 problems on 2 points)."
    )
    old = qa.set_auto(db, **on, store=store, now=START + dt.timedelta(days=40)).would
    assert (old.findings, old.events, old.left_events) == (3, 2, 1)
    assert old.words.startswith("The next check would clean 2 events: 3 problems on 2 points.")
    assert "1 event longer than the limit (1 problem on 1 point)" in old.words


@needs_store
def test_the_page_the_tools_and_the_shell_fill_an_outage_the_same(together, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    w = together
    b, ids = w["building"], [f.id for f in w["gaps"]]
    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: w["store"])
    monkeypatch.setattr(w["store"], "close", lambda: None)
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        assert viewer.post("/api/quality/fill-suggested", json={"ids": ids}).status_code == 403
    with signed_in(build_app(TEST_URL), "operator") as operator:
        dry = operator.post("/api/quality/fill-suggested", json={"ids": ids}).json()
        assert (dry["points"], dry["committed"], dry["batch"]) == (2, False, None)
        both = {"ids": ids, "include_critical": True}
        assert operator.post("/api/quality/fill-suggested", json=both).json()["critical"] == 0
        r = operator.post("/api/quality/fill-suggested", json={"ids": ids, "commit": True}).json()
        assert r["committed"] and r["points"] == 2
        h = operator.get("/api/quality/corrections", params={"building": b}).json()
        assert h["corrections"] == [] and h["batches"][0]["made_by"] == "test-operator"
        undo = {"batch": r["batch"], "commit": True}
        assert operator.post("/api/quality/undo", json=undo).json()["committed"]

    when = {"building": b, "since": _at(495).isoformat(), "until": _at(510).isoformat()}

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            tool = listed["fill_data_quality_suggested"]
            assert tool.annotations.read_only_hint is False
            assert "commit" in tool.input_schema["properties"]
            assert "include_critical" in tool.input_schema["properties"]
            assert "batch" in listed["undo_data_quality_correction"].input_schema["properties"]
            r = await c.call_tool("fill_data_quality_suggested", when)
            assert not r.structured_content["committed"] and r.structured_content["points"] == 2
            r = await c.call_tool("fill_data_quality_suggested", {**when, "commit": True})
            batch = r.structured_content["batch"]
            assert r.structured_content["committed"] and batch
            r = await c.call_tool("data_quality_corrections", {"building": b})
            assert [x["live"] for x in r.structured_content["batches"]] == [2, 0]
            r = await c.call_tool("undo_data_quality_correction", {"batch": batch, "commit": True})
            assert r.structured_content["committed"]

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    said = ["--since", when["since"], "--until", when["until"]]
    assert cli.main(["quality", "fill-all", b, *said, "--include-critical"]) == 0
    assert "2 points would be filled" in capsys.readouterr().out
    assert cli.main(["quality", "fill-all", b, *said, "--kind", "missing"]) == 0
    out = capsys.readouterr().out
    assert "2 points would be filled with Plenum's suggestion" in out and "dry run" in out
    assert cli.main(["quality", "fill-all", b, *said, "--commit"]) == 0
    out = capsys.readouterr().out
    assert "to undo it all: plenum quality undo" in out
    batch = out.split("plenum quality undo ")[1].split()[0]
    assert cli.main(["quality", "history", b]) == 0
    out = capsys.readouterr().out
    assert "2 points filled together with Plenum's suggestion" in out and "undo with --batch" in out
    assert cli.main(["quality", "undo", batch, "--batch", "--commit"]) == 0
    assert "2 corrections undone (12 samples)" in capsys.readouterr().out
    assert _rows(w, w["zat"], "quality IS NOT NULL") == []


# --- 0.35.0: three more ways to fill ----------------------------------------------


class _Kept:
    """A store that answers `_read` from samples kept here, by point."""

    def __init__(self, **points):
        self.points = points

    def query(self, sql, args):
        spans = [
            (dt.datetime.fromisoformat(args[f"a{i}"]), dt.datetime.fromisoformat(args[f"t{i}"]))
            for i in range(len(args) // 2)
        ]
        return [
            (at, v)
            for at, v in self.points.get(args["p"], [])
            if any(a <= at <= b for a, b in spans)
        ]


def _hours(first, n):
    """A target of n samples a quarter hour apart, with a good one either side."""
    step = dt.timedelta(minutes=15)
    return step, [first + i * step for i in range(n)]


def test_a_typical_day_is_the_middle_of_the_last_four_weeks():
    first = dt.datetime(2026, 11, 30, 12, 0)
    step, times = _hours(first, 8)
    week = dt.timedelta(days=7)
    # the same quarter hours in each of the four weeks before: 60, 61, 62 and a wild 90
    levels = {1: 60.0, 2: 61.0, 3: 62.0, 4: 90.0}
    kept = [
        (first + i * step - k * week, level + i)
        for k, level in levels.items()
        for i in range(-2, 10)
    ]
    f = _f(expect_s=900)
    f.point = "p"
    f.kind = "missing"
    t = quality_fix._Target(times=times, added=True)
    got, why = quality_fix._values("typical", f, t, None, _Kept(p=kept))
    # the middle of 60, 61, 62, 90 is 61.5: one wild week does not move it
    assert why is None and got == [61.5 + i for i in range(8)]
    # with a good sample either side, it is moved to meet them: 2 high before, 4 high after
    t.before, t.after = (first - step, 62.5), (first + 8 * step, 73.5)
    got, _ = quality_fix._values("typical", f, t, None, _Kept(p=kept))
    assert got[0] == pytest.approx(63.5) and got[-1] == pytest.approx(72.5)
    # one week of history is not enough, and a running total is never filled this way
    one = [(at, v) for at, v in kept if at > first - 10 * dt.timedelta(days=1)]
    assert "less than two weeks" in quality_fix._values("typical", f, t, None, _Kept(p=one))[1]
    total = _f(counter=True, expect_s=900)
    assert quality_fix._values("typical", total, t, None, _Kept())[1].startswith("this point is a")


def test_a_similar_point_fills_what_it_moved_with():
    first = dt.datetime(2026, 11, 30, 12, 0)
    step, times = _hours(first, 8)
    back = [first - i * step for i in range(1, 97)]  # the day before
    after = [first + i * step for i in range(0, 12)]
    wave = lambda at: 20 + 5 * ((at.hour * 4 + at.minute // 15) % 13)  # noqa: E731
    other = [(at, float(wave(at))) for at in sorted(back + after)]
    own = [(at, 3.0 + 2.0 * wave(at)) for at in sorted(back)]  # own = 3 + 2 * other
    f = _f(expect_s=900)
    f.point, f.kind = "p", "missing"
    t = quality_fix._Target(times=times, added=True)
    more = quality_fix.More(other="q")
    got, why = quality_fix._values("similar", f, t, None, _Kept(p=own, q=other), more)
    assert why is None and more.match == 1.0
    assert got == pytest.approx([3.0 + 2.0 * wave(at) for at in times])
    # a point that did not move teaches nothing; one that is not there cannot be read
    flat = [(at, 72.0) for at, _ in other]
    more = quality_fix.More(other="q")
    why = quality_fix._values("similar", f, t, None, _Kept(p=own, q=flat), more)[1]
    assert why.startswith("the two points do not move together closely enough (match 0.00")
    why = quality_fix._values("similar", f, t, None, _Kept(p=own), quality_fix.More(other="q"))[1]
    assert why.startswith("the two points have fewer than 20 good samples")
    short = [(at, v) for at, v in other if at < first + 3 * step]
    why = quality_fix._values("similar", f, t, None, _Kept(p=own, q=short), more)[1]
    assert why == "the other point has no good samples through the whole range"
    assert quality_fix._values("similar", f, t, None, _Kept(), None)[1] == "choose the other point"


def test_a_file_is_read_between_its_lines():
    first = dt.datetime(2026, 11, 30, 12, 0)
    step, times = _hours(first, 5)  # 12:00 to 13:00
    text = "time,value\n2026-11-30T04:00:00-08:00,10\n2026-11-30 05:00:00-08:00;20\n"
    series = quality_fix.read_series(text)
    assert series == [(first, 10.0), (first + 4 * step, 20.0)]
    f = _f(expect_s=900)
    t = quality_fix._Target(times=times, added=True)
    more = quality_fix.More(series=series)
    assert quality_fix._values("file", f, t, None, None, more) == (
        [10.0, 12.5, 15.0, 17.5, 20.0],
        None,
    )
    # times with no zone are read in the zone given, and refused without one
    assert quality_fix.read_series("2026-11-30 04:00,10", "America/Los_Angeles") == [(first, 10.0)]
    with pytest.raises(ValueError, match="has no zone"):
        quality_fix.read_series("2026-11-30 04:00,10")
    with pytest.raises(ValueError, match="not a time zone"):
        quality_fix.read_series("2026-11-30 04:00,10", "Mars/Olympus")
    with pytest.raises(ValueError, match="line 2: 'warm' is not a number"):
        quality_fix.read_series("2026-11-30T04:00Z,10\n2026-11-30T05:00Z,warm")
    # a file that stops short of the range says what it has to cover
    more = quality_fix.More(series=series[:1])
    why = quality_fix._values("file", f, t, None, None, more)[1]
    assert why.startswith("the file has no value near 3 of the range's 5 times")
    assert quality_fix._values("file", f, t, None, None, None)[1].startswith("give the file's")


@needs_store
def test_the_newer_ways_are_seen_first_written_and_taken_back(gap, capsys, monkeypatch, tmp_path):
    from plenum import cli
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, zat, zsp, store, b = gap["db"], gap["zat"], gap["zsp"], gap["store"], gap["building"]
    miss = gap["by"]["missing"].id
    p = quality_fix.preview(db, miss, store=store, similar=True)
    by = {m.method: m for m in p.methods}
    assert [m.method for m in p.methods] == list(quality_fix.METHODS)
    assert "less than two weeks" in by["typical"].why_not  # the store holds 30 hours
    # the setpoint is the equipment's other number point, and it never moved
    assert [(o.point_id, o.usable) for o in p.others] == [(zsp, False)]
    assert by["similar"].why_not.startswith("no other point of the same equipment moved")
    assert (p.suggested, p.hint) == ("line", None)
    # what Plenum cleans with by itself is the four first ways only
    assert len(quality_fix.preview(db, miss, store=store, basic=True).methods) == 4
    # two weeks of history at those minutes: 61 and 63, so a typical 62
    week, rows = dt.timedelta(days=7), []
    for k, level in ((1, 61.0), (2, 63.0)):
        for m in range(170, 200):
            at = quality_fix._utc(_at(m) - k * week)
            row = {"point_id": zat, "ts": at, "val_num": level, "source": "polled", "sent_at": at}
            rows.append(tuple(row.get(c) for c in quality_fix._COLS))
    store.append_rows(design.POINT_DATA, rows, dedupe=False)
    p = quality_fix.preview(db, miss, store=store)
    typical = next(m for m in p.methods if m.method == "typical")
    # moved to meet the good sample either side of the gap
    assert typical.usable and typical.first == pytest.approx(p.before[1], abs=0.05)
    assert typical.last == pytest.approx(p.after[1], abs=0.05)
    r = quality_fix.fill(db, miss, "typical", by="sam", commit=True, store=store)
    assert r.ok and r.committed and r.samples == 10
    est = _rows(gap, zat, f"quality IS NOT NULL AND ts >= '{_at(0)}'")
    assert [round(v, 6) for _, v, _, _ in est] == [round(v, 6) for _, v in typical.values]
    h = quality_fix.corrections(db, b).corrections[0]
    assert (h.words, h.source) == ("Typical day", None)
    assert quality_fix.undo(db, correction_id=r.correction, commit=True, store=store).committed
    # a file, on the page: seen first, then written with its name kept
    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: store)
    monkeypatch.setattr(store, "close", lambda: None)
    series = [[_at(179).isoformat() + "Z", 50.0], [_at(190).isoformat() + "Z", 61.0]]
    with signed_in(build_app(TEST_URL), "operator") as operator:
        seen = operator.post("/api/quality/preview", json={"finding": miss, "series": series})
        filed = next(m for m in seen.json()["methods"] if m["method"] == "file")
        assert (filed["usable"], filed["first"], filed["last"]) == (True, 51.0, 60.0)
        go = {"finding": miss, "method": "file", "series": series, "source": "logger.csv"}
        r = operator.post("/api/quality/fill", json={**go, "commit": True}).json()
        assert r["committed"] and r["samples"] == 10
        h = operator.get("/api/quality/corrections", params={"building": b}).json()
        assert (h["corrections"][0]["words"], h["corrections"][0]["source"]) == (
            "From a file",
            "logger.csv",
        )
        undo = {"correction": r["correction"], "commit": True}
        assert operator.post("/api/quality/undo", json=undo).json()["committed"]
        bad = operator.post("/api/quality/fill", json={**go, "series": [["noon", 1.0]]}).json()
        assert bad["problems"][0].startswith("value 1 is not a time and a number")
    # and from the shell, with a file whose times say no zone
    path = tmp_path / "logger.csv"
    path.write_text("when,temp\n2026-12-02 08:57,50\n2026-12-02 09:08,61\n")
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["quality", "preview", miss, "--file", str(path)]) == 1
    assert "has no zone" in capsys.readouterr().err
    say = ["--file", str(path), "--tz", "UTC"]
    assert cli.main(["quality", "preview", miss, "--similar", *say]) == 0
    out = capsys.readouterr().out
    assert "file    From a file            51 to 60" in out and "moves with it: 0.00" in out
    assert cli.main(["quality", "fill", miss, "file", *say, "--commit"]) == 0
    assert "From a file. 10 estimated samples added to the gap" in capsys.readouterr().out
    assert quality_fix.corrections(db, b).corrections[0].source == "logger.csv"
    # a similar fill is refused when the other point teaches nothing
    assert cli.main(["quality", "undo", miss, "--finding", "--commit"]) == 0
    r = quality_fix.fill(db, miss, "similar", other=zsp, commit=True, store=store)
    assert r.problems[0].startswith("From a similar point: the two points do not move together")
