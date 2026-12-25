"""0.49.0: a standard set of design facts for equipment. A chiller's design
capacity, a pump's design flow and head, a motor's power are fields of their
type at every site, each with a unit; a value may be given in another unit of
the same kind and in no other; a design schedule loads as a table whose
headers may say their units; the facts are published, and written to ASHRAE
223 as quantifiable properties with a quantity kind and aspects."""

import re
from pathlib import Path

import pytest

from plenum import ops
from plenum.ops import publish as pub
from tests.test_publish import FakeStore

pytest.importorskip("brickschema")
ROOT = Path(__file__).resolve().parents[1]
S = "http://data.ashrae.org/standard223#"
QK = "http://qudt.org/vocab/quantitykind/"


@pytest.fixture(scope="module")
def demo(db_module):
    """The sample building (real Brick), with a small plant added to it."""
    from plenum.ops.demo import demo as build

    db = db_module
    assert not getattr(build(db, commit=True), "problems", None)
    building = ops.s223_checks(db).buildings[0].building_id
    for name, cls in (("CH-1", "brick:Chiller"), ("CHWP-1", "brick:Chilled_Water_Pump")):
        assert ops.add_equipment(db, name, cls, located_in=building, commit=True).ok
    return db


def _design(db, cls):
    return {d.key: d for d in ops.attribute_defs(db, cls).defs if d.grp == "design"}


def _facts(db, name):
    e = next(e for e in ops.mechanical(db).equipment if e.name == name)
    return {k: (v["value"], v["unit"]) for k, v in e.attributes.items()}


def test_each_type_has_its_own_design_facts(demo):
    chiller = _design(demo, "brick:Chiller")
    assert {
        "design_cooling_capacity",
        "design_cop",
        "design_kw_per_ton",
        "design_chilled_water_flow",
        "design_chilled_water_supply_temperature",
        "design_condenser_water_flow",
        "rated_power_input",
    } <= set(chiller)
    cap = chiller["design_cooling_capacity"]
    assert (cap.unit, cap.datatype, cap.origin) == ("tonref", "number", "plenum")
    assert cap.quantity_kind == QK + "HeatFlowRate" and cap.aspects == ["Nominal"]
    assert cap.brick_property == "https://brickschema.org/schema/Brick#coolingCapacity"
    assert chiller["rated_power_input"].aspects == ["Rated"]

    pump = _design(demo, "brick:Chilled_Water_Pump")  # a kind of pump takes a pump's
    assert {"design_flow", "design_head", "motor_power", "design_efficiency"} <= set(pump)
    assert "design_cooling_capacity" not in pump and pump["design_head"].unit == "ftH₂O"
    box = _design(demo, "brick:VAV")
    assert box["design_minimum_airflow"].aspects == ["Nominal", "Minimum"]
    assert "design_cooling_maximum_airflow" in box and "design_airflow" not in box
    assert {"design_airflow", "design_minimum_outside_airflow"} <= set(_design(demo, "brick:AHU"))
    # Brick makes a coil a heat exchanger and a boiler a water heater: neither takes the other's
    coil = _design(demo, "brick:Hot_Water_Coil")
    assert "design_entering_water_temperature" in coil and "design_source_flow" not in coil
    assert "design_source_flow" in _design(demo, "brick:Heat_Exchanger")
    assert "storage_volume" not in _design(demo, "brick:Boiler")
    # a thing with nothing designed about it has none, and every equipment keeps the asset's
    assert not _design(demo, "brick:Equipment") and not _design(demo, "brick:Damper")
    assert not _design(demo, "rec:Room")
    assert "manufacturer" in {d.key for d in ops.attribute_defs(demo, "brick:Chiller").defs}


def test_every_design_fact_is_a_number_with_a_unit_plenum_knows(demo):
    with demo.cursor() as cur:
        cur.execute(
            "select d.key, d.datatype, d.unit, u.qudt_iri, d.quantity_kind, d.aspects "
            "from attribute_def d left join unit u on u.symbol = d.unit where d.grp = 'design'"
        )
        rows = cur.fetchall()
        # every class named is one of the Brick in use, or a spelling another release keeps
        cur.execute(
            "select distinct c from attribute_def d, unnest(d.applies_to || d.not_for) c "
            "where d.grp = 'design' except select curie from brick_class"
        )
        assert {r[0] for r in cur.fetchall()} <= {"brick:Heat_Pump"}
    demo.rollback()
    assert len(rows) >= 45
    for key, datatype, unit, qudt, kind, aspects in rows:
        assert datatype == "number" and aspects, key
        assert set(aspects) <= {"Nominal", "Rated", "Maximum", "Minimum"}, key
        if unit is None:
            assert key in ("design_cop", "design_heating_cop"), key
        else:
            assert qudt and qudt.startswith("http://qudt.org/vocab/unit/"), key
        assert kind is None or kind.startswith(QK), key
    doc = (ROOT / "docs/design-facts.md").read_text()
    assert not [key for key, *_ in rows if f"`{key}`" not in doc]


def test_a_value_takes_another_unit_of_the_same_kind_and_no_other(demo):
    assert ops.set_attribute(demo, "CH-1", "design_cooling_capacity", "500", commit=True).ok
    assert _facts(demo, "CH-1")["design_cooling_capacity"] == (500, "tonref")
    # a metric site says kW, however it spells it; the unit is kept with the value
    r = ops.set_attribute(demo, "CH-1", "design_cooling_capacity", "1758", "kilowatts", commit=True)
    assert r.ok and _facts(demo, "CH-1")["design_cooling_capacity"] == (1758, "kW")
    tons = ops.set_attribute(demo, "CH-1", "design_cooling_capacity", "500", "tons")
    assert tons.ok and tons.after["unit"] == "tonref"  # a ton here is a ton of refrigeration
    wrong = ops.set_attribute(demo, "CH-1", "design_cooling_capacity", "500", "gpm", commit=True)
    assert not wrong.ok and "unit of air or liquid flow" in wrong.problems[0]
    unknown = ops.set_attribute(demo, "CH-1", "design_cooling_capacity", "500", "furlongs")
    assert not unknown.ok and "not a unit Plenum knows" in unknown.problems[0]
    assert ops.set_attribute(demo, "CH-1", "design_cop", "6.1", commit=True).ok
    assert not ops.set_attribute(demo, "CH-1", "design_cop", "good").ok
    ratio = ops.set_attribute(demo, "CH-1", "design_cop", "6.1", "kW")
    assert not ratio.ok and "has no unit" in ratio.problems[0]
    # a fact of another type is kept as given, and said not to be one of this type's
    odd = ops.set_attribute(demo, "CH-1", "design_head", "5")
    assert odd.ok and "design fact of brick:Pump" in odd.notes[0]
    assert not ops.set_attribute(demo, "CH-1", "design_cop", "6.2").notes
    # a fact of the site's own with a unit Plenum does not know is left as it was
    assert ops.define_attribute(
        demo, "blade_count", "Blades", ["brick:Fan"], "integer", "blades", commit=True
    ).ok


def test_a_design_schedule_is_a_table_and_a_header_may_say_its_unit(demo):
    rows = [
        {
            "name": "CHWP-1",
            "type": "brick:Chilled_Water_Pump",
            "Design flow (L/s)": "63",
            "design_head [ft wc]": "85",
            "Motor power": "40",
        },
        {
            "name": "CH-2",
            "type": "brick:Chiller",
            "Design cooling capacity": "450",
            "Design COP (cooling)": "6.3",
        },
    ]
    building = ops.s223_checks(demo).buildings[0].building_id
    kw = {"defaults": {"located_in": building}, "source": "schedule"}
    dry = ops.import_equipment(demo, rows=rows, **kw)
    assert dry.ok, (dry.problems, [r.problems for r in dry.rows])
    assert dry.attribute_units == {"design_flow": "L/s", "design_head": "ft wc"}
    assert dry.attribute_columns["design_cop"] == "Design COP (cooling)"
    r = ops.import_equipment(demo, plan=dry.plan, commit=True)
    assert r.committed and r.attributes == 5
    pump = _facts(demo, "CHWP-1")
    assert pump["design_flow"] == (63, "L/s") and pump["design_head"] == (85, "ftH₂O")
    assert pump["motor_power"] == (40, "hp")
    assert _facts(demo, "CH-2")["design_cooling_capacity"] == (450, "tonref")
    # a unit of another kind in a header stops the table, and a fact of another type its row
    bad = ops.import_equipment(
        demo, rows=[{"name": "CHWP-2", "type": "brick:Pump", "Design flow (psi)": "9"}], **kw
    )
    assert not bad.ok and "unit of pressure" in bad.rows[0].problems[0]
    other = ops.import_equipment(
        demo, rows=[{"name": "CHWP-2", "type": "brick:Pump", "Design airflow": "9"}], **kw
    )
    assert not other.ok and "is not a fact for" in other.rows[0].problems[0]


def test_design_facts_are_published_with_their_units(demo):
    building = ops.s223_checks(demo).buildings[0].building_id
    store = FakeStore()
    for area in ("spatial", "mechanical"):
        r = pub.publish(demo, area, building, by="sam", commit=True, store=store)
        assert r.committed, r.problems
    rows = {(a["entity_name"], a["key"]): a for a in store.tables["attribute"]}
    flow = rows[("CHWP-1", "design_flow")]
    assert (flow["label"], flow["value_number"], flow["unit"]) == ("Design flow", 63.0, "L/s")
    assert rows[("CH-1", "design_cooling_capacity")]["unit"] == "kW"
    assert rows[("CH-1", "design_cop")]["unit"] is None


def test_the_223_export_says_a_design_fact_as_a_property_with_its_aspects(demo, tmp_path):
    from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef

    s223, qudt = Namespace(S), Namespace("http://qudt.org/schema/qudt/")
    ops.export_223(demo, tmp_path / "b.ttl")
    g = Graph().parse(tmp_path / "b.ttl", format="turtle")
    chiller = next(s for s in g.subjects(RDFS.label, Literal("CH-1")))
    props = {str(p).rsplit("/", 1)[1]: p for p in g.objects(chiller, s223.hasProperty)}
    cap = props["design_cooling_capacity"]
    assert str(cap) == f"{chiller}/design_cooling_capacity"
    assert (cap, RDF.type, s223.QuantifiableProperty) in g
    assert float(g.value(cap, s223.hasValue)) == 1758.0
    assert g.value(cap, qudt.hasUnit) == URIRef("http://qudt.org/vocab/unit/KiloW")
    assert g.value(cap, qudt.hasQuantityKind) == URIRef(QK + "HeatFlowRate")
    assert g.value(cap, s223.hasAspect) == s223["Aspect-Nominal"]
    # a ratio has no unit in Plenum; 223 wants one on every value, and QUDT has one for that
    unitless = URIRef("http://qudt.org/vocab/unit/UNITLESS")
    assert g.value(props["design_cop"], qudt.hasUnit) == unitless
    # the 223 check finds nothing against the standard in them
    pytest.importorskip("shifty")
    building = ops.s223_checks(demo).buildings[0]
    r = ops.s223_check(demo, building.building_id, by="t", keep=False)
    assert r.ran and r.broken == 0, [g for g in r.groups if g["kind"] != "missing"]


def test_the_help_the_docs_and_the_assistant_say_so():
    from plenum.mcp_server import INSTRUCTIONS

    text = ops.help("mechanical").text
    assert "Design facts" in text and "Design cooling capacity" in text
    assert "Design airflow (L/s)" in text
    assert "does not come with a list" not in text
    assert "design_cooling_capacity" in INSTRUCTIONS
    panel = (ROOT / "ui/src/EquipmentFacts.tsx").read_text()
    assert re.search(r"Design", panel)
    assert "0.49.0" in (ROOT / "CHANGELOG.md").read_text()
