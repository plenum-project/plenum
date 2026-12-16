"""0.42.0: virtual points on meters that share a name, the meter around the
form, synced inputs and what a formula can use (ops/virtual.py;
src/plenum/help/integration.md, Virtual points)."""

import pytest

from plenum import ops
from plenum.ops import virtual
from tests.test_points import BRICK_POINTS, world  # noqa: F401  (fixture)

ZAT = "Zone Air Temperature Sensor"
CLS = "brick:Zone_Air_Temperature_Sensor"

METERS = """
brick:Meter a owl:Class ; rdfs:label "Meter" ; rdfs:subClassOf brick:Equipment .
brick:Water_Meter a owl:Class ; rdfs:label "Water Meter" ; rdfs:subClassOf brick:Meter .
brick:Chilled_Water_Meter a owl:Class ; rdfs:label "Chilled Water Meter" ;
    rdfs:subClassOf brick:Water_Meter .
"""


def _ok(r):
    assert r.ok, r.problems
    return r.target.id


@pytest.fixture
def meters(world, tmp_path):  # noqa: F811
    """Three chilled water meters of one name in three buildings, under one
    meter at a plant; each submeter has one point (a virtual point reading
    VAV-201's temperature, standing in for a usage point)."""
    db = world["db"]
    ttl = tmp_path / "Brick-meters.ttl"
    ttl.write_text(BRICK_POINTS + METERS)
    ops.brick_load(db, ttl)
    cp = world["cp"]
    r = ops.bind_points(db, world["vav"], [{"point": cp["ZN-T"], "brick_class": CLS}], commit=True)
    assert r.committed
    zat = r.points[0].id
    site = _ok(ops.create(db, "Campus B", "rec:Site", commit=True))
    places = {n: _ok(ops.create(db, n, "rec:Building", site, commit=True)) for n in "PGH"}
    plant = _ok(ops.create(db, "Plant", "rec:Building", site, commit=True))
    cls = "brick:Chilled_Water_Meter"
    top = _ok(ops.add_equipment(db, "Load Staging", cls, located_in=plant, commit=True))
    subs = {}
    for n, where in places.items():
        subs[n] = m = _ok(ops.add_equipment(db, "CHW Meter", cls, located_in=where, commit=True))
        assert ops.meter_link(db, top, "hasSubMeter", m, commit=True).ok
        r = ops.set_virtual_point(
            db, owner=m, brick_class=CLS, name=ZAT, formula=f"[{zat}]", commit=True
        )
        assert r.ok, r.problems
    assert ops.set_meter_identifier(db, subs["P"], "meter-id", "CHW-P", commit=True).ok
    return {**world, "top": top, "subs": subs, "zat": zat}


def test_a_shared_owner_name_is_refused_not_guessed(meters):
    db, top = meters["db"], meters["top"]
    c = ops.check_virtual_formula(db, top, f"[CHW Meter: {ZAT}]")
    assert not c["ok"]
    said = c["problems"][0]
    assert "3 owners called CHW Meter" in said
    assert "CHW Meter (P, meter ID CHW-P)" in said and "CHW Meter (G)" in said
    # by meter ID, or with the building
    c = ops.check_virtual_formula(db, top, f"[CHW-P: {ZAT}] + [CHW Meter (G): {ZAT}]")
    assert c["ok"], c["problems"]
    assert len({i["id"] for i in c["inputs"]}) == 2
    # written back so that it cannot be mistaken: meter ID first, else the building
    assert c["formula"] == f"[CHW-P: {ZAT}] + [CHW Meter (G): {ZAT}]"
    # Add a point writes the same
    pid = c["inputs"][1]["id"]
    assert ops.virtual_point_ref(db, top, pid) == {"ref": f"[CHW Meter (G): {ZAT}]"}
    # an owner of a name no other shares is written by its name
    assert ops.virtual_point_ref(db, top, meters["zat"]) == {"ref": f"[VAV-201: {ZAT}]"}


def test_the_meter_around_the_form(meters):
    db, top, subs = meters["db"], meters["top"], meters["subs"]
    ctx = ops.virtual_meter_context(db, top)
    assert ctx["meter"]["name"] == "Load Staging" and ctx["parent"] is None
    assert sorted(s["building"] for s in ctx["submeters"]) == ["G", "H", "P"]
    one = next(s for s in ctx["submeters"] if s["building"] == "P")
    assert one["meter_id"] == "CHW-P" and one["points"][0]["ref"] == f"[CHW-P: {ZAT}]"
    usage = ctx["usage"]
    assert usage["brick_class"] == CLS and not usage["missing"]
    assert usage["formula"].count(" + ") == 2 and f"[CHW-P: {ZAT}]" in usage["formula"]
    assert ops.check_virtual_formula(db, top, usage["formula"])["ok"]
    # from below, the meter above
    ctx = ops.virtual_meter_context(db, subs["G"])
    assert ctx["parent"]["name"] == "Load Staging" and ctx["submeters"] == []
    # marked virtual, a submeter with no points says why no total is offered
    assert ops.set_meter_virtual(db, top, True, commit=True).ok
    extra = _ok(ops.add_equipment(db, "CHW Meter 4", "brick:Chilled_Water_Meter", commit=True))
    assert ops.meter_link(db, top, "hasSubMeter", extra, commit=True).ok
    ctx = ops.virtual_meter_context(db, top)
    assert "CHW Meter 4 has none yet" in ctx["why_no_total"]
    assert ctx["usage"]["missing"] == ["CHW Meter 4"]
    # not a meter
    assert ops.virtual_meter_context(db, meters["vav"])["meter"] is None


def test_a_mistake_says_what_a_formula_can_use(meters):
    c = ops.check_virtual_formula(meters["db"], meters["vav"], f"if([{ZAT}], 1, 2)")
    assert not c["ok"] and "a formula can use" in c["problems"][0].lower()
    assert "at most 12 points" in c["problems"][0]


def test_the_step_snaps_to_what_the_page_offers():
    assert [virtual._snap(s) for s in (55, 60, 290, 600, 900, 1000, 90000)] == [
        60, 60, 300, 900, 900, 1800, 86400,
    ]  # fmt: skip
