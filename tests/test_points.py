"""Points onto equipment and spaces, named from Brick (decisions 2026-11-09).

The device in these tests is the example VAV: its points are called ZN-T,
ZN-T-SP, DMPR-POS, OCC and MODE — names only its programmer chose."""

import pytest

from plenum import ops
from tests.test_acquisition import LEARNED, _imported

BRICK_POINTS = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.0" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Sensor a owl:Class ; rdfs:label "Sensor" ; rdfs:subClassOf brick:Point .
brick:Temperature_Sensor a owl:Class ; rdfs:label "Temperature Sensor" ;
    rdfs:subClassOf brick:Sensor .
brick:Zone_Air_Temperature_Sensor a owl:Class ; rdfs:label "Zone Air Temperature Sensor" ;
    rdfs:subClassOf brick:Temperature_Sensor .
brick:Mixed_Air_Temperature_Sensor a owl:Class ; rdfs:label "Mixed Air Temperature Sensor" ;
    rdfs:subClassOf brick:Temperature_Sensor .
brick:Pressure_Sensor a owl:Class ; rdfs:label "Pressure Sensor" ; rdfs:subClassOf brick:Sensor .
brick:Building_Air_Static_Pressure_Sensor a owl:Class ;
    rdfs:label "Building Air Static Pressure Sensor" ; rdfs:subClassOf brick:Pressure_Sensor .
brick:Setpoint a owl:Class ; rdfs:label "Setpoint" ; rdfs:subClassOf brick:Point .
brick:Zone_Air_Temperature_Setpoint a owl:Class ; rdfs:label "Zone Air Temperature Setpoint" ;
    rdfs:subClassOf brick:Setpoint .
brick:Old_Sensor a owl:Class ; rdfs:label "Old Sensor" ; rdfs:subClassOf brick:Sensor ;
    owl:deprecated true .
"""

ZAT = "brick:Zone_Air_Temperature_Sensor"
ZSP = "brick:Zone_Air_Temperature_Setpoint"
MAT = "brick:Mixed_Air_Temperature_Sensor"


@pytest.fixture
def world(db, tmp_path):
    """A building with a room, two VAVs, and one controller with learned points."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK_POINTS)
    ops.brick_load(db, ttl)

    def ok(r):
        assert r.ok, r.problems
        return r.target.id

    site = ok(ops.create(db, "Campus", "rec:Site", commit=True))
    building = ok(ops.create(db, "Building A", "rec:Building", site, commit=True))
    room = ok(ops.create(db, "Room 210", "rec:Room", building, commit=True))
    vav = ok(ops.add_equipment(db, "VAV-201", located_in=building, commit=True))
    vav2 = ok(ops.add_equipment(db, "VAV-202", located_in=building, commit=True))
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    cp = {p.name: p.id for p in ops.learned_points(db, "VAV_201").points}
    return {"db": db, "building": building, "room": room, "vav": vav, "vav2": vav2, "cp": cp}


def _problem(r):
    assert not r.ok and not r.committed
    return r.problems


def test_a_point_is_named_for_what_it_is_not_what_the_controller_calls_it(world):
    db, cp = world["db"], world["cp"]
    r = ops.bind_points(
        db,
        world["vav"],
        [{"point": cp["ZN-T"], "brick_class": ZAT}, {"point": cp["ZN-T-SP"], "brick_class": ZSP}],
        by="sam",
        commit=True,
    )
    assert r.ok and r.committed and r.target.name == "VAV-201"
    assert [(p.name, p.curie) for p in r.points] == [
        ("Zone Air Temperature Sensor", ZAT),
        ("Zone Air Temperature Setpoint", ZSP),
    ]
    # on the equipment, in the model, under the standard name; the device's name beside it
    node = ops.tree(db, root=world["vav"], depth=1, attributes=False).roots[0]
    assert [(c.name, c.point["source_name"]) for c in node.children] == [
        ("Zone Air Temperature Sensor", "ZN-T"),
        ("Zone Air Temperature Setpoint", "ZN-T-SP"),
    ]
    bound = {p.name: p.bound_to for p in ops.learned_points(db, "VAV_201").points}
    assert bound["ZN-T"] and not bound["OCC"]
    assert ops.mechanical(db).equipment[0].points == 2


def test_the_answer_is_remembered_and_offered_never_assumed(world):
    db, cp = world["db"], world["cp"]
    first = ops.suggest_point_names(db, world["vav"], [cp["ZN-T"], cp["OCC"]])
    assert [(p.device_name, p.suggestion) for p in first.points] == [("ZN-T", None), ("OCC", None)]
    assert first.points[0].unit and first.points[0].connection
    assert ops.bind_points(
        db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True
    ).ok
    # the next controller with a ZN-T (here: the same learned name, asked again for another box)
    assert ops.unbind(db, "Zone Air Temperature Sensor", commit=True).ok
    again = ops.suggest_point_names(db, world["vav2"], [cp["ZN-T"], cp["OCC"]])
    assert again.points[0].suggestion.curie == ZAT
    assert again.points[0].suggestion.label == "Zone Air Temperature Sensor"
    assert again.points[1].suggestion is None  # nothing was ever said about OCC
    # a different answer replaces the memory
    assert ops.bind_points(
        db, world["vav2"], [{"point": cp["ZN-T"], "brick_class": MAT}], commit=True
    ).ok
    assert ops.unbind(db, "Mixed Air Temperature Sensor", commit=True).ok
    assert ops.suggest_point_names(db, world["vav"], [cp["ZN-T"]]).points[0].suggestion.curie == MAT
    # a dry run teaches nothing
    assert not ops.bind_points(
        db, world["vav"], [{"point": cp["OCC"], "brick_class": ZAT}]
    ).committed
    assert ops.suggest_point_names(db, world["vav"], [cp["OCC"]]).points[0].suggestion is None


def test_two_of_the_same_need_a_qualifier(world):
    db, cp = world["db"], world["cp"]
    both = [{"point": cp["ZN-T"], "brick_class": MAT}, {"point": cp["ZN-T-SP"], "brick_class": MAT}]
    said = _problem(ops.bind_points(db, world["vav"], both, commit=True))
    assert (
        len(said) == 1 and "ZN-T-SP: VAV-201 already has a Mixed Air Temperature Sensor" in said[0]
    )
    assert "qualifier" in said[0]
    assert ops.mechanical(db).equipment[0].points == 0  # all or nothing
    both[0]["qualifier"], both[1]["qualifier"] = "North", " South "
    r = ops.bind_points(db, world["vav"], both, commit=True)
    assert [p.name for p in r.points] == [
        "Mixed Air Temperature Sensor North",
        "Mixed Air Temperature Sensor South",
    ]
    # and against what is already there, later
    third = [{"point": cp["OCC"], "brick_class": MAT, "qualifier": "north"}]
    assert (
        "already has a Mixed Air Temperature Sensor north"
        in _problem(ops.bind_points(db, world["vav"], third, commit=True))[0]
    )
    assert ops.suggest_point_names(db, world["vav"], [cp["OCC"]]).taken == [
        "mixed air temperature sensor north",
        "mixed air temperature sensor south",
    ]
    # the same name on another equipment is no clash
    assert ops.bind_points(
        db, world["vav2"], [{"point": cp["OCC"], "brick_class": MAT}], commit=True
    ).ok


def test_what_is_refused(world):
    db, cp = world["db"], world["cp"]
    zn = cp["ZN-T"]

    def said(points, target=None):
        return _problem(ops.bind_points(db, target or world["vav"], points, commit=True))[0]

    assert "no points given" in said([])
    assert "ZN-T: say what it is" in said([{"point": zn}])
    assert "Point says nothing about what it measures" in said(
        [{"point": zn, "brick_class": "brick:Point"}]
    )
    assert "is a Equipment class, not a Point" in said(
        [{"point": zn, "brick_class": "brick:Equipment"}]
    )
    assert "unknown point class" in said([{"point": zn, "brick_class": "brick:Nope"}])
    assert "deprecated" in said([{"point": zn, "brick_class": "brick:Old_Sensor"}])
    assert "no learned point with id" in said([{"point": "nope", "brick_class": ZAT}])
    assert "no equipment or location or collection matches" in said(
        [{"point": zn, "brick_class": ZAT}], "Nowhere"
    )
    assert ops.bind_points(db, world["vav"], [{"point": zn, "brick_class": ZAT}], commit=True).ok
    assert "ZN-T is already in the model" in said(
        [{"point": zn, "brick_class": ZSP}], world["vav2"]
    )
    # every problem in a batch is named, not just the first
    many = _problem(
        ops.bind_points(
            db,
            world["vav2"],
            [{"point": zn, "brick_class": ZAT}, {"point": cp["OCC"]}, {"point": cp["MODE"]}],
            commit=True,
        )
    )
    assert len(many) == 3


def test_a_point_that_measures_the_space_goes_on_the_space(world):
    """Building pressure is the building's, not any equipment's — and a point
    is on an equipment or a space, never both."""
    db, cp = world["db"], world["cp"]
    bp = "brick:Building_Air_Static_Pressure_Sensor"
    r = ops.bind_points(
        db, world["building"], [{"point": cp["DMPR-POS"], "brick_class": bp}], commit=True
    )
    assert r.ok and r.target.name == "Building A"
    node = ops.tree(db, root=world["building"], depth=1, attributes=False, equipment=False).roots[0]
    assert ("Building Air Static Pressure Sensor", "point") in [
        (c.name, c.kind) for c in node.children
    ]
    with db.cursor() as cur:
        cur.execute(
            "select equipment_id, location_id::text from point where id = %s", (r.points[0].id,)
        )
        assert cur.fetchone() == (None, world["building"])
        # the database itself refuses both, and neither
        with pytest.raises(Exception, match="point_owner_check"):
            cur.execute(
                "update point set equipment_id = %s where id = %s", (world["vav"], r.points[0].id)
            )
    db.rollback()
    with db.cursor() as cur, pytest.raises(Exception, match="point_owner_check"):
        cur.execute("update point set location_id = null where id = %s", (r.points[0].id,))
    db.rollback()
    # a room that goes takes its points with it, and nothing is left without an owner
    r2 = ops.bind_points(
        db, world["room"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True
    )
    assert r2.ok and ops.remove(db, world["room"], commit=True).ok
    with db.cursor() as cur:
        cur.execute("select count(*) from point where id = %s", (r2.points[0].id,))
        assert cur.fetchone()[0] == 0
        cur.execute("select count(*) from entity where id = %s", (r2.points[0].id,))
        assert cur.fetchone()[0] == 0
    db.rollback()
    assert not [p for p in ops.learned_points(db, "VAV_201").points if p.name == "ZN-T"][0].bound_to


def test_a_name_brick_does_not_have(world):
    """The owner adds it under the Brick class it is a kind of; it is kept
    with Brick's, marked as theirs, and survives a Brick reload."""
    db, cp = world["db"], world["cp"]
    assert (
        "Brick already has Zone Air Temperature Sensor"
        in _problem(
            ops.add_point_class(
                db, "zone air temperature sensor", "brick:Temperature_Sensor", commit=True
            )
        )[0]
    )
    assert (
        "goes under a Point class"
        in _problem(ops.add_point_class(db, "Thing", "brick:Equipment", commit=True))[0]
    )
    assert "in words" in _problem(ops.add_point_class(db, "  ", "brick:Sensor", commit=True))[0]
    r = ops.add_point_class(
        db, "Isolation Room Pressure Sensor", "brick:Pressure_Sensor", by="sam", commit=True
    )
    assert r.ok and r.target.curie == "own:Isolation_Room_Pressure_Sensor"
    assert (
        "you already added"
        in _problem(
            ops.add_point_class(db, "Isolation Room Pressure Sensor", "brick:Sensor", commit=True)
        )[0]
    )
    found = ops.brick_classes(db, "Point", q="isolation").classes
    assert [(c.label, c.parent, c.own) for c in found] == [
        ("Isolation Room Pressure Sensor", "Pressure Sensor", True)
    ]
    # under its parent, with Brick's own; and listed alone for review
    under = ops.brick_classes(db, "Point", under="brick:Pressure_Sensor").classes
    assert {c.label for c in under} == {
        "Pressure Sensor",
        "Building Air Static Pressure Sensor",
        "Isolation Room Pressure Sensor",
    }
    assert [c.curie for c in ops.brick_classes(db, "Point", own_only=True).classes] == [
        "own:Isolation_Room_Pressure_Sensor"
    ]
    assert not any(
        c.curie == "brick:Point" for c in ops.brick_classes(db, "Point", limit=200).classes
    )
    b = ops.bind_points(
        db,
        world["room"],
        [{"point": cp["ZN-T"], "brick_class": "own:Isolation_Room_Pressure_Sensor"}],
        commit=True,
    )
    assert b.ok and b.points[0].name == "Isolation Room Pressure Sensor"
    # a Brick reload keeps it, and its place under the parent
    import pathlib

    ttl = pathlib.Path(db.info.dsn and "/tmp") / "plenum-test-brick-reload.ttl"
    ttl.write_text(BRICK_POINTS)
    ops.brick_load(db, ttl)
    assert ops.brick_classes(db, "Point", under="brick:Pressure_Sensor", q="isolation").classes
    # exported as a subclass of the Brick class: Brick's own way to extend
    from rdflib import RDFS, URIRef

    from plenum.export.brick import BRICK, export_graph

    g = export_graph(db, "urn:t:")
    own = URIRef("urn:plenum:own#Isolation_Room_Pressure_Sensor")
    assert (own, RDFS.subClassOf, BRICK.Pressure_Sensor) in g
    assert any(str(s).endswith(b.points[0].id) for s in g.subjects(None, own))


def test_over_http_and_through_the_agent(world):
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    cp = world["cp"]
    c = signed_in(build_app(TEST_URL))
    s = c.post("/api/points/suggest", json={"target": world["vav"], "points": [cp["ZN-T"]]}).json()
    assert s["points"][0]["device_name"] == "ZN-T" and s["points"][0]["suggestion"] is None
    made = c.post("/api/point-classes", json={"label": "Box Mode", "parent": "brick:Point"}).json()
    assert made["committed"] and made["target"]["curie"] == "own:Box_Mode"
    body = {
        "target": world["vav"],
        "points": [
            {"point": cp["ZN-T"], "brick_class": ZAT},
            {"point": cp["MODE"], "brick_class": "own:Box_Mode"},
        ],
    }
    r = c.post("/api/points/bind", json=body).json()
    assert r["committed"] and [p["name"] for p in r["points"]] == [
        "Zone Air Temperature Sensor",
        "Box Mode",
    ]
    assert c.get("/api/brick-classes", params={"kind": "Point", "own": True}).json()["classes"][0][
        "own"
    ]
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.post("/api/points/bind", json=body).status_code == 403
    assert (
        viewer.post("/api/point-classes", json={"label": "X", "parent": "brick:Point"}).status_code
        == 403
    )

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            tools = {t.name: t for t in (await a.list_tools()).tools}
            assert {"suggest_point_names", "bind_points", "add_point_class"} <= set(tools)
            assert tools["suggest_point_names"].annotations.read_only_hint is True
            r = await a.call_tool(
                "bind_points",
                {
                    "target": "Building A/VAV-202",
                    "points": [{"point": cp["OCC"], "brick_class": ZSP}],
                },
            )
            assert r.structured_content["committed"] is False  # a dry run unless told to commit
            r = await a.call_tool(
                "suggest_point_names", {"target": "VAV-202", "points": [cp["ZN-T-SP"]]}
            )
            assert r.structured_content["points"][0]["device_name"] == "ZN-T-SP"

    anyio.run(go)


def test_a_sensor_is_the_equipments_point_and_is_in_one_room(world):
    """A VAV feeds three rooms; its temperature sensor hangs in one. The
    point stays the VAV's, and is a point of that room too (Brick's isPointOf)."""
    db, cp = world["db"], world["cp"]
    assert ops.relate(db, world["vav"], "feeds", world["room"], commit=True).ok
    r = ops.bind_points(db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True)
    pid = r.points[0].id
    s = ops.set_point_location(db, pid, world["room"], by="sam", commit=True)
    assert s.ok and s.committed and s.after == {"located_in": "Room 210"}
    # still the VAV's; and the room shows it as here, naming whose it is
    vav = ops.tree(db, root=world["vav"], depth=1, attributes=False).roots[0]
    assert [(c.name, c.point["located_in"]) for c in vav.children] == [
        ("Zone Air Temperature Sensor", "Room 210")
    ]
    room = ops.tree(db, root=world["room"], depth=1, attributes=False, equipment=False).roots[0]
    assert [(c.name, c.point["equipment"]) for c in room.children] == [
        ("Zone Air Temperature Sensor", "VAV-201")
    ]
    assert "nothing to change" in _problem(
        ops.set_point_location(db, pid, world["room"], commit=True)
    )
    # exported Brick's way: the equipment hasPoint it, and it isPointOf the room —
    # Brick's shapes refuse hasLocation on a point
    from plenum.export.brick import BRICK, export_graph

    g = export_graph(db, "urn:t:")
    ns = "urn:t:"
    triples = {(str(s_), str(p_), str(o_)) for s_, p_, o_ in g}
    assert (ns + world["vav"], str(BRICK.hasPoint), ns + pid) in triples
    assert (ns + pid, str(BRICK.isPointOf), ns + world["room"]) in triples
    assert not any(s_ == ns + pid and p_ == str(BRICK.hasLocation) for s_, p_, _ in triples)
    # a space's own point is where the space is: nothing more to say
    own = (
        ops.bind_points(
            db, world["building"], [{"point": cp["OCC"], "brick_class": ZSP}], commit=True
        )
        .points[0]
        .id
    )
    assert (
        "is Building A's point"
        in _problem(ops.set_point_location(db, own, world["room"], commit=True))[0]
    )
    g = export_graph(db, "urn:t:")
    assert (ns + world["building"], str(BRICK.hasPoint), ns + own) in {
        (str(s_), str(p_), str(o_)) for s_, p_, o_ in g
    }
    # cleared; and a room that goes leaves the point on its equipment
    assert ops.set_point_location(db, pid, None, commit=True).after == {"located_in": None}
    assert ops.set_point_location(db, pid, world["room"], commit=True).ok
    assert ops.remove(db, world["room"], commit=True).ok
    vav = ops.tree(db, root=world["vav"], depth=1, attributes=False).roots[0]
    assert [(c.name, c.point["located_in"]) for c in vav.children] == [
        ("Zone Air Temperature Sensor", None)
    ]


def test_point_location_over_http_and_through_the_agent(world):
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, cp = world["db"], world["cp"]
    pid = (
        ops.bind_points(db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True)
        .points[0]
        .id
    )
    c = signed_in(build_app(TEST_URL))
    r = c.put(f"/api/points/{pid}/location", json={"located_in": world["room"], "commit": True})
    assert r.json()["after"] == {"located_in": "Room 210"}
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.put(f"/api/points/{pid}/location", json={}).status_code == 403

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            r = await a.call_tool("set_point_location", {"point": pid, "commit": True})
            assert r.structured_content["after"] == {"located_in": None}

    anyio.run(go)


# --- 0.8.6: a point's own details can be changed; the tree lists points -------


def test_what_a_point_is_its_qualifier_and_its_unit_can_be_changed(world):
    db, cp = world["db"], world["cp"]
    r = ops.bind_points(
        db,
        world["vav"],
        [{"point": cp["ZN-T"], "brick_class": MAT}, {"point": cp["ZN-T-SP"], "brick_class": ZSP}],
        commit=True,
    )
    pid = r.points[0].id
    # named wrong: it is renamed for what it is, and that answer is the one remembered
    s = ops.set_point(db, pid, brick_class=ZAT, by="sam", commit=True)
    assert s.ok and s.committed
    assert s.before == {"name": "Mixed Air Temperature Sensor", "class": MAT}
    assert s.after == {"name": "Zone Air Temperature Sensor", "class": ZAT}
    again = ops.suggest_point_names(db, world["vav2"], [cp["ZN-T"]])
    assert again.points[0].suggestion.curie == ZAT
    # a qualifier is added, kept through a change of class, and removed
    assert ops.set_point(db, pid, qualifier="North", commit=True).after == {
        "name": "Zone Air Temperature Sensor North"
    }
    assert ops.set_point(db, pid, brick_class=MAT, commit=True).after["name"] == (
        "Mixed Air Temperature Sensor North"
    )
    assert ops.set_point(db, pid, qualifier="", commit=True).after == {
        "name": "Mixed Air Temperature Sensor"
    }
    # refused: a name the equipment already has, a class that is not a point's, no change
    assert (
        "already has a Zone Air Temperature Setpoint"
        in (_problem(ops.set_point(db, pid, brick_class=ZSP, commit=True))[0])
    )
    assert _problem(ops.set_point(db, pid, brick_class="brick:Point", commit=True))
    assert _problem(ops.set_point(db, pid, qualifier="", commit=True)) == ["nothing to change"]
    # a dry run changes nothing
    assert not ops.set_point(db, pid, qualifier="2").committed
    vav = ops.tree(db, root=world["vav"], depth=1, attributes=False).roots[0]
    assert sorted(c.name for c in vav.children) == [
        "Mixed Air Temperature Sensor",
        "Zone Air Temperature Setpoint",
    ]


def test_a_unit_set_on_a_point_outlives_the_next_learn(world):
    """The unit is picked from the list, is then the operator's, and a learn
    leaves it alone until it is given back to the device."""
    db, cp = world["db"], world["cp"]
    pid = (
        ops.bind_points(db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True)
        .points[0]
        .id
    )

    def unit():
        p = ops.tree(db, root=pid, depth=0, attributes=False).roots[0].point
        return p["unit"], p["unit_origin"], p["source_unit"]

    device_unit = unit()[0]
    assert unit()[1] == "source"
    s = ops.set_point(db, pid, unit="kilowatt", by="sam", commit=True)  # any known spelling
    assert s.after == {"unit": "kW", "unit_from": "the operator"}
    assert unit() == ("kW", "operator", device_unit)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    assert unit() == ("kW", "operator", device_unit)
    # not in the list: refused, nothing guessed
    assert (
        "not in the units list" in _problem(ops.set_point(db, pid, unit="furlongs", commit=True))[0]
    )
    # given back: the device's unit again, and it follows the device from here
    s = ops.set_point(db, pid, unit="", commit=True)
    assert s.after == {"unit": device_unit, "unit_from": "the device"}
    assert unit() == (device_unit, "source", device_unit)
    assert _problem(ops.set_point(db, pid, unit="", commit=True)) == ["nothing to change"]


def test_the_mechanical_tree_lists_each_owners_points(world):
    db, cp = world["db"], world["cp"]
    assert ops.relate(db, world["vav"], "feeds", world["room"], commit=True).ok
    pid = (
        ops.bind_points(db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True)
        .points[0]
        .id
    )
    assert ops.set_point_location(db, pid, world["room"], commit=True).ok
    assert ops.bind_points(
        db, world["room"], [{"point": cp["OCC"], "brick_class": ZSP}], commit=True
    ).ok
    assert ops.mechanical(db).points == []  # only when asked for
    m = ops.mechanical(db, points=True)
    got = {(p.name, p.owner, p.owner_kind, p.source_name) for p in m.points}
    assert got == {
        ("Zone Air Temperature Sensor", world["vav"], "equipment", "ZN-T"),
        ("Zone Air Temperature Setpoint", world["room"], "location", "OCC"),
    }
    sensor = next(p for p in m.points if p.id == pid)
    assert sensor.label == "Zone Air Temperature Sensor" and sensor.located_in.name == "Room 210"
    # narrowed to a building: its equipment's points, and the points of its spaces
    assert len(ops.mechanical(db, under=world["building"], points=True).points) == 2
    other = ops.create(db, "Building B", "rec:Building", "Campus", commit=True).target.id
    assert ops.mechanical(db, under=other, points=True).points == []


def test_set_point_over_http_and_through_the_agent(world):
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, cp = world["db"], world["cp"]
    pid = (
        ops.bind_points(db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True)
        .points[0]
        .id
    )
    c = signed_in(build_app(TEST_URL))
    r = c.put(f"/api/points/{pid}", json={"qualifier": "North", "commit": True})
    assert r.json()["after"] == {"name": "Zone Air Temperature Sensor North"}
    listed = c.get("/api/mechanical?points=true").json()["points"]
    assert [p["name"] for p in listed] == ["Zone Air Temperature Sensor North"]
    assert c.get("/api/mechanical").json()["points"] == []
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.put(f"/api/points/{pid}", json={"qualifier": "2"}).status_code == 403

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            r = await a.call_tool("set_point", {"point": pid, "unit": "kW", "commit": True})
            assert r.structured_content["after"] == {"unit": "kW", "unit_from": "the operator"}

    anyio.run(go)
