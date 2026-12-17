"""Which sensor a setpoint is for (0.44.0).

A loop's two remote differential pressure sensors and their two setpoints
are all points of one owner, and nothing in Brick says which setpoint is
for which sensor. `setpoints_to_link` finds them, the names pair them,
`link_setpoints` records it, and the publish carries it on the setpoint's
row."""

from plenum import ops
from tests.test_acquisition import DiscoveredPoint, _imported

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
brick:Pump a owl:Class ; rdfs:label "Pump" ; rdfs:subClassOf brick:HVAC_Equipment .
brick:Sensor a owl:Class ; rdfs:label "Sensor" ; rdfs:subClassOf brick:Point .
brick:Setpoint a owl:Class ; rdfs:label "Setpoint" ; rdfs:subClassOf brick:Point .
brick:Differential_Pressure_Sensor a owl:Class ; rdfs:label "Differential Pressure Sensor" ;
    rdfs:subClassOf brick:Sensor .
brick:Differential_Pressure_Setpoint a owl:Class ;
    rdfs:label "Differential Pressure Setpoint" ; rdfs:subClassOf brick:Setpoint .
brick:Temperature_Sensor a owl:Class ; rdfs:label "Temperature Sensor" ;
    rdfs:subClassOf brick:Sensor .
brick:Zone_Air_Temperature_Sensor a owl:Class ; rdfs:label "Zone Air Temperature Sensor" ;
    rdfs:subClassOf brick:Temperature_Sensor .
brick:Discharge_Air_Temperature_Sensor a owl:Class ;
    rdfs:label "Discharge Air Temperature Sensor" ; rdfs:subClassOf brick:Temperature_Sensor .
brick:Effective_Cooling_Zone_Air_Temperature_Setpoint a owl:Class ;
    rdfs:label "Effective Cooling Zone Air Temperature Setpoint" ;
    rdfs:subClassOf brick:Setpoint .
"""

POINTS = [
    DiscoveredPoint("analogInput,1", "300", "DiffPress1A", "number", "poundsForcePerSquareInch"),
    DiscoveredPoint("analogInput,2", "300", "DiffPress1B", "number", "poundsForcePerSquareInch"),
    DiscoveredPoint("analogValue,1", "300", "DiffPress1ASP", "number", "poundsForcePerSquareInch"),
    DiscoveredPoint("analogValue,2", "300", "DiffPress1BSP", "number", "poundsForcePerSquareInch"),
    DiscoveredPoint("analogInput,3", "300", "WtrTemp", "number", "degreesFahrenheit"),
]


def _world(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK)
    ops.brick_load(db, ttl)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    building = ops.create(db, "Building A", "rec:Building", site, commit=True).target.id
    pump = ops.add_equipment(db, "Pump-1", "brick:Pump", located_in=building, commit=True).target.id
    _imported(db)
    ops.learn(db, "VAV_201", POINTS, commit=True)
    cp = {p.name: p.id for p in ops.learned_points(db, "VAV_201").points}
    sensor, setpoint = "brick:Differential_Pressure_Sensor", "brick:Differential_Pressure_Setpoint"
    r = ops.bind_points(
        db,
        pump,
        [
            {"point": cp["DiffPress1A"], "brick_class": sensor, "qualifier": "1A"},
            {"point": cp["DiffPress1B"], "brick_class": sensor, "qualifier": "1B"},
            {"point": cp["DiffPress1ASP"], "brick_class": setpoint, "qualifier": "1A"},
            {"point": cp["DiffPress1BSP"], "brick_class": setpoint, "qualifier": "1B"},
            {"point": cp["WtrTemp"], "brick_class": "brick:Temperature_Sensor"},
        ],
        commit=True,
    )
    assert r.ok, r.problems
    return building, {p.name: p.id for p in r.points}


def test_the_check_finds_the_pairs_the_names_make_and_the_link_records_them(db, tmp_path):
    building, pts = _world(db, tmp_path)
    r = ops.setpoints_to_link(db, building)
    assert r.ok, r.problems
    assert r.checked == 2 and r.linked == 0
    found = {f.point: f for f in r.findings}
    assert set(found) == {
        "Differential Pressure Setpoint 1A",
        "Differential Pressure Setpoint 1B",
    }
    a = found["Differential Pressure Setpoint 1A"]
    # the temperature sensor is not a candidate: it measures something else
    assert {c["name"] for c in a.candidates} == {
        "Differential Pressure Sensor 1A",
        "Differential Pressure Sensor 1B",
    }
    assert a.suggest["name"] == "Differential Pressure Sensor 1A"

    pairs = [{"setpoint": f.point_id, "sensor": f.suggest["id"]} for f in r.findings]
    dry = ops.link_setpoints(db, pairs)
    assert dry.ok and not dry.committed and len(dry.linked) == 2
    assert ops.setpoints_to_link(db, building).linked == 0  # a dry run changes nothing
    done = ops.link_setpoints(db, pairs, by="sam", commit=True)
    assert done.ok and done.committed
    after = ops.setpoints_to_link(db, building)
    assert after.findings == [] and after.linked == 2

    # the publish carries it on the setpoint's row, and only there
    from plenum.ops import publish_points

    with db.cursor() as cur:
        model = publish_points.load(cur, [building])
    db.rollback()
    rows = {row["point_name"]: row for row in model.scopes[building].rows["point"]}
    sp = rows["Differential Pressure Setpoint 1B"]
    assert sp["setpoint_for_id"] == pts["Differential Pressure Sensor 1B"]
    assert sp["setpoint_for_name"] == "Differential Pressure Sensor 1B"
    assert "setpoint_for_id" not in rows["Differential Pressure Sensor 1B"]


def test_a_link_is_refused_when_it_cannot_be_right(db, tmp_path):
    _, pts = _world(db, tmp_path)
    sp_a, sp_b = pts["Differential Pressure Setpoint 1A"], pts["Differential Pressure Setpoint 1B"]
    sn_a, sn_b = pts["Differential Pressure Sensor 1A"], pts["Differential Pressure Sensor 1B"]
    # a setpoint and a sensor of different quantities
    r = ops.link_setpoint(db, sp_a, pts["Temperature Sensor"])
    assert not r.ok and "pressure" in r.problems[0]
    # the wrong way round
    r = ops.link_setpoint(db, sn_a, sp_a)
    assert not r.ok and "not a setpoint" in r.problems[0]
    # one setpoint given twice in one go
    r = ops.link_setpoints(
        db, [{"setpoint": sp_a, "sensor": sn_a}, {"setpoint": sp_a, "sensor": sn_b}]
    )
    assert not r.ok and "twice" in r.problems[0]
    # a setpoint is for one sensor
    assert ops.link_setpoint(db, sp_a, sn_a, commit=True).committed
    r = ops.link_setpoint(db, sp_a, sn_b)
    assert not r.ok and "unlink it first" in r.problems[0]
    # a sensor may have several setpoints
    assert ops.link_setpoint(db, sp_b, sn_a).ok
    # unlink takes it away; a second unlink has nothing to take
    u = ops.unlink_setpoint(db, sp_a, commit=True)
    assert u.committed and u.before["setpoint_for"]["id"] == sn_a
    assert not ops.unlink_setpoint(db, sp_a).ok


def test_a_setpoint_with_one_closest_sensor_is_not_asked_about(db, tmp_path):
    """0.44.1: a box's zone temperature setpoint is for its zone temperature
    sensor, not its discharge air one, though both measure temperature."""
    building, _ = _world(db, tmp_path)
    box = ops.add_equipment(db, "VAV-2", "brick:HVAC_Equipment", located_in=building, commit=True)
    ops.learn(
        db,
        "VAV_202",
        [
            DiscoveredPoint("analogInput,1", "301", "ZnT", "number", "degreesFahrenheit"),
            DiscoveredPoint("analogInput,2", "301", "DaT", "number", "degreesFahrenheit"),
            DiscoveredPoint("analogValue,1", "301", "EffClgSP", "number", "degreesFahrenheit"),
        ],
        commit=True,
    )
    cp = {p.name: p.id for p in ops.learned_points(db, "VAV_202").points}
    r = ops.bind_points(
        db,
        box.target.id,
        [
            {"point": cp["ZnT"], "brick_class": "brick:Zone_Air_Temperature_Sensor"},
            {"point": cp["DaT"], "brick_class": "brick:Discharge_Air_Temperature_Sensor"},
            {
                "point": cp["EffClgSP"],
                "brick_class": "brick:Effective_Cooling_Zone_Air_Temperature_Setpoint",
            },
        ],
        commit=True,
    )
    assert r.ok, r.problems
    found = {f.point for f in ops.setpoints_to_link(db, building).findings}
    # the loop's two pressure setpoints still tie; the box's setpoint does not
    assert found == {"Differential Pressure Setpoint 1A", "Differential Pressure Setpoint 1B"}
