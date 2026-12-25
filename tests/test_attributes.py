"""Facts the operator types in, and the vocabulary behind them."""

from pathlib import Path

import pytest

from plenum import ops

EX = Path(__file__).parent.parent / "examples"
BUILDINGS = (EX / "archibus-buildings-sample.csv", EX / "mappings" / "archibus-buildings.toml")
ROOMS = (EX / "archibus-rooms-sample.csv", EX / "mappings" / "archibus-rooms.toml")
ROOM = "1001-01-A1001"  # has an archibus `area`


def _current(conn, target, key):
    node = ops.tree(conn, root=target, depth=0).roots[0]
    return next((a for a in node.attributes if a.key == key), None)


@pytest.fixture
def loaded(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    return db


def test_defs_follow_the_class_and_its_ancestors(db):
    b = {d.key for d in ops.attribute_defs(db, "rec:Building").defs}
    assert {"address_line_1", "city", "latitude", "tz", "year_built", "area", "gross_area"} <= b
    assert "level_number" not in b and "max_occupancy" not in b
    h = {d.key for d in ops.attribute_defs(db, "rec:Hospital").defs}
    assert h == b  # a Hospital is a Building
    s = {d.key for d in ops.attribute_defs(db, "rec:Site").defs}
    assert "city" in s and "tz" not in s and "year_built" not in s  # tz is per building
    assert {d.key for d in ops.attribute_defs(db, "rec:Level").defs} >= {"level_number", "area"}
    assert {d.key for d in ops.attribute_defs(db, "rec:Room").defs} >= {"area", "max_occupancy"}
    # every standard key says what it is in Brick/REC or Haystack
    for d in ops.attribute_defs(db).defs:
        # ... but one: how an equipment is controlled is in none of them (0044)
        assert d.origin == "plenum", d.key
        # ... and a design fact (0.49.0), said in ASHRAE 223 by quantity kind and aspect
        said = d.brick_property or d.haystack_tag or d.aspects
        assert said or d.key == "control_type", d.key
    tz = next(d for d in ops.attribute_defs(db, "rec:Building").defs if d.key == "tz")
    assert tz.brick_property is None and tz.haystack_tag == "tz"


def test_set_attribute_types_by_definition_and_wins_over_the_source(loaded):
    assert _current(loaded, ROOM, "area").source_system == "archibus"
    dry = ops.set_attribute(loaded, ROOM, "area", "1,234.5")
    assert not dry.committed and dry.after == {"value": 1234.5, "unit": "ft²"}
    r = ops.set_attribute(loaded, ROOM, "area", "1,234.5", by="sam", commit=True)
    assert r.committed
    cur = _current(loaded, ROOM, "area")
    assert cur.source_system == "operator" and cur.value == 1234.5 and cur.confidence == 1.0
    # the source's value is still there beside it
    node = ops.tree(loaded, root=ROOM, depth=0).roots[0]
    srcs = {a.source_system for a in node.all_attributes if a.key == "area"}
    assert srcs == {"archibus", "operator"}
    # a reload does not overwrite the operator's value
    ops.load_locations(loaded, *ROOMS, commit=True)
    assert _current(loaded, ROOM, "area").source_system == "operator"
    # typed by definition, on a building
    assert (
        ops.set_attribute(loaded, "1001", "year_built", "2014", commit=True).after["value"] == 2014
    )
    bad = ops.set_attribute(loaded, "1001", "year_built", "twenty", commit=True)
    assert bad.problems and "year_built" in bad.problems[0]
    assert ops.set_attribute(loaded, "1001", "tz", "America/Los_Angeles", commit=True).committed
    assert ops.set_attribute(loaded, "1001", "tz", "America/Los_Angeles", commit=True).problems == [
        "unchanged"
    ]
    assert [e.action for e in node.edits] == ["set_attribute"]


def test_clear_attribute_reveals_the_source_again(loaded):
    ops.set_attribute(loaded, ROOM, "area", 1, commit=True)
    assert _current(loaded, ROOM, "area").source_system == "operator"
    c = ops.clear_attribute(loaded, ROOM, "area", commit=True)
    assert c.committed and c.action == "clear_attribute"
    assert _current(loaded, ROOM, "area").source_system == "archibus"
    assert ops.clear_attribute(loaded, ROOM, "area", commit=True).problems
    # an empty value through set_attribute is a clear too
    ops.set_attribute(loaded, "1001", "city", "San Francisco", commit=True)
    assert ops.set_attribute(loaded, "1001", "city", "  ", commit=True).action == "clear_attribute"


def test_bespoke_key_is_stored_and_can_be_promoted(loaded):
    r = ops.set_attribute(loaded, "1001", "seismic_rating", "SPC-4", commit=True)
    assert r.committed and _current(loaded, "1001", "seismic_rating").value == "SPC-4"
    n = ops.set_attribute(loaded, "1001", "cost_center", "700001", commit=True)
    assert n.after["value"] == 700001  # looks like a number, stored as one
    d = ops.define_attribute(
        loaded, "Seismic Rating", "Seismic rating", ["rec:Building"], by="sam", commit=True
    )
    assert d.committed and d.after["key"] == "seismic_rating"
    defs = ops.attribute_defs(loaded, "rec:Hospital").defs
    mine = next(x for x in defs if x.key == "seismic_rating")
    assert mine.origin == "operator" and mine.grp == "owner" and mine.label == "Seismic rating"
    assert ops.define_attribute(loaded, "area", "x", ["rec:Building"], commit=True).problems
    assert ops.define_attribute(loaded, "x", "x", ["rec:Nope"], commit=True).problems
    assert ops.define_attribute(loaded, "x", "x", [], commit=True).problems


def test_node_carries_defs(loaded):
    node = ops.tree(loaded, root="1001", depth=0).roots[0]
    assert {d.key for d in node.defs} >= {"area", "tz", "city"}


def test_choices_come_from_the_standards_and_are_enforced(loaded):
    defs = {d.key: d for d in ops.attribute_defs(loaded, "rec:Building").defs}
    assert len(defs["primary_function"].choices) == 86  # Brick's BuildingPrimaryFunctionShape
    assert "Hospital (General Medical & Surgical)" in defs["primary_function"].choices
    assert "America/Los_Angeles" in defs["tz"].choices and len(defs["tz"].choices) > 400
    assert defs["city"].choices is None
    bad = ops.set_attribute(loaded, "1001", "primary_function", "Hospital", commit=True)
    assert bad.problems and "standard values" in bad.problems[0]
    ok = ops.set_attribute(loaded, "1001", "primary_function", "medical office", commit=True)
    assert ok.committed and ok.after["value"] == "Medical Office"  # canonical spelling
    assert (
        ops.set_attribute(loaded, "1001", "tz", "america/los_angeles", commit=True).after["value"]
        == "America/Los_Angeles"
    )
    assert ops.set_attribute(loaded, "1001", "tz", "Pacific", commit=True).problems
