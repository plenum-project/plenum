"""0.43.0: district loops.

A made-up campus: three plants on one campus chilled water loop; Hall A
takes from it across a heat exchanger, Hall B directly through its pumps.
Brick joins two loops through equipment on both, so that is all Plenum
stores; which loop supplies which is worked out."""

import pytest

from plenum import ops
from tests.test_mechanical import BRICK_LOOPS

BRICK = (
    BRICK_LOOPS
    + """
brick:Chiller a owl:Class ; rdfs:label "Chiller" ; rdfs:subClassOf brick:Equipment .
brick:Chiller_Plant a owl:Class ; rdfs:label "Chiller Plant" ; rdfs:subClassOf brick:Equipment .
brick:Heat_Exchanger a owl:Class ; rdfs:label "Heat Exchanger" ; rdfs:subClassOf brick:Equipment .
brick:Pump a owl:Class ; rdfs:label "Pump" ; rdfs:subClassOf brick:Equipment .
brick:Air_Handling_Unit a owl:Class ; rdfs:label "Air Handling Unit" ;
    rdfs:subClassOf brick:Equipment .
brick:Meter a owl:Class ; rdfs:label "Meter" ; rdfs:subClassOf brick:Equipment .
"""
)


def _id(r):
    assert r.ok, r.problems
    return r.target.id


@pytest.fixture
def campus(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK)
    ops.brick_load(db, ttl)
    site = _id(ops.create(db, "Campus", "rec:Site", commit=True))
    c = {"db": db, "site": site}
    for b in ("Plant 1", "Plant 2", "Plant 3", "Hall A", "Hall B"):
        c[b] = _id(ops.create(db, b, "rec:Building", site, commit=True))
    c["campus"] = _id(
        ops.add_collection(
            db, "Campus CHW", "brick:Chilled_Water_Loop", located_in=site, commit=True
        )
    )
    for i in (1, 2, 3):
        c[f"ch{i}"] = _id(
            ops.add_equipment(
                db, "CH-1", "brick:Chiller_Plant", located_in=c[f"Plant {i}"], on=[c["campus"]],
                commit=True,
            )
        )  # fmt: skip
    for hall in ("Hall A", "Hall B"):
        c[hall + " loop"] = _id(
            ops.add_collection(
                db, "CHW loop", "brick:Chilled_Water_Loop", located_in=c[hall], commit=True
            )
        )
        c[hall + " ahu"] = _id(
            ops.add_equipment(
                db, "AHU-1", "brick:Air_Handling_Unit", located_in=c[hall],
                on=[c[hall + " loop"]], commit=True,
            )
        )  # fmt: skip
    c["hx"] = _id(
        ops.add_equipment(db, "HX-1", "brick:Heat_Exchanger", located_in=c["Hall A"], commit=True)
    )
    c["pumps"] = _id(
        ops.add_equipment(db, "CHWP-1", "brick:Pump", located_in=c["Hall B"], commit=True)
    )
    return c


def _loops(db, under=None):
    return {
        (c.name, c.building.name if c.building else None): c
        for c in ops.mechanical(db, under=under).collections
    }


def test_connect_puts_the_joint_on_both_loops_and_reads_the_direction(campus):
    db = campus["db"]
    dry = ops.connect_loops(db, campus["Hall A loop"], campus["campus"], campus["hx"])
    assert dry.ok and not dry.committed and dry.after["links_added"] == 2
    r = ops.connect_loops(db, campus["Hall A loop"], campus["campus"], campus["hx"], commit=True)
    assert r.committed and not r.notes, r.notes
    # direct: the building's pumps are the joint
    r = ops.connect_loops(db, campus["Hall B loop"], campus["campus"], campus["pumps"], commit=True)
    assert r.committed

    loops = _loops(db)
    hall_a = loops[("CHW loop", "Hall A")]
    assert [s["loop"].name for s in hall_a.supplied_by] == ["Campus CHW"]
    assert [v.name for v in hall_a.supplied_by[0]["via"]] == ["HX-1"]
    assert sorted(s["via"][0].name for s in loops[("Campus CHW", "Campus")].supplies) == [
        "CHWP-1",
        "HX-1",
    ]
    # again: nothing to add
    again = ops.connect_loops(
        db, campus["Hall A loop"], campus["campus"], campus["hx"], commit=True
    )
    assert again.after["links_added"] == 0 and again.notes


def test_said_backwards_is_noted(campus):
    db = campus["db"]
    r = ops.connect_loops(db, campus["campus"], campus["Hall A loop"], campus["hx"], commit=True)
    assert r.committed
    assert any("Campus CHW as the supplying side" in n for n in r.notes)


def test_refused_joints(campus, tmp_path):
    db = campus["db"]
    meter = _id(
        ops.add_equipment(db, "BTU-1", "brick:Meter", located_in=campus["Hall A"], commit=True)
    )
    r = ops.connect_loops(db, campus["Hall A loop"], campus["campus"], meter)
    assert not r.ok and "meter" in r.problems[0]
    assert not ops.connect_loops(db, campus["Hall A loop"], campus["Hall A loop"], campus["hx"]).ok
    air = _id(
        ops.add_collection(
            db, "Air loop", "brick:Air_Loop", located_in=campus["Hall A"], commit=True
        )
    )
    r = ops.connect_loops(db, air, campus["campus"], campus["hx"])
    assert not r.ok and "water" in r.problems[0]


def test_a_building_shows_its_own_and_where_its_water_comes_from(campus):
    db = campus["db"]
    for hall, joint in (("Hall A", "hx"), ("Hall B", "pumps")):
        assert ops.connect_loops(
            db, campus[hall + " loop"], campus["campus"], campus[joint], commit=True
        ).committed
    m = ops.mechanical(db, under=campus["Hall A"])
    names = {(e.name, e.building.name, e.edge) for e in m.equipment}
    assert ("HX-1", "Hall A", False) in names and ("AHU-1", "Hall A", False) in names
    # the plants on the supplying loop, as edges; never Hall B
    assert {n for n in names if n[2]} == {("CH-1", f"Plant {i}", True) for i in (1, 2, 3)}
    assert not [n for n in names if n[1] == "Hall B"]
    campus_loop = next(c for c in m.collections if c.name == "Campus CHW")
    assert {x.id for x in campus_loop.members} == {
        campus["hx"],
        campus["ch1"],
        campus["ch2"],
        campus["ch3"],
    }


def test_the_building_filter_stops_at_another_buildings_equipment(campus):
    """A feeds link into another building is shown, and not walked past."""
    db = campus["db"]
    assert ops.relate(db, campus["Hall A ahu"], "feeds", campus["Hall B ahu"], commit=True).ok
    far = _id(
        ops.add_equipment(db, "VAV-9", "brick:Equipment", located_in=campus["Hall B"], commit=True)
    )
    assert ops.relate(db, campus["Hall B ahu"], "feeds", far, commit=True).ok
    m = ops.mechanical(db, under=campus["Hall A"])
    shown = {e.name: e.edge for e in m.equipment}
    assert "VAV-9" not in shown  # past the edge
    edge = [e for e in m.equipment if e.edge]
    assert [(e.name, e.building.name) for e in edge] == [("AHU-1", "Hall B")]


def test_the_campus_loop_is_published_once_on_the_site(campus):
    """Each hall publishes the campus loop it reaches; the store has one row,
    with no building, and each hall's loop names where its water comes from."""
    from plenum.ops import publish as pub
    from tests.test_publish import FakeStore

    db, store = campus["db"], FakeStore()
    for hall, joint in (("Hall A", "hx"), ("Hall B", "pumps")):
        assert ops.connect_loops(
            db, campus[hall + " loop"], campus["campus"], campus[joint], commit=True
        ).committed
    assert pub.publish(db, "buildings", commit=True, store=store).committed
    st = {b.name: b for b in pub.publish_status(db).buildings}
    assert (
        st["Hall A"].mechanical.count == 3
    )  # its loop, AHU-1, HX-1: the campus loop is the site's
    for hall in ("Hall A", "Hall B"):
        for area in ("spatial", "mechanical"):
            r = pub.publish(db, area, hall, commit=True, store=store)
            assert r.committed, r.problems
    t = store.tables
    loops = {(r["loop_name"], r["building_name"]): r for r in t["loop"]}
    assert sorted(loops) == [("CHW loop", "Hall A"), ("CHW loop", "Hall B"), ("Campus CHW", None)]
    campus_row = loops[("Campus CHW", None)]
    assert campus_row["building_id"] is None and campus_row["supplied_by_loop_id"] is None
    hall_a = loops[("CHW loop", "Hall A")]
    assert hall_a["supplied_by_loop_name"] == "Campus CHW"
    assert hall_a["via_equipment_name"] == "HX-1"
    assert loops[("CHW loop", "Hall B")]["via_equipment_name"] == "CHWP-1"
    # each says its site (0.49.1): its building's, or the one it is placed on
    with db.cursor() as cur:
        cur.execute("select id::text from entity where name = 'Campus'")
        (site,) = cur.fetchone()
    assert {(str(r["site_id"]), r["site_name"]) for r in t["loop"]} == {(site, "Campus")}
    assert {r["site_code"] for r in t["loop"]} == {b["site_code"] for b in t["building"]}
    # the campus loop's members: those published (the plants are not)
    on_campus = sorted(
        r["equipment_name"] for r in t["loop_member"] if r["loop_name"] == "Campus CHW"
    )
    assert on_campus == ["CHWP-1", "HX-1"]
    assert len([r for r in t["entity"] if r["entity_name"] == "Campus CHW"]) == 1
    assert not pub.publish_status(db).unplaced.get("loops")  # on the site: placed


def test_a_loop_under_no_site_has_none(campus):
    """A building with no site, and a campus loop placed on a region that is no
    site: neither loop is given one."""
    from plenum.ops import publish as pub
    from tests.test_publish import FakeStore

    db, store = campus["db"], FakeStore()
    assert ops.connect_loops(
        db, campus["Hall A loop"], campus["campus"], campus["hx"], commit=True
    ).committed
    with db.cursor() as cur:
        cur.execute(
            "update entity set brick_class = (select iri from brick_class where curie = %s) "
            "where name = 'Campus'",
            ("rec:Region",),
        )
        assert cur.rowcount == 1
    db.commit()
    for area, hall in (("buildings", None), ("spatial", "Hall A"), ("mechanical", "Hall A")):
        r = pub.publish(db, area, hall, commit=True, store=store)
        assert r.committed, r.problems
    rows = store.tables["loop"]
    assert {r["loop_name"] for r in rows} == {"CHW loop", "Campus CHW"}
    assert {(r["site_id"], r["site_code"], r["site_name"]) for r in rows} == {(None, None, None)}


def test_a_campus_loop_on_the_site_shows_in_each_building_to_join_to(campus):
    m = ops.mechanical(campus["db"], under=campus["Hall B"])
    assert "Campus CHW" in {c.name for c in m.collections}
    assert not [e for e in m.equipment if e.edge]  # nothing joined yet: no plants shown
