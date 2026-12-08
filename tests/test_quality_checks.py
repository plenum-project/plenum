"""0.20.6: the formula language and saved custom checks
(docs/data-quality.md, What Plenum misses)."""

import pytest

from plenum import formula
from plenum.ops import quality, quality_checks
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


def test_a_formula_is_arithmetic_and_comparisons_and_nothing_else():
    f = formula.parse("value>85")
    assert (f.text, f.refs, f.type) == ("value > 85", [], "bool")
    f = formula.parse("VALUE = 0 AND [supply  fan run status] = on")
    assert f.text == "value = 0 and [supply fan run status] = 1"
    assert f.refs == ["supply fan run status"]
    # one spelling for one meaning, and ( ) only where they change it
    assert formula.parse("(value + 1) * 2 > 3 or not (value < 0)").text == (
        "(value + 1) * 2 > 3 or not value < 0"
    )
    assert formula.parse("value - (previous - 1) > 0").text == "value - (previous - 1) > 0"
    assert formula.parse("abs(change) > 5 and seconds < 120").text == (
        "abs(change) > 5 and seconds < 120"
    )
    assert formula.parse("[A] > [B] and [a] < 3").refs == ["A", "B"]
    assert formula.parse("value * 9 / 5 + 32", want="number").type == "number"
    for bad, why in (
        ("", "empty"),
        ("value", "a condition is needed"),
        ("value > ", "stops short"),
        ("value > 1 2", "not expected"),
        ("valu > 1", "not something a formula can name"),
        ("value > 1; drop table x", "not understood"),
        ("value > 'x'", "not understood"),
        ("(value > 1", "not closed"),
        ("value and value > 1", "joins conditions"),
        ("(value > 1) + 1 > 0", "not a condition"),
        ("1 < value < 5", "two things at a time"),
        ("min(value) > 1", "min takes 2 values"),
        ("sleep(value) > 1", "not something a formula can name"),
        ("[a] + [b] + [c] + [d] > 0", "at most 3"),
        ("value > 1" + " " * 600 + "and value < 2", "at most 500"),
    ):
        with pytest.raises(formula.FormulaError, match=why):
            formula.parse(bad)
    with pytest.raises(formula.FormulaError, match="a value is needed"):
        formula.parse("value > 1", want="number")


def test_a_formula_reaches_the_store_as_columns_plenum_chose():
    f = formula.parse("value / [Flow] > 1e3 or not abs(change) <= max(previous, 2)")
    cols = {"value": "v", "previous": "pv", "change": "(v - pv)", "seconds": "dts"}
    sql = formula.store_sql(f.tree, cols, ["r0"])
    assert sql == ("(((v / nullIf(r0, 0)) > 1000.0) OR (NOT (abs((v - pv)) <= greatest(pv, 2.0))))")
    assert "Flow" not in sql
    assert formula.uses(f.tree, "change") and not formula.uses(f.tree, "seconds")


@needs_store
def test_a_saved_check_runs_with_the_five(real):  # noqa: F811
    db, zat, zsp, store = real["db"], real["zat"], real["zsp"], real["store"]
    values = _wiggle(1800)
    values[600:660] = [78.0 + (i % 5) * 0.1 for i in range(60)]  # an hour well above setpoint
    values[900] = 78.0  # and one sample
    _series(db, zat, values)
    _series(db, zsp, [72.0] * 1800)
    assert _go(real).buildings[0].found == 0  # nothing the five checks call wrong
    ask = (
        "Zone runs hot",
        "Zone Air Temperature Sensor",
        "value > [zone air temperature setpoints] + 4",
    )
    dry = quality_checks.set_quality_check(db, *ask, minutes=30, by="sam")
    assert dry.ok and not dry.committed, dry.problems
    assert (dry.check.points, dry.check.checked) == (1, 1)
    assert dry.check.words == "value > [zone air temperature setpoints] + 4, for 30 minutes or more"
    assert quality_checks.quality_checks(db).checks == []
    # a look says what it would find, and saves nothing
    seen = quality_checks.look(
        db, real["building"], ask[1], ask[2], START, _at(1800), minutes=30, store=store
    )
    assert seen.ok, seen.problems
    assert [(x.point, x.started_at, x.ended_at, x.samples) for x in seen.found] == [
        ("Zone Air Temperature Sensor", _at(600), _at(659), 60)
    ]
    any_sample = quality_checks.look(
        db, real["building"], ask[1], ask[2], START, _at(1800), store=store
    )
    assert [x.samples for x in any_sample.found] == [60, 1]
    assert _found(real, since=START)[1] == []
    # saved, it is used from the next run
    assert quality_checks.set_quality_check(db, *ask, minutes=30, by="sam", commit=True).committed
    _look_again(real)
    got, fs = _found(real, since=START)
    assert [(f.kind, f.started_at, f.ended_at, f.samples) for f in fs] == [
        ("custom", _at(600), _at(659), 60)
    ]
    assert fs[0].words == "Zone runs hot: read 78 to 78.4 °F, 60 samples over 59 min"
    assert got.devices[0].groups[0].kind_words == "Zone runs hot"
    assert [f.kind for f in _found(real, since=START, kind="custom")[1]] == ["custom"]
    # found once, however often it is looked at
    _look_again(real)
    assert len(_found(real, since=START)[1]) == 1
    # it is a finding like any other: decided, and filled
    assert quality.decide(db, [fs[0].id], "source", by="sam", commit=True).ok
    no = quality.decide(db, [fs[0].id], "dismiss", again=True, commit=True)
    assert "not turned off a point at a time" in no.problems[0]
    listed = quality_checks.quality_checks(db).checks
    assert [(c.name, c.group_words, c.minutes, c.checked) for c in listed] == [
        ("Zone runs hot", "Zone Air Temperature Sensor", 30, 1)
    ]
    # changed by its name; removed, what it found stays
    again = quality_checks.set_quality_check(db, "zone runs hot", ask[1], "value > 77", commit=True)
    assert again.before == (
        "Zone Air Temperature Sensor: value > [zone air temperature setpoints] + 4, "
        "for 30 minutes or more"
    )
    assert len(quality_checks.quality_checks(db).checks) == 1
    _look_again(real)
    assert sorted(f.samples for f in _found(real, since=START, outcome="all")[1]) == [1, 60]
    gone = quality_checks.remove_quality_check(db, "Zone runs hot", commit=True)
    assert gone.committed and quality_checks.quality_checks(db).checks == []
    _look_again(real)
    assert len(_found(real, since=START, outcome="all")[1]) == 2
    assert not quality_checks.remove_quality_check(db, "Zone runs hot", commit=True).ok


@needs_store
def test_what_a_check_cannot_be_says_why(real):  # noqa: F811
    db = real["db"]
    _series(db, real["zat"], _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    put = quality_checks.set_quality_check
    assert "the condition" in put(db, "x", "number", "value >").problems[0]
    assert put(db, "", "number", "value > 1").problems
    assert put(db, "x", "nothing known", "value > 1").problems
    assert put(db, "x", "number", "value > 1", minutes=99999).problems
    none = put(db, "x", "Zone Air Temperature Sensor", "value > [Fan Status]")
    assert none.problems == [
        "none of the 1 points in Zone Air Temperature Sensor has exactly one [Fan Status] "
        "on the same equipment"
    ]
    assert "no point in the store" in put(db, "x", "bool", "value = on").problems[0]
    far = quality_checks.look(
        db, real["building"], "number", "value > 1", "2026-01-01", "2026-06-01"
    )
    assert "at most 31 days" in far.problems[0]
    # by the other point's name, and for every number point
    ok = put(db, "x", "number", "value < [Zone Air Temperature Setpoint] - 50")
    assert ok.ok and (ok.check.points, ok.check.checked) == (2, 1)
    assert "1 of the 2 points in the group are not checked" in ok.note


@needs_store
def test_the_agent_the_shell_and_settings_read_the_same_checks(real, capsys, monkeypatch):  # noqa: F811
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, b = real["db"], real["building"]
    values = _wiggle(1800)
    values[600:660] = [78.0] * 60
    _series(db, real["zat"], values)
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: real["store"])
    monkeypatch.setattr(real["store"], "close", lambda: None)
    ask = {"group": "Zone Air Temperature Sensor", "condition": "value > 77"}

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            for name in ("look_for_data_quality", "data_quality_checks"):
                assert listed[name].annotations.read_only_hint is True
            for name in ("set_data_quality_check", "remove_data_quality_check"):
                assert listed[name].annotations.read_only_hint is False
            when = {"building": b, "start": "2026-12-02", "end": "2026-12-04"}
            r = await c.call_tool("look_for_data_quality", {**ask, **when, "minutes": 30})
            assert (r.structured_content["total"], r.structured_content["checked"]) == (1, 1)
            r = await c.call_tool("set_data_quality_check", {"name": "Hot zone", **ask})
            assert not r.structured_content["committed"]
            r = await c.call_tool(
                "set_data_quality_check", {"name": "Hot zone", **ask, "commit": True}
            )
            assert r.structured_content["check"]["checked"] == 1
            r = await c.call_tool("data_quality_checks", {})
            assert [x["name"] for x in r.structured_content["checks"]] == ["Hot zone"]

    anyio.run(tools)
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        got = viewer.get("/api/quality/checks").json()["checks"]
        assert [(c["name"], c["words"], c["set_by"]) for c in got] == [
            ("Hot zone", "value > 77", "agent")
        ]
    _look_again(real)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["quality", "list", b, "--since", "2026-12-01", "--kind", "custom"]) == 0
    assert "Hot zone: read 78 °F, 60 samples over 59 min" in capsys.readouterr().out
    assert cli.main(["quality", "checks"]) == 0
    assert "Hot zone, Zone Air Temperature Sensor: value > 77  [1 of 1 points" in (
        capsys.readouterr().out
    )
    look = ["quality", "look", b, "number", "abs(change) > 5", "2026-12-02", "2026-12-04"]
    assert cli.main(look) == 0
    out = capsys.readouterr().out
    assert "2 found" in out and "Nothing was saved" in out
    assert cli.main(["quality", "custom", "Hot zone", "number", "value >"]) == 1
    assert cli.main(["quality", "custom", "Hot zone", "--off", "number", "value > 90"]) == 0
    assert (
        "would set: Hot zone, analog points (numbers): value > 90 (off)" in capsys.readouterr().out
    )
    assert cli.main(["quality", "custom", "Hot zone", "--remove", "--commit"]) == 0
    assert "Hot zone: removed" in capsys.readouterr().out
    assert cli.main(["quality", "checks"]) == 0
    assert "no custom checks" in capsys.readouterr().out
