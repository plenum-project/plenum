"""0.45.0: feedback from a second campus modelling.

A made-up campus (the district loops fixture): three plants on one campus
chilled water loop, two halls. Each part of the release is tested on it:
the building in front of a name where buildings mix, design facts, the
nearest classes when none matches, producers on a loop diagram's source
side, a stated direction on a loop join, and equipment out of service."""

from plenum import cli, ops
from tests.conftest import TEST_URL
from tests.test_district_loops import BRICK, _id, campus  # noqa: F401

# --- A. the building in front of the name, where buildings mix ---------------


def test_a_loop_across_buildings_names_each_member_with_its_building(campus):  # noqa: F811
    db = campus["db"]
    assert ops.link(db, campus["Plant 1"], "csv", "225", commit=True).committed
    loop = next(c for c in ops.mechanical(db).collections if c.id == campus["campus"])
    assert loop.spans
    # the code when the building has one, else its name; the stored name never changes
    assert sorted(loop.member_names) == ["225 CH-1", "Plant 2 CH-1", "Plant 3 CH-1"]
    assert {m.name for m in loop.members} == {"CH-1"}
    # a loop of one building: names bare
    hall = next(c for c in ops.mechanical(db).collections if c.id == campus["Hall A loop"])
    assert not hall.spans and hall.member_names == ["AHU-1"]


def test_find_equipment_adds_the_shown_name_and_keeps_name(campus):  # noqa: F811
    db = campus["db"]
    assert ops.link(db, campus["Plant 2"], "csv", "310", commit=True).committed
    r = ops.find_equipment(db, "CH-1")
    assert {e["name"] for e in r.equipment} == {"CH-1"}
    assert {e["display_name"] for e in r.equipment} == {
        "Plant 1 CH-1",
        "310 CH-1",
        "Plant 3 CH-1",
    }
    assert {e["building_code"] for e in r.equipment} == {None, "310"}
    # one building: no mixing, the name as it is
    one = ops.find_equipment(db, "CH-1", under=campus["Plant 2"])
    assert [e["display_name"] for e in one.equipment] == ["CH-1"]


def test_mech_loops_on_the_command_line(campus, capsys):  # noqa: F811
    assert cli.main(["--database-url", TEST_URL, "mech", "loops"]) == 0
    out = capsys.readouterr().out
    assert "Plant 1 CH-1, Plant 2 CH-1, Plant 3 CH-1" in out


# --- B. design facts ---------------------------------------------------------


def test_a_design_fact_is_defined_listed_and_removed(campus):  # noqa: F811
    db = campus["db"]
    r = ops.define_attribute(
        db, "design_flow", "Design flow", ["brick:Chiller_Plant"], "number", "gpm", commit=True
    )
    assert r.committed, r.problems
    keys = {d.key for d in ops.attribute_defs(db, "brick:Chiller_Plant").defs}
    assert "design_flow" in keys
    assert "design_flow" not in {d.key for d in ops.attribute_defs(db, "brick:Pump").defs}
    assert ops.set_attribute(db, campus["ch1"], "design_flow", "1200", commit=True).committed

    facts = ops.site_facts(db).facts
    f = next(x for x in facts if x.key == "design_flow")
    assert f.unit == "gpm" and f.values == 1
    assert f.applies_to == [{"curie": "brick:Chiller_Plant", "label": "Chiller Plant"}]
    assert all(x.key != "manufacturer" for x in facts)  # Plenum's own are not listed

    dry = ops.remove_attribute_def(db, "design_flow")
    assert dry.ok and not dry.committed and dry.before["values"] == 1
    assert any("kept" in n for n in dry.notes)
    assert ops.remove_attribute_def(db, "design_flow", commit=True).committed
    assert "design_flow" not in {d.key for d in ops.attribute_defs(db).defs}
    # the value stays, as a fact nobody defined
    eq = next(e for e in ops.mechanical(db).equipment if e.id == campus["ch1"])
    assert eq.attributes["design_flow"]["value"] == 1200


def test_plenums_own_facts_cannot_be_removed(db):
    r = ops.remove_attribute_def(db, "manufacturer", commit=True)
    assert not r.ok and "standard" in r.problems[0]
    assert not ops.remove_attribute_def(db, "no_such_fact").ok


# --- D. no such class: the nearest ones --------------------------------------


def test_no_such_class_suggests_the_nearest(campus):  # noqa: F811
    db = campus["db"]
    r = ops.brick_classes(db, "Equipment", "glycol chiller")
    assert not r.classes and r.loaded
    assert r.suggestions and r.suggestions[0].label == "Chiller"
    assert "no equipment class" in r.message and "Chiller" in r.message
    typo = ops.brick_classes(db, "Equipment", "chillr")
    assert typo.suggestions and typo.suggestions[0].label == "Chiller"
    assert ops.brick_classes(db, "Equipment", "chiller").message is None


def test_no_such_class_on_the_command_line(campus, capsys):  # noqa: F811
    assert cli.main(["--database-url", TEST_URL, "mech", "classes", "glycol chiller"]) == 0
    out = capsys.readouterr().out
    assert "is Brick loaded" not in out
    assert "no equipment class" in out and "brick:Chiller" in out


def test_without_brick_the_hint_is_to_load_it(db):
    r = ops.brick_classes(db, "Equipment", "chiller")
    assert not r.classes and not r.loaded and "brick-load" in r.message


# --- E. producers on the source side -----------------------------------------


def test_a_loops_sources_are_its_producers_and_its_joints(campus):  # noqa: F811
    db = campus["db"]
    r = ops.connect_loops(db, campus["Hall A loop"], campus["campus"], campus["hx"], commit=True)
    assert r.committed
    loops = {c.id: c for c in ops.mechanical(db).collections}
    # the plants are sources with no feeds link at all
    assert set(loops[campus["campus"]].sources) == {campus["ch1"], campus["ch2"], campus["ch3"]}
    # the hall takes its water across the exchanger: that is its source side
    assert loops[campus["Hall A loop"]].sources == [campus["hx"]]


# --- F. a stated direction on a loop join ------------------------------------


def _joins(db, loop_id, under=None):
    c = next(c for c in ops.mechanical(db, under=under).collections if c.id == loop_id)
    return (
        sorted((j["loop"].name, j["stated"], j["both"]) for j in c.supplied_by),
        sorted((j["loop"].name, j["stated"], j["both"]) for j in c.supplies),
    )


def test_a_stated_direction_wins_and_can_be_cleared(campus):  # noqa: F811
    db = campus["db"]
    hall, cw = campus["Hall A loop"], campus["campus"]
    assert ops.connect_loops(db, hall, cw, campus["hx"], commit=True).committed
    assert _joins(db, hall) == ([("Campus CHW", False, False)], [])  # worked out
    # said the other way round: the hall supplies the campus loop
    dry = ops.set_loop_direction(db, hall, cw, "supplies")
    assert dry.ok and not dry.committed
    assert dry.before["direction"] == "worked out"
    assert dry.after["direction"] == "CHW loop supplies Campus CHW"
    assert ops.set_loop_direction(db, hall, cw, "supplies", commit=True).committed
    assert _joins(db, hall) == ([], [("Campus CHW", True, False)])
    assert _joins(db, cw)[0] == [("CHW loop", True, False)]
    # the hall's exchanger is now on the campus loop's source side
    loops = {c.id: c for c in ops.mechanical(db).collections}
    assert campus["hx"] in loops[cw].sources and campus["hx"] not in loops[hall].sources
    # the same again is no change; worked_out takes it away
    assert ops.set_loop_direction(db, hall, cw, "supplies").notes == ["no change"]
    assert ops.set_loop_direction(db, hall, cw, "worked_out", commit=True).committed
    assert _joins(db, hall) == ([("Campus CHW", False, False)], [])


def test_both_ways(campus):  # noqa: F811
    db = campus["db"]
    hall, cw = campus["Hall A loop"], campus["campus"]
    r = ops.connect_loops(db, hall, cw, campus["hx"], direction="both", commit=True)
    assert r.committed and r.after["direction"] == "both"
    assert _joins(db, hall) == ([("Campus CHW", True, True)], [("Campus CHW", True, True)])
    assert _joins(db, cw) == ([("CHW loop", True, True)], [("CHW loop", True, True)])
    # with Hall A showing, the plants of the loop that supplies it are still its edge
    m = ops.mechanical(db, under=campus["Hall A"])
    assert {e.id for e in m.equipment if e.edge} >= {campus["ch1"], campus["ch2"]}


def test_a_direction_needs_a_join_and_a_known_word(campus):  # noqa: F811
    db = campus["db"]
    r = ops.set_loop_direction(db, campus["Hall A loop"], campus["campus"], "supplies")
    assert not r.ok and "not joined" in r.problems[0]
    r = ops.connect_loops(
        db, campus["Hall A loop"], campus["campus"], campus["hx"], direction="upstream"
    )
    assert not r.ok and "direction" in r.problems[0]


def test_the_cli_states_and_clears_a_direction(campus, capsys):  # noqa: F811
    url = ["--database-url", TEST_URL, "mech"]
    hall, cw, hx = campus["Hall A loop"], campus["campus"], campus["hx"]
    assert cli.main([*url, "connect-loops", hall, cw, hx, "--direction", "both"]) == 0
    assert "supply each other" in capsys.readouterr().out
    assert cli.main([*url, "loop-direction", hall, cw, "worked_out"]) == 0
    assert "worked out" in capsys.readouterr().out


def test_both_ways_is_published_a_row_each_way(campus):  # noqa: F811
    from plenum.ops import publish as pub
    from tests.test_publish import FakeStore

    db, store = campus["db"], FakeStore()
    hall, cw = campus["Hall A loop"], campus["campus"]
    assert ops.connect_loops(db, hall, cw, campus["hx"], direction="both", commit=True).committed
    assert pub.publish(db, "buildings", commit=True, store=store).committed
    for area in ("spatial", "mechanical"):
        assert pub.publish(db, area, "Hall A", commit=True, store=store).committed
    loops = {r["loop_name"]: r for r in store.tables["loop"]}
    assert loops["CHW loop"]["supplied_by_loop_name"] == "Campus CHW"
    assert loops["Campus CHW"]["supplied_by_loop_name"] == "CHW loop"
    for name in ("CHW loop", "Campus CHW"):
        assert loops[name]["supply_stated"] is True and loops[name]["supply_both_ways"] is True
