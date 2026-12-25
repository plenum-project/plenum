"""0.45.0: feedback from a second campus modelling.

A made-up campus (the district loops fixture): three plants on one campus
chilled water loop, two halls. Each part of the release is tested on it:
the building in front of a name where buildings mix, design facts, the
nearest classes when none matches, producers on a loop diagram's source
side, a stated direction on a loop join, and equipment out of service."""

from plenum import cli, ops
from tests.conftest import TEST_URL
from tests.test_district_loops import BRICK, _id, campus  # noqa: F401
from tests.test_point_data import bound  # noqa: F401
from tests.test_points import world  # noqa: F401

# --- A. the building in front of the name, where buildings mix ---------------


def test_a_loop_across_buildings_names_each_member_with_its_building(campus):  # noqa: F811
    db = campus["db"]
    assert ops.link(db, campus["Plant 1"], "csv", "B12", commit=True).committed
    loop = next(c for c in ops.mechanical(db).collections if c.id == campus["campus"])
    assert loop.spans
    # the code when the building has one, else its name; the stored name never changes
    assert sorted(loop.member_names) == ["B12 CH-1", "Plant 2 CH-1", "Plant 3 CH-1"]
    assert {m.name for m in loop.members} == {"CH-1"}
    # a loop of one building: names bare
    hall = next(c for c in ops.mechanical(db).collections if c.id == campus["Hall A loop"])
    assert not hall.spans and hall.member_names == ["AHU-1"]


def test_find_equipment_adds_the_shown_name_and_keeps_name(campus):  # noqa: F811
    db = campus["db"]
    assert ops.link(db, campus["Plant 2"], "csv", "B14", commit=True).committed
    r = ops.find_equipment(db, "CH-1")
    assert {e["name"] for e in r.equipment} == {"CH-1"}
    assert {e["display_name"] for e in r.equipment} == {
        "Plant 1 CH-1",
        "B14 CH-1",
        "Plant 3 CH-1",
    }
    assert {e["building_code"] for e in r.equipment} == {None, "B14"}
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
        db,
        "design_plant_flow",
        "Design plant flow",
        ["brick:Chiller_Plant"],
        "number",
        "gpm",
        commit=True,
    )
    assert r.committed, r.problems
    keys = {d.key for d in ops.attribute_defs(db, "brick:Chiller_Plant").defs}
    assert "design_plant_flow" in keys
    assert "design_plant_flow" not in {d.key for d in ops.attribute_defs(db, "brick:Pump").defs}
    assert ops.set_attribute(db, campus["ch1"], "design_plant_flow", "1200", commit=True).committed

    facts = ops.site_facts(db).facts
    f = next(x for x in facts if x.key == "design_plant_flow")
    assert f.unit == "gpm" and f.values == 1
    assert f.applies_to == [{"curie": "brick:Chiller_Plant", "label": "Chiller Plant"}]
    assert all(x.key != "manufacturer" for x in facts)  # Plenum's own are not listed

    dry = ops.remove_attribute_def(db, "design_plant_flow")
    assert dry.ok and not dry.committed and dry.before["values"] == 1
    assert any("kept" in n for n in dry.notes)
    assert ops.remove_attribute_def(db, "design_plant_flow", commit=True).committed
    assert "design_plant_flow" not in {d.key for d in ops.attribute_defs(db).defs}
    # the value stays, as a fact nobody defined
    eq = next(e for e in ops.mechanical(db).equipment if e.id == campus["ch1"])
    assert eq.attributes["design_plant_flow"]["value"] == 1200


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


# --- G. equipment out of service


def test_out_of_service_takes_its_parts_and_lists_them_first(campus):  # noqa: F811
    db = campus["db"]
    pump = _id(ops.add_equipment(db, "P-1", "brick:Pump", part_of=campus["ch1"], commit=True))
    dry = ops.set_service(db, campus["ch1"], "out_of_service", "2026-11-30", "decommissioned")
    assert dry.ok and not dry.committed
    assert [(c.name, c.part) for c in dry.changes] == [("CH-1", False), ("P-1", True)]
    with db.cursor() as cur:
        cur.execute("select in_service from equipment where id = %s", (pump,))
        assert cur.fetchone()[0] is True  # a dry run changes nothing
    db.rollback()
    r = ops.set_service(
        db, campus["ch1"], "out_of_service", "2026-11-30", "decommissioned", by="sam", commit=True
    )
    assert r.committed
    eq = {e.id: e for e in ops.mechanical(db).equipment}
    for i in (campus["ch1"], pump):
        assert eq[i].in_service is False
        assert str(eq[i].service_changed_on) == "2026-11-30"
    assert eq[campus["ch2"]].in_service is True
    # history: the edit log, one row per equipment
    with db.cursor() as cur:
        cur.execute(
            "select entity_id::text, after ->> 'status', edited_by from operator_edit "
            "where action = 'set_service' order by entity_id"
        )
        rows = cur.fetchall()
    db.rollback()
    assert sorted(rows) == sorted(
        [(campus["ch1"], "out_of_service", "sam"), (pump, "out_of_service", "sam")]
    )
    again = ops.set_service(db, campus["ch1"], "out", commit=True)
    assert not again.ok and "already out of service" in again.problems[0]
    # back in service, the pump left out
    back = ops.set_service(db, campus["ch1"], "in_service", include_parts=False, commit=True)
    assert back.committed and [c.name for c in back.changes] == ["CH-1"]
    eq = {e.id: e for e in ops.mechanical(db).equipment}
    assert eq[campus["ch1"]].in_service and not eq[pump].in_service


def test_a_status_and_a_day_are_checked(campus):  # noqa: F811
    db = campus["db"]
    assert "status is" in ops.set_service(db, campus["ch1"], "broken").problems[0]
    assert "YYYY-MM-DD" in ops.set_service(db, campus["ch1"], "out", "next week").problems[0]


def test_service_on_the_command_line(campus, capsys):  # noqa: F811
    url = ["--database-url", TEST_URL, "mech"]
    hall = "Hall A/AHU-1"
    assert cli.main([*url, "service", hall, "out_of_service", "--date", "2026-12-01"]) == 0
    out = capsys.readouterr().out
    assert "AHU-1: out of service from 2026-12-01" in out
    (hit,) = ops.find_equipment(campus["db"], "AHU-1", under=campus["Hall A"]).equipment
    assert (hit["in_service"], hit["service_changed_on"]) == (False, "2026-12-01")


def test_points_of_equipment_out_of_service_are_not_read_nor_sent(bound):  # noqa: F811
    import datetime as dt

    from plenum.connectors.volttron import device_configs
    from plenum.ops import publish as pub
    from plenum.ops import stream
    from tests.test_point_data import NOW, T0, _run, _samples, _start, _topic

    db, store = bound["db"], bound["store"]

    def registry():
        configs = {d.device_path: d for d in device_configs(db, "node1").devices}
        db.rollback()
        dev = configs.get("campus/bldg/VAV_201")
        return [r.split(",")[0] for r in dev.registry_csv.splitlines()] if dev else []

    def status():
        with db.cursor() as cur:
            cur.execute(
                "select enabled, bound_points from connection_status "
                "where device_path = 'campus/bldg/VAV_201'"
            )
            row = cur.fetchone()
        db.rollback()
        return row

    assert "ZN-T" in registry() and status() == (True, 2)
    zat = _topic(db, bound["zat"])
    # samples on the day before and the day it went out of service
    _samples(db, zat, [70.0] * 3, start=T0 - dt.timedelta(days=1))
    _samples(db, zat, [71.0] * 3)
    _start(bound)
    day = T0.date().isoformat()
    r = ops.set_service(db, bound["vav"], "out_of_service", day, "works", commit=True)
    assert r.committed and "2 points stop being read" in r.notes[0]
    # its points are not polled; the device is not switched off (here it has no
    # other points, so it has nothing to read until it is back)
    assert "ZN-T" not in registry() and "ZN-T-SP" not in registry()
    assert status() == (True, 0)  # still enabled; no bound point it should read
    assert _run(bound, now=NOW).ok
    sent = sorted(d["ts"] for d in store.rows("point_data") if str(d["point_id"]) == bound["zat"])
    assert len(sent) == 3 and all(ts.date() < T0.date() for ts in sent)
    # the store says so, on the equipment and on its points
    for area in ("mechanical", "points"):
        assert pub.publish(db, area, bound["building"], commit=True, store=store).committed
    eq = {r["equipment_name"]: r for r in store.tables["equipment"]}
    assert eq["VAV-201"]["in_service"] is False
    assert eq["VAV-201"]["service_changed_at"] == f"{day}T00:00:00+00:00"
    assert eq["VAV-202"]["in_service"] is True and eq["VAV-202"]["service_changed_at"] is None
    pts = {r["point_id"]: r for r in store.tables["point"]}
    assert pts[bound["zat"]]["equipment_in_service"] is False
    assert pts[bound["zat"]]["equipment_service_changed_at"] == f"{day}T00:00:00+00:00"
    # back in service: read again
    assert ops.set_service(db, bound["vav"], "in_service", commit=True).committed
    assert "ZN-T" in registry()
    assert stream  # imported for the fixture's helpers
