"""Valve points onto their valve, and the check that finds them (0.42.0).

A reheat box's hot water valve command, bound to the box as a plain Valve
Position Command, is valid Brick and says nothing about which valve it
opens. `too_general` finds it from the names; `move_points` gives it a
Reheat Valve part of the box and moves it on, keeping its id."""

from plenum import ops
from plenum.ops.too_general import valve_class, words
from tests.test_acquisition import LEARNED, DiscoveredPoint, _imported

BRICK = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.0" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:HVAC_Equipment a owl:Class ; rdfs:label "HVAC Equipment" ;
    rdfs:subClassOf brick:Equipment .
brick:Terminal_Unit a owl:Class ; rdfs:label "Terminal Unit" ;
    rdfs:subClassOf brick:HVAC_Equipment .
brick:Variable_Air_Volume_Box_With_Reheat a owl:Class ;
    rdfs:label "Variable Air Volume Box With Reheat" ; rdfs:subClassOf brick:Terminal_Unit .
brick:Valve a owl:Class ; rdfs:label "Valve" ; rdfs:subClassOf brick:Equipment .
brick:Water_Valve a owl:Class ; rdfs:label "Water Valve" ; rdfs:subClassOf brick:Valve .
brick:Hot_Water_Valve a owl:Class ; rdfs:label "Hot Water Valve" ;
    rdfs:subClassOf brick:Water_Valve .
brick:Reheat_Valve a owl:Class ; rdfs:label "Reheat Valve" ; rdfs:subClassOf brick:Hot_Water_Valve .
brick:Command a owl:Class ; rdfs:label "Command" ; rdfs:subClassOf brick:Point .
brick:Position_Command a owl:Class ; rdfs:label "Position Command" ; rdfs:subClassOf brick:Command .
brick:Valve_Position_Command a owl:Class ; rdfs:label "Valve Position Command" ;
    rdfs:subClassOf brick:Position_Command .
brick:Damper_Position_Command a owl:Class ; rdfs:label "Damper Position Command" ;
    rdfs:subClassOf brick:Position_Command .
brick:Sensor a owl:Class ; rdfs:label "Sensor" ; rdfs:subClassOf brick:Point .
brick:Zone_Air_Temperature_Sensor a owl:Class ; rdfs:label "Zone Air Temperature Sensor" ;
    rdfs:subClassOf brick:Sensor .
"""

VPC = "brick:Valve_Position_Command"
MORE = [
    DiscoveredPoint("analogOutput,7", "202201", "HotWtrVlvCmd", "number", "percent", True),
    DiscoveredPoint("analogOutput,8", "202201", "SupAirFlowCmd", "number", "percent", True),
]


def _world(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK)
    ops.brick_load(db, ttl)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    building = ops.create(db, "Building A", "rec:Building", site, commit=True).target.id
    vav = ops.add_equipment(
        db,
        "VAV-201",
        "brick:Variable_Air_Volume_Box_With_Reheat",
        located_in=building,
        commit=True,
    ).target.id
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED + MORE, commit=True)
    cp = {p.name: p.id for p in ops.learned_points(db, "VAV_201").points}
    r = ops.bind_points(
        db,
        vav,
        [
            {"point": cp["HotWtrVlvCmd"], "brick_class": VPC},
            {"point": cp["SupAirFlowCmd"], "brick_class": VPC, "qualifier": "2"},
            {"point": cp["ZN-T"], "brick_class": "brick:Zone_Air_Temperature_Sensor"},
        ],
        commit=True,
    )
    assert r.ok, r.problems
    pts = {p.name: p.id for p in r.points}
    return building, vav, pts


def test_words_name_the_valve():
    assert words("HotWtrVlvCmd") == ["hot", "wtr", "vlv", "cmd"]
    assert valve_class(words("HotWtrVlvCmd"), terminal=True) == "brick:Reheat_Valve"
    assert valve_class(words("HotWtrVlvCmd"), terminal=False) == "brick:Hot_Water_Valve"
    assert valve_class(words("ChWtrVlvCmd"), terminal=False) == "brick:Chilled_Water_Valve"
    assert valve_class(words("Vlv1Cmd"), terminal=False) is None


def test_heat_flow_is_power_not_flow():
    from plenum.ops.too_general import families, words

    assert families(words("chA heat flow")) == {"power"}
    assert families(words("SupAirFlowCmd")) == {"flow"}


def test_the_check_finds_what_the_brick_check_passes_and_the_move_fixes_it(db, tmp_path):
    building, vav, pts = _world(db, tmp_path)
    r = ops.too_general(db, building)
    assert r.ok, r.problems
    found = {f.device_name: f for f in r.findings}
    assert found["HotWtrVlvCmd"].kind == "valve on its equipment"
    assert found["HotWtrVlvCmd"].suggest == "brick:Reheat_Valve"
    # a valve point too, but no word names the valve: a person decides
    assert found["SupAirFlowCmd"].suggest is None
    assert "ZN-T" not in found  # a zone sensor on its box is right
    hw = found["HotWtrVlvCmd"].point_id

    part = {"name": "VAV-201 Reheat Valve", "brick_class": "brick:Reheat_Valve"}
    move = {"point": hw, "new_part": part}
    dry = ops.move_points(db, [move])
    assert dry.ok and not dry.committed and len(dry.parts_made) == 1
    m = ops.move_points(db, [move], by="sam", commit=True)
    assert m.ok and m.committed
    assert m.moved == [
        {
            "id": hw,
            "point": "Valve Position Command",
            "from": "VAV-201",
            "to": "VAV-201 Reheat Valve",
        }
    ]
    vid = m.parts_made[0]["id"]
    after = ops.too_general(db, building)
    assert "HotWtrVlvCmd" not in {f.device_name for f in after.findings}
    # exported Brick's way: the valve hasPoint it, the box hasPart the valve, not the point
    from plenum.export.brick import BRICK as B
    from plenum.export.brick import export_graph

    g = {(str(s_), str(p_), str(o_)) for s_, p_, o_ in export_graph(db, "urn:t:")}
    assert ("urn:t:" + vid, str(B.hasPoint), "urn:t:" + hw) in g
    assert ("urn:t:" + vav, str(B.hasPart), "urn:t:" + vid) in g
    assert ("urn:t:" + vav, str(B.hasPoint), "urn:t:" + hw) not in g
    # the same part name again finds the part made, it does not make a second
    other = pts["Valve Position Command 2"]
    two = ops.move_points(db, [{"point": other, "new_part": part}])
    assert two.ok and two.parts_made == [] and two.moved[0]["to"] == "VAV-201 Reheat Valve"
    # moving it again onto the same owner is refused; nothing changes
    again = ops.move_points(db, [{"point": hw, "to": vid}], commit=True)
    assert not again.ok and "already" in again.problems[0]


def test_all_or_nothing(db, tmp_path):
    _, vav, pts = _world(db, tmp_path)
    hw = next(p for n, p in pts.items() if n == "Valve Position Command")
    r = ops.move_points(
        db,
        [
            {"point": hw, "new_part": {"name": "RV", "brick_class": "brick:Reheat_Valve"}},
            {"point": hw, "to": "No Such Thing"},
        ],
        commit=True,
    )
    assert not r.ok and not r.committed
    assert "RV" not in str(ops.mechanical(db).to_dict())
