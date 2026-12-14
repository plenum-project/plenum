"""0.33.0: automatic cleaning (docs/data-quality.md, Automatic cleaning).

Plenum commits its own suggested fill on a small finding when an owner's
rule allows it: the kind is switched on, the point is not critical, has a
class, is established, and the finding is short. Needs a real ClickHouse,
like test_quality_fix. The building is test_quality's."""

import datetime as dt

import anyio

from plenum import cli
from plenum.ops import quality_auto as qa
from plenum.ops import quality_fix
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import START, _found, _go, _series, _wiggle, needs_store, real  # noqa: F401

DAY = dt.timedelta(days=1)
ZAT = "brick:Zone_Air_Temperature_Sensor"


def _building(real):  # noqa: F811
    """A spike, a 10 minute gap and a 41 minute gap in the room temperature."""
    values = _wiggle(1800)
    values[300] = 120.0
    skip = {*range(500, 541), *range(700, 710)}
    _series(real["db"], real["zat"], values, skip=skip)
    _series(real["db"], real["zsp"], [72.0] * 1800)
    return _go(real)


def _kinds(found):
    return sorted((f.kind, f.outcome or "") for f in found)


@needs_store
def test_nothing_is_cleaned_until_an_owner_turns_it_on(real):  # noqa: F811
    db, store = real["db"], real["store"]
    ran = _building(real)
    assert ran.buildings[0].cleaned == 0
    _, found = _found(real)
    assert _kinds(found) == [("missing", ""), ("missing", ""), ("spike", "")]
    got = qa.auto(db, store=store)
    assert not got.auto.on and got.kinds == [] and not got.cleaning
    assert (got.would.findings, got.cleaned_7d) == (0, 0)
    a = got.auto
    assert (a.established_days, a.long_days, a.short_minutes, a.long_minutes, a.per_day) == (
        30,
        90,
        15,
        60,
        3,
    )
    # the master switch alone cleans nothing: a kind of finding has to be on too
    assert qa.set_auto(db, on=True, commit=True, store=store).would.findings == 0
    assert qa.run_building(db, store, real["building"], now=START + 100 * DAY).findings == 0
    # what cannot be: a limit past what Plenum suggests for, and nothing to change
    assert "long_minutes" in qa.set_auto(db, long_minutes=600, store=store).problems[0]
    assert qa.set_auto(db, store=store).problems
    assert qa.set_auto(db, established_days=60, long_days=30, store=store).problems


@needs_store
def test_a_small_finding_on_an_established_point_is_cleaned_by_rule(
    real,  # noqa: F811
    monkeypatch,
):
    db, store, b = real["db"], real["store"], real["building"]
    _building(real)
    # the store is asked about a building's points a few at a time: a real
    # building has thousands, and one question naming them all is refused
    monkeypatch.setattr(qa, "_IDS", 1)
    on = {"on": True, "missing": True, "spike": True}
    # a point 10 days old is not established: the dry run says why each is left
    young = qa.set_auto(db, **on, store=store, now=START + 10 * DAY)
    assert not young.committed and young.would.findings == 0
    assert young.would.left == {"the point is not established yet": 3}
    # at 40 days: the spike and the 10 minute gap; the 41 minute gap is too long
    dry = qa.set_auto(db, **on, store=store, now=START + 40 * DAY)
    assert (dry.would.findings, dry.would.points) == (2, 1)
    assert dry.would.by_kind == {"missing": 1, "spike": 1}
    assert dry.would.left == {"longer than the limit": 1}
    assert not qa.auto(db, count=False).auto.on  # a dry run saved nothing
    assert qa.set_auto(db, **on, by="sam", commit=True, store=store, now=START + 40 * DAY).committed
    did = qa.run_building(db, store, b, now=START + 40 * DAY)
    assert (did.findings, did.points, did.left) == (2, 1, {"longer than the limit": 1})
    _, found = _found(real, outcome="all")
    assert _kinds(found) == [("missing", ""), ("missing", "fill"), ("spike", "fill")]
    cleaned = [f for f in found if f.outcome == "fill"]
    assert all(f.by_rule and f.decided_by == qa.BY and f.method == "Straight line" for f in cleaned)
    listed, auto = _found(real, outcome="auto")
    assert len(auto) == 2 and listed.by_rule == 2
    # the record says which rule allowed it
    made = quality_fix.corrections(db, b).corrections
    assert len(made) == 2 and all(c.made_by == qa.BY and c.state == "done" for c in made)
    rule = made[0].auto
    assert (rule["limit_minutes"], rule["method"], rule["established_days"]) == (15, "line", 30)
    assert rule["days"] == 40.0
    # and Activity keeps it, under the rule's name
    with db.cursor() as cur:
        cur.execute("select distinct actor, via from activity where tbl = 'quality_correction'")
        assert cur.fetchall() == [(qa.BY, "rule")]
    db.rollback()
    # a second run finds nothing more to do
    assert qa.run_building(db, store, b, now=START + 40 * DAY).findings == 0
    # past 90 days the longer limit applies: the 41 minute gap is within an hour
    assert qa.run_building(db, store, b, now=START + 100 * DAY).findings == 1
    assert qa.auto(db, count=False).cleaned_7d == 3
    # three on one point in a day is the stop: a fourth waits for a person
    left = qa.run_building(db, store, b, now=START + 100 * DAY)
    assert left.findings == 0


@needs_store
def test_what_a_person_undid_is_not_cleaned_again(real):  # noqa: F811
    db, store, b = real["db"], real["store"], real["building"]
    _building(real)
    assert qa.set_auto(db, on=True, spike=True, commit=True, store=store).committed
    assert qa.run_building(db, store, b, now=START + 40 * DAY).by_kind == {"spike": 1}
    (fix,) = quality_fix.corrections(db, b).corrections
    assert quality_fix.undo(db, correction_id=fix.id, by="sam", commit=True, store=store).ok
    _, found = _found(real, kind="spike")
    assert [(f.outcome, f.by_rule) for f in found] == [(None, False)]
    again = qa.run_building(db, store, b, now=START + 40 * DAY)
    assert again.findings == 0 and again.left == {"a person undid Plenum's fix": 1}
    # the master switch off stops everything; what was done stays as it is
    assert qa.set_auto(db, on=False, commit=True, store=store).cleaning is False
    assert qa.run_building(db, store, b, now=START + 40 * DAY).left == {}


@needs_store
def test_a_critical_point_is_never_cleaned_and_is_listed_first(real):  # noqa: F811
    db, store, b = real["db"], real["store"], real["building"]
    values = _wiggle(1800)
    values[300] = 120.0
    _series(db, real["zat"], values)
    _series(db, real["zsp"], [72.0] * 1800, skip=set(range(600, 606)))
    _go(real)
    # what Plenum comes with: meters, water, plant power, the air handler's supply
    got = qa.critical(db)
    assert len(got.lines) == 9 and all(x.origin == "plenum" for x in got.lines)
    assert got.lines[0].words == "Every point on any Meter" and got.points == 0
    assert "Supply Air Temperature Sensor on any AHU" in [x.words for x in got.lines]
    assert {g["group"] for g in got.groups} >= {ZAT}
    assert [(o["on"], o["points"]) for o in got.on] == [("brick:Equipment", 2)]
    listed, found = _found(real)
    assert listed.critical == 0 and not any(f.critical for f in found)
    # a class and what it is on: the dry run says how many points
    dry = qa.set_critical(db, group="Zone Air Temperature Sensor", on="Equipment")
    assert dry.ok and not dry.committed and dry.line.points == 1
    assert dry.line.words == "Zone Air Temperature Sensor on any Equipment"
    assert len(qa.critical(db).lines) == 9
    # a parent class covers the classes under it
    line = qa.set_critical(db, group="Temperature Sensor", by="sam", commit=True)
    assert line.committed and line.line.points == 1 and line.line.words.endswith(", anywhere")
    assert qa.critical(db).points == 1
    listed, found = _found(real)
    assert listed.critical == 1
    assert [(f.kind, f.critical) for f in found] == [("spike", True), ("missing", False)]
    # Plenum cleans the setpoint's gap and leaves the critical sensor's spike
    assert qa.set_auto(db, on=True, spike=True, missing=True, commit=True, store=store).ok
    did = qa.run_building(db, store, b, now=START + 40 * DAY)
    assert did.by_kind == {"missing": 1} and did.left == {"a critical point": 1}
    # one point can be said not critical, whatever the lines say
    one = qa.set_critical(db, point=real["zat"], critical=False, by="sam", commit=True)
    assert one.line.words.endswith(": not critical") and qa.critical(db).points == 0
    assert qa.run_building(db, store, b, now=START + 40 * DAY).by_kind == {"spike": 1}
    # and a line is taken away
    assert qa.set_critical(db, point=real["zat"], remove=True, commit=True).removed
    assert qa.set_critical(db, group="Temperature Sensor", remove=True, commit=True).removed
    assert len(qa.critical(db).lines) == 9
    # what cannot be
    assert qa.set_critical(db).problems
    assert qa.set_critical(db, group="No Such Class").problems
    assert qa.set_critical(db, group="Temperature Sensor", critical=False).problems
    assert qa.set_critical(db, group="Temperature Sensor", remove=True).problems


@needs_store
def test_a_point_whose_setup_changed_starts_again(real):  # noqa: F811
    db, store, b = real["db"], real["store"], real["building"]
    _building(real)
    assert qa.set_auto(db, on=True, spike=True, missing=True, commit=True, store=store).ok
    # the first run writes since when each point has been what it is
    assert qa.run_building(db, store, b, now=START + 10 * DAY).findings == 0
    with db.cursor() as cur:
        cur.execute("select since from quality_trust where point_id = %s", (real["zat"],))
        assert cur.fetchone()[0] == START
        # its unit or binding changed since: what is published is not what it was
        cur.execute(
            "update quality_trust set setup_hash = 'before' where point_id = %s", (real["zat"],)
        )
    db.commit()
    later = qa.run_building(db, store, b, now=START + 40 * DAY)
    assert later.findings == 0 and later.left == {"the point is not established yet": 3}
    assert qa.run_building(db, store, b, now=START + 80 * DAY).findings == 2


@needs_store
def test_the_page_the_shell_and_the_tools_set_the_same_switches(
    real,  # noqa: F811
    capsys,
    monkeypatch,
):
    from mcp import Client

    from plenum.mcp_server import build_server
    from plenum.ops import quality

    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: real["store"])
    monkeypatch.setattr(real["store"], "close", lambda: None)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    db = real["db"]
    _building(real)
    on = {"on": True, "spike": True, "established_days": 1, "long_days": 1, "commit": True}
    line = {"group": ZAT, "on": "brick:Equipment"}
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        assert viewer.get("/api/quality/auto").json()["auto"]["on"] is False
        assert len(viewer.get("/api/quality/critical").json()["lines"]) == 9
        assert viewer.post("/api/quality/auto", json=on).status_code == 403
        assert viewer.post("/api/quality/critical", json=line).status_code == 403
    with signed_in(build_app(TEST_URL), "operator") as operator:
        dry = operator.post("/api/quality/auto", json={**on, "commit": False}).json()
        assert not dry["committed"] and dry["would"]["findings"] == 1
        assert operator.get("/api/quality/auto?count=false").json()["auto"]["on"] is False
        done = operator.post("/api/quality/auto", json=on).json()
        assert done["committed"] and done["kinds"] == ["spike"] and done["cleaning"]
        assert done["auto"]["set_by"] == "test-operator"
        made = operator.post("/api/quality/critical", json={**line, "commit": True}).json()
        assert made["committed"] and made["line"]["points"] == 1
        assert operator.get("/api/quality/auto").json()["would"]["left"] == {"a critical point": 1}
        gone = operator.post(
            "/api/quality/critical", json={**line, "remove": True, "commit": True}
        ).json()
        assert gone["removed"]
        # the job cleans it, and the page lists it as Plenum's
        ran = quality.run(db, store=real["store"])
        assert ran.buildings[0].cleaned == 1
        got = operator.get(
            "/api/quality",
            params={"building": real["building"], "outcome": "auto", "since": "2026-12-01"},
        ).json()
        (f,) = [f for d in got["devices"] for g in d["groups"] for f in g["findings"]]
        assert f["by_rule"] and f["decided_by"] == "Plenum, by rule" and got["by_rule"] == 1
        history = operator.get(
            "/api/quality/corrections", params={"building": real["building"]}
        ).json()
        assert history["corrections"][0]["auto"]["kind"] == "spike"

    assert cli.main(["quality", "auto"]) == 0
    out = capsys.readouterr().out
    assert "automatic cleaning: ON; cleans spike" in out and "last 7 days: 1" in out
    assert cli.main(["quality", "auto", "--no-on"]) == 0
    assert "(dry run; --commit to do it)" in capsys.readouterr().out
    assert cli.main(["quality", "auto", "--no-on", "--commit"]) == 0
    assert "automatic cleaning: off" in capsys.readouterr().out
    assert cli.main(["quality", "critical"]) == 0
    assert "Every point on any Meter" in capsys.readouterr().out
    assert cli.main(["quality", "critical", "--on", "Equipment", "--commit"]) == 0
    assert "set: Every point on any Equipment [2 points in the store]" in capsys.readouterr().out
    assert cli.main(["quality", "run"]) == 0
    capsys.readouterr()

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            for name in ("data_quality_auto", "data_quality_critical"):
                assert listed[name].annotations.read_only_hint is True
            for name in ("set_data_quality_auto", "set_data_quality_critical"):
                assert "commit" in listed[name].input_schema["properties"]
            r = await c.call_tool("data_quality_auto", {})
            assert r.structured_content["auto"]["on"] is False
            r = await c.call_tool("set_data_quality_auto", {"on": True})
            assert not r.structured_content["committed"]
            r = await c.call_tool("data_quality_critical", {})
            assert r.structured_content["points"] == 2
            r = await c.call_tool("set_data_quality_critical", {"on": "Equipment", "remove": True})
            assert r.structured_content["removed"] and not r.structured_content["committed"]

    anyio.run(tools)
