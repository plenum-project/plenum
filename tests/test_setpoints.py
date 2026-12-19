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


# --- 0.45.3: a zone's temperature setpoints, by Brick class -------------------

ZONE_BRICK = """
brick:Temperature_Setpoint a owl:Class ; rdfs:label "Temperature Setpoint" ;
    rdfs:subClassOf brick:Setpoint .
brick:Heating_Temperature_Setpoint a owl:Class ; rdfs:label "Heating Temperature Setpoint" ;
    rdfs:subClassOf brick:Temperature_Setpoint .
brick:Cooling_Temperature_Setpoint a owl:Class ; rdfs:label "Cooling Temperature Setpoint" ;
    rdfs:subClassOf brick:Temperature_Setpoint .
brick:Occupied_Heating_Temperature_Setpoint a owl:Class ;
    rdfs:label "Occupied Heating Temperature Setpoint" ;
    rdfs:subClassOf brick:Heating_Temperature_Setpoint .
brick:Unoccupied_Cooling_Temperature_Setpoint a owl:Class ;
    rdfs:label "Unoccupied Cooling Temperature Setpoint" ;
    rdfs:subClassOf brick:Cooling_Temperature_Setpoint .
brick:Discharge_Air_Temperature_Setpoint a owl:Class ;
    rdfs:label "Discharge Air Temperature Setpoint" ;
    rdfs:subClassOf brick:Temperature_Setpoint .
brick:Discharge_Air_Temperature_Heating_Setpoint a owl:Class ;
    rdfs:label "Discharge Air Temperature Heating Setpoint" ;
    rdfs:subClassOf brick:Discharge_Air_Temperature_Setpoint, brick:Heating_Temperature_Setpoint .
brick:Supply_Air_Temperature_Sensor a owl:Class ; rdfs:label "Supply Air Temperature Sensor" ;
    rdfs:subClassOf brick:Temperature_Sensor .
brick:Return_Air_Temperature_Sensor a owl:Class ; rdfs:label "Return Air Temperature Sensor" ;
    rdfs:subClassOf brick:Temperature_Sensor .
"""


def _zone_world(db, tmp_path):
    """Sample Hall: VAV-1 with its own zone temperature, a discharge and a
    supply air sensor; VAV-2 with only a discharge air sensor, feeding a room
    whose own sensor is the zone temperature; AHU-1 with a return and a zone
    temperature."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK + ZONE_BRICK)
    ops.brick_load(db, ttl)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    hall = ops.create(db, "Sample Hall", "rec:Building", site, commit=True).target.id
    room = ops.create(db, "Room 101", "rec:Room", hall, commit=True).target.id
    eq = {
        n: ops.add_equipment(db, n, "brick:HVAC_Equipment", located_in=hall, commit=True).target.id
        for n in ("VAV-1", "VAV-2", "AHU-1")
    }
    assert ops.relate(db, eq["VAV-2"], "feeds", room, commit=True).ok
    _imported(db)
    learned = [
        ("VAV-1", "ZnT", "brick:Zone_Air_Temperature_Sensor"),
        ("VAV-1", "DaT", "brick:Discharge_Air_Temperature_Sensor"),
        ("VAV-1", "SaT", "brick:Supply_Air_Temperature_Sensor"),
        ("VAV-1", "OccHtgSP", "brick:Occupied_Heating_Temperature_Setpoint"),
        ("VAV-1", "DaHtgSP", "brick:Discharge_Air_Temperature_Heating_Setpoint"),
        ("VAV-2", "DaT2", "brick:Discharge_Air_Temperature_Sensor"),
        ("VAV-2", "UnoccClgSP", "brick:Unoccupied_Cooling_Temperature_Setpoint"),
        ("Room 101", "RmT", "brick:Zone_Air_Temperature_Sensor"),
        ("AHU-1", "RaT", "brick:Return_Air_Temperature_Sensor"),
        ("AHU-1", "ZnT3", "brick:Zone_Air_Temperature_Sensor"),
        ("AHU-1", "OccHtgSP3", "brick:Occupied_Heating_Temperature_Setpoint"),
    ]
    ops.learn(
        db,
        "VAV_202",
        [
            DiscoveredPoint(f"analogValue,{i}", "301", name, "number", "degreesFahrenheit")
            for i, (_, name, _) in enumerate(learned, 1)
        ],
        commit=True,
    )
    cp = {p.name: p.id for p in ops.learned_points(db, "VAV_202").points}
    owners = {**eq, "Room 101": room}
    ids = {}
    for owner in owners:
        r = ops.bind_points(
            db,
            owners[owner],
            [{"point": cp[n], "brick_class": c} for o, n, c in learned if o == owner],
            commit=True,
        )
        assert r.ok, r.problems
        ids.update({(owner, p.name): p.id for p in r.points})
    return hall, ids


def test_a_zone_setpoint_is_never_offered_a_supply_air_sensor(db, tmp_path):
    hall, ids = _zone_world(db, tmp_path)
    found = {(f.owner, f.point): f for f in ops.setpoints_to_link(db, hall).findings}
    # VAV-1: with the discharge and supply air sensors out, its one zone sensor
    # is the only fit: clear, not asked (0.44.0 asked: all three tied)
    assert ("VAV-1", "Occupied Heating Temperature Setpoint") not in found
    # a discharge air setpoint is not a zone's: judged by its words as before,
    # its discharge air sensor fits best
    assert ("VAV-1", "Discharge Air Temperature Heating Setpoint") not in found
    # AHU-1: a return air sensor ties with the zone sensor; the one zone
    # sensor is the suggestion
    ahu = found[("AHU-1", "Occupied Heating Temperature Setpoint")]
    assert {c["name"] for c in ahu.candidates} == {
        "Return Air Temperature Sensor",
        "Zone Air Temperature Sensor",
    }
    assert ahu.suggest == {
        "id": ids[("AHU-1", "Zone Air Temperature Sensor")],
        "name": "Zone Air Temperature Sensor",
    }
    for f in found.values():
        assert not any("Discharge" in c["name"] for c in f.candidates if "Discharge" not in f.point)


def test_a_zone_setpoint_is_paired_with_the_sensor_of_the_space_its_owner_feeds(db, tmp_path):
    hall, ids = _zone_world(db, tmp_path)
    found = {(f.owner, f.point): f for f in ops.setpoints_to_link(db, hall).findings}
    # VAV-2 has only a discharge air sensor; the room it feeds has the zone's
    f = found[("VAV-2", "Unoccupied Cooling Temperature Setpoint")]
    room_sensor = ids[("Room 101", "Zone Air Temperature Sensor")]
    assert f.candidates == [{"id": room_sensor, "name": "Room 101: Zone Air Temperature Sensor"}]
    assert f.suggest["id"] == room_sensor

    # the suggested pairs link in one go, and are listed as links
    pairs = [
        {"setpoint": x.point_id, "sensor": x.suggest["id"]} for x in found.values() if x.suggest
    ]
    done = ops.link_setpoints(db, pairs, by="sam", commit=True)
    assert done.ok and done.committed, done.problems
    made = {(x["owner"], x["setpoint"]): x for x in ops.setpoint_links(db, hall).links}
    vav2 = made[("VAV-2", "Unoccupied Cooling Temperature Setpoint")]
    assert vav2["sensor_id"] == room_sensor and vav2["sensor_owner"] == "Room 101"
    assert ("VAV-2", "Unoccupied Cooling Temperature Setpoint") not in {
        (x.owner, x.point) for x in ops.setpoints_to_link(db, hall).findings
    }
    # unlinking takes it off the list of links and puts it back to link
    assert ops.unlink_setpoint(db, vav2["setpoint_id"], commit=True).committed
    assert ("VAV-2", "Unoccupied Cooling Temperature Setpoint") not in {
        (x["owner"], x["setpoint"]) for x in ops.setpoint_links(db, hall).links
    }


def test_the_short_answers_carry_what_it_takes_to_act(db, tmp_path):
    """0.45.3: an assistant reads counts and ids by default, rows on request."""
    import json

    hall, _ = _zone_world(db, tmp_path)
    r = ops.setpoints_to_link(db, hall)
    short = r.compact()
    assert short["to_link"] == len(r.findings) and short["suggested"] == 2
    assert short["checked"] == r.checked and short["linked"] == r.linked
    row = short["findings"][0]
    assert set(row) == {"setpoint_id", "setpoint", "owner", "suggest", "candidates"}
    assert len(json.dumps(short)) < len(json.dumps(r.to_dict()))
    pairs = [{"setpoint": x["setpoint_id"], "sensor": x["suggest"]} for x in short["findings"]]
    m = ops.link_setpoints(db, [p for p in pairs if p["sensor"]]).compact(shown=1)
    assert m["ok"] and m["linked"] == 2 and len(m["pairs"]) == 1 and m["more"] == 1
    assert " -> " in m["pairs"][0]


def test_the_links_are_listed_over_mcp_and_the_command_line(db, tmp_path):
    import contextlib
    import io
    import json
    from types import SimpleNamespace

    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from tests.conftest import TEST_URL

    hall, _ = _zone_world(db, tmp_path)
    r = ops.setpoints_to_link(db, hall)
    pairs = [
        {"setpoint": f.point_id, "sensor": f.suggest["id"]}
        for f in r.findings
        if f.owner == "VAV-2"
    ]
    assert ops.link_setpoints(db, pairs, commit=True).committed  # AHU-1's is left to link

    async def go():
        async with Client(build_server(TEST_URL)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert tools["setpoint_links"].annotations.read_only_hint is True
            links = (await c.call_tool("setpoint_links", {"building": hall})).structured_content
            short = (await c.call_tool("setpoints_to_link", {"building": hall})).structured_content
            full = await c.call_tool("setpoints_to_link", {"building": hall, "detail": True})
            return links, short, full.structured_content

    links, short, full = anyio.run(go)
    assert len(links["links"]) == 1
    assert short["to_link"] == 1 and "candidates" in full["findings"][0]
    assert isinstance(full["findings"][0]["candidates"], list)

    out = io.StringIO()
    args = SimpleNamespace(
        database_url=TEST_URL, action="links", building=hall, json=False, by=None, commit=False
    )
    with contextlib.redirect_stdout(out):
        assert cli.cmd_setpoints(args) == 0
    text = out.getvalue()
    assert text.startswith("1 setpoint(s) linked")
    assert "VAV-2: Unoccupied Cooling Temperature Setpoint -> Room 101: " in text
    args.json = True
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.cmd_setpoints(args) == 0
    assert len(json.loads(out.getvalue())["links"]) == 1
