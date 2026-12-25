"""0.17.9: facts about an equipment. The standard keys are REC's Asset
properties plus the maker's name and how it is controlled; one fact is set
the way a location's is, and a table of equipment carries them as columns
under a named source. A mechanical valve with no controller says so, so it
is not mistaken for a box whose points are not connected yet."""

import json

import anyio
import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops.edit import Ambiguous
from tests import test_equipment_table as table
from tests.conftest import TEST_URL
from tests.test_equipment_table import VAV, _csv, _eq
from tests.test_publish import FakeStore

site = table.site  # the same two buildings: a plant, an air handler pair, EF-1

EQUIPMENT_KEYS = {
    "manufacturer",
    "model_number",
    "serial_number",
    "asset_tag",
    "installation_date",
    "commissioning_date",
    "control_type",
}
NONE = "None (mechanical)"


def _facts(db, name, under="Building A"):
    return {k: v["value"] for k, v in _eq(db, under)[name].attributes.items()}


def test_every_equipment_takes_the_asset_facts(site):
    db = site["db"]
    for cls in ("brick:Equipment", "brick:AHU", VAV, "brick:Variable_Air_Volume_Box_With_Reheat"):
        # (0.49.0: a class also has its design facts, apart from these)
        defs = ops.attribute_defs(db, cls).defs
        assert {d.key for d in defs if d.grp != "design"} == EQUIPMENT_KEYS, cls
    # a room does not, and an equipment takes none of a room's
    assert not EQUIPMENT_KEYS & {d.key for d in ops.attribute_defs(db, "rec:Room").defs}
    defs = {d.key: d for d in ops.attribute_defs(db, "brick:Equipment").defs}
    assert defs["model_number"].brick_property == "https://w3id.org/rec#modelNumber"
    assert defs["asset_tag"].brick_property == "https://w3id.org/rec#assetTag"
    assert defs["manufacturer"].brick_property == "https://w3id.org/rec#manufacturedBy"
    # the one key that is Plenum's own, with a fixed list
    assert defs["control_type"].brick_property is None and defs["control_type"].origin == "plenum"
    assert defs["control_type"].choices == ["BAS", NONE]


def test_a_fact_is_set_on_an_equipment_as_on_a_location(site):
    db = site["db"]
    dry = ops.set_attribute(db, "EF-1", "model_number", "AVC112")
    assert dry.ok and not dry.committed and _facts(db, "EF-1") == {}

    assert ops.set_attribute(db, "EF-1", "model_number", "AVC112", by="pat", commit=True).ok
    # a standard list takes its values in its own spelling, and nothing else
    assert ops.set_attribute(db, "EF-1", "control_type", "none (MECHANICAL)", commit=True).ok
    bad = ops.set_attribute(db, "EF-1", "control_type", "pneumatic", commit=True)
    assert not bad.ok and "standard values (BAS, None (mechanical))" in bad.problems[0]
    assert _facts(db, "EF-1") == {"model_number": "AVC112", "control_type": NONE}
    assert _eq(db)["EF-1"].attributes["control_type"]["source"] == "operator"

    # the one read an assistant makes of an equipment carries them
    full = ops.equipment_detail(db, "EF-1").equipment[0]
    assert full["attributes"] == {"control_type": NONE, "model_number": "AVC112"}

    assert ops.clear_attribute(db, "EF-1", "model_number", commit=True).ok
    assert _facts(db, "EF-1") == {"control_type": NONE}


def test_a_name_in_two_buildings_is_given_with_its_building(site):
    db = site["db"]
    b = site["Building B"]
    assert ops.add_equipment(db, "EF-1", "brick:Exhaust_Fan", located_in=b, commit=True).ok
    with pytest.raises(Ambiguous, match="say which, as 'Building A/EF-1'"):  # refused, not guessed
        ops.set_attribute(db, "EF-1", "asset_tag", "M100", commit=True)
    db.rollback()
    assert ops.set_attribute(db, "Building B/EF-1", "asset_tag", "M100", commit=True).ok
    assert _facts(db, "EF-1", "Building B") == {"asset_tag": "M100"}
    assert _facts(db, "EF-1") == {}


VALVES = """Name,Type,Located In,Feeds,Manufacturer,Model #,Asset,Control,Serial #,notes
EV-1,Valve,Building A,EF-1,Siemens,AVV112,M29027,none (mechanical),,x
EV-2,Valve,Building A,EF-1,Siemens,AVC112,M29028,None (mechanical),,y
VAV-9,Valve,Building A,,Titus,DESV,M28304,BAS,,z
"""
READ = {
    "types": {"Valve": "brick:Exhaust_Fan"},
    "columns": {"model_number": "Model #", "asset_tag": "Asset", "serial_number": "Serial #"},
}


def test_a_table_carries_facts_as_columns_under_its_source(site):
    db = site["db"]
    file = _csv(site, VALVES, "valves.csv")

    r = ops.import_equipment(db, file, source="cmms", **READ)
    assert r.ok and not r.committed, [x.problems for x in r.rows]
    # found by key, by label, and by what `columns` says; a blank cell is no fact
    assert r.attribute_columns == {
        "model_number": "Model #",
        "asset_tag": "Asset",
        "serial_number": "Serial #",
        "manufacturer": "Manufacturer",
        "control_type": "Control",
    }
    assert r.ignored_columns == ["notes"] and r.source == "cmms"
    assert r.attributes == 12 and r.created == 3
    assert "EV-1" not in _eq(db)  # a dry run writes nothing

    built = ops.import_equipment(db, plan=r.plan, commit=True, by="pat")
    assert built.committed and built.attributes == 12 and built.source == "cmms"
    eq = _eq(db)
    assert _facts(db, "EV-1") == {
        "manufacturer": "Siemens",
        "model_number": "AVV112",
        "asset_tag": "M29027",
        "control_type": NONE,  # the list's own spelling
    }
    # recorded as the source's, with the file it came from: not as the operator's word
    with db.cursor() as cur:
        cur.execute(
            "select distinct source_system, source_ref, recorded_by from attribute "
            "where entity_id = %s",
            (eq["EV-2"].id,),
        )
        assert cur.fetchall() == [("cmms", "valves.csv", "pat")]
        cur.execute("select kind from source_system where code = 'cmms'")
        assert cur.fetchone() == ("document",)
    db.rollback()

    # again, unchanged: nothing is written twice
    again = ops.import_equipment(db, file, source="cmms", commit=True, **READ)
    assert again.committed and again.attributes == 0 and again.unchanged == 3

    # a corrected table changes the fact; the operator's own word still wins over it
    assert ops.set_attribute(db, "EV-2", "manufacturer", "Siemens Industry", commit=True).ok
    fixed = _csv(
        site, VALVES.replace("AVC112", "AVC110").replace("Siemens,AVV", "SBT,AVV"), "v2.csv"
    )
    r = ops.import_equipment(db, fixed, source="cmms", commit=True, **READ)
    assert r.committed and r.attributes == 2 and r.updated == 2 and r.unchanged == 1
    assert _facts(db, "EV-2")["model_number"] == "AVC110"
    assert _facts(db, "EV-2")["manufacturer"] == "Siemens Industry"
    assert _facts(db, "EV-1")["manufacturer"] == "SBT"


def test_a_table_without_a_source_is_the_operators_word(site):
    db = site["db"]
    rows = [{"name": "EV-1", "type": "brick:Exhaust_Fan", "control_type": NONE}]
    kw = {"defaults": {"located_in": "Building A", "manufacturer": "Siemens"}}
    r = ops.import_equipment(db, rows=rows, commit=True, **kw)
    assert r.committed and r.attributes == 2 and r.source is None
    assert _eq(db)["EV-1"].attributes["manufacturer"] == {
        "value": "Siemens",
        "unit": None,
        "source": "operator",
    }


def test_a_bad_fact_stops_the_whole_table(site):
    db = site["db"]
    rows = [
        {"name": "EV-1", "type": "brick:Exhaust_Fan", "control": "BAS"},
        {"name": "EV-2", "type": "brick:Exhaust_Fan", "control": "screw"},
    ]
    kw = {"defaults": {"located_in": "Building A"}}
    r = ops.import_equipment(db, rows=rows, commit=True, **kw)
    assert not r.committed and r.ready.gap == 1
    assert "control_type: not one of the 2 standard values" in r.rows[0].problems[0]
    assert "EV-1" not in _eq(db)

    for source in ("operator", "CMMS export!", "x" * 80):
        bad = ops.import_equipment(db, rows=rows[:1], source=source, **kw)
        assert not bad.ok and "source is a short code" in bad.problems[0], source
    # a plan is built as it was shown: its source is not changed at the commit
    plan = ops.import_equipment(db, rows=rows[:1], source="cmms", **kw).plan
    late = ops.import_equipment(db, plan=plan, source="other", commit=True)
    assert not late.committed and "to change source" in late.problems[0]
    assert ops.import_equipment(db, plan=plan, commit=True).source == "cmms"

    unknown = ops.import_equipment(db, rows=rows[:1], columns={"colour": "control"}, **kw)
    assert "nor a fact's key" in unknown.problems[0]


def test_an_owners_fact_for_one_class_is_not_taken_by_another(site):
    db = site["db"]
    assert ops.define_attribute(db, "valve_cv", "Cv", [VAV], "number", commit=True).ok
    assert "valve_cv" in {d.key for d in ops.attribute_defs(db, VAV).defs}
    assert "valve_cv" not in {d.key for d in ops.attribute_defs(db, "brick:AHU").defs}
    rows = [
        {"name": "VAV-7", "type": VAV, "cv": "4.5"},
        {"name": "AHU-9", "type": "brick:AHU", "cv": "9"},
    ]
    r = ops.import_equipment(db, rows=rows, defaults={"located_in": "Building A"})
    assert r.attribute_columns == {"valve_cv": "cv"}
    by_name = {x.name: x for x in r.rows}
    assert not by_name["VAV-7"].problems and by_name["VAV-7"].attributes == 1
    assert "is not a fact for brick:AHU" in by_name["AHU-9"].problems[0]


def test_an_equipments_facts_are_published(site):
    db = site["db"]
    store = FakeStore()
    assert ops.set_attribute(db, "EF-1", "control_type", NONE, commit=True).ok
    assert ops.set_attribute(db, "EF-1", "model_number", "AVC112", commit=True).ok
    for area in ("spatial", "mechanical"):
        r = pub.publish(db, area, "Building A", by="sam", commit=True, store=store)
        assert r.committed, r.problems
    ef = next(e for e in store.tables["equipment"] if e["equipment_name"] == "EF-1")
    rows = {a["key"]: a for a in store.tables["attribute"] if a["entity_id"] == ef["equipment_id"]}
    assert rows["control_type"]["value_text"] == NONE
    assert rows["control_type"]["label"] == "Control"
    assert (
        rows["model_number"]["value_text"] == "AVC112" and rows["model_number"]["label"] == "Model"
    )


def test_the_assistant_can_set_one_and_load_a_table(site):
    from mcp import Client

    from plenum.mcp_server import INSTRUCTIONS, build_server

    rows = [{"name": "EV-1", "type": "brick:Exhaust_Fan", "control": NONE, "model": "AVV112"}]
    table = {"rows": rows, "defaults": {"located_in": "Building A"}, "source": "cmms"}

    async def go():
        async with Client(build_server(TEST_URL)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert "source" in tools["import_equipment"].input_schema["properties"]
            assert "equipment" in tools["set_attribute"].description
            assert "control_type" in tools["attribute_defs"].description
            one = await c.call_tool(
                "set_attribute",
                {"target": "EF-1", "key": "control_type", "value": "BAS", "commit": True},
            )
            dry = await c.call_tool("import_equipment", table)
            plan = json.loads(dry.content[0].text)["plan"]
            built = await c.call_tool("import_equipment", {"plan": plan, "commit": True})
            read = await c.call_tool("equipment", {"name": "EV-1"})
        return one, built, read

    one, built, read = (json.loads(r.content[0].text) for r in anyio.run(go))
    assert one["committed"] and one["after"]["value"] == "BAS"
    assert built["committed"] and built["attributes"] == 2 and built["source"] == "cmms"
    assert read["equipment"][0]["attributes"] == {"control_type": NONE, "model_number": "AVV112"}
    assert "control_type" in INSTRUCTIONS and "`source`" in INSTRUCTIONS


def test_the_help_says_how_and_names_the_control():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    panel = (root / "ui/src/EquipmentFacts.tsx").read_text()
    text = ops.help("mechanical").text
    assert "**Facts**" in text and "<h3>Facts</h3>" in panel
    assert "None (mechanical)" in text and "Many at once: a table" in text
    assert "EquipmentFacts" in (root / "ui/src/pages/Mechanical.tsx").read_text()
