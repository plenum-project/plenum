"""Needs attention as one list of sentences, and points that rightly have no
unit (0.45.4).

Five invented boxes on one device: three whose airflow came with no unit and
two whose airflow is in cfm, a request count, an occupancy count, a valve
command left on a box, and two setpoints a reader cannot pair. The list
says each in a sentence, suggests a unit only from what the model already
carries, puts alike lines together, and leaves out what has no unit by
nature or was said to have none."""

from plenum import ops
from plenum.connectors.base import DiscoveredPoint
from tests.test_acquisition import _imported

BRICK = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix tag: <https://brickschema.org/schema/BrickTag#> .
@prefix qudtqk: <http://qudt.org/vocab/quantitykind/> .
@prefix qudt: <http://qudt.org/schema/qudt/> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.0" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:HVAC_Equipment a owl:Class ; rdfs:label "HVAC Equipment" ; rdfs:subClassOf brick:Equipment .
brick:Terminal_Unit a owl:Class ; rdfs:label "Terminal Unit" ;
    rdfs:subClassOf brick:HVAC_Equipment .
brick:VAV a owl:Class ; rdfs:label "VAV" ; rdfs:subClassOf brick:Terminal_Unit .
brick:Valve a owl:Class ; rdfs:label "Valve" ; rdfs:subClassOf brick:HVAC_Equipment .
brick:Reheat_Valve a owl:Class ; rdfs:label "Reheat Valve" ; rdfs:subClassOf brick:Valve .
brick:Sensor a owl:Class ; rdfs:label "Sensor" ; rdfs:subClassOf brick:Point .
brick:Setpoint a owl:Class ; rdfs:label "Setpoint" ; rdfs:subClassOf brick:Point .
brick:Command a owl:Class ; rdfs:label "Command" ; rdfs:subClassOf brick:Point .
brick:Air_Flow_Sensor a owl:Class ; rdfs:label "Air Flow Sensor" ;
    rdfs:subClassOf brick:Sensor ; brick:hasQuantity qudtqk:VolumeFlowRate .
brick:Supply_Air_Flow_Sensor a owl:Class ; rdfs:label "Supply Air Flow Sensor" ;
    rdfs:subClassOf brick:Air_Flow_Sensor ; brick:hasQuantity qudtqk:VolumeFlowRate .
brick:Differential_Pressure_Sensor a owl:Class ; rdfs:label "Differential Pressure Sensor" ;
    rdfs:subClassOf brick:Sensor .
brick:Differential_Pressure_Setpoint a owl:Class ;
    rdfs:label "Differential Pressure Setpoint" ; rdfs:subClassOf brick:Setpoint .
brick:Valve_Position_Command a owl:Class ; rdfs:label "Valve Position Command" ;
    rdfs:subClassOf brick:Command .
brick:Occupancy_Count a skos:Concept ; skos:broader qudtqk:Dimensionless .
brick:Occupancy_Count_Sensor a owl:Class ; rdfs:label "Occupancy Count Sensor" ;
    rdfs:subClassOf brick:Sensor ; brick:hasQuantity brick:Occupancy_Count .
brick:On_Off_Cycle_Count_Sensor a owl:Class ; rdfs:label "On Off Cycle Count Sensor" ;
    rdfs:subClassOf brick:Sensor ; brick:hasAssociatedTag tag:Count .
brick:Energy_Usage_Sensor a owl:Class ; rdfs:label "Energy Usage Sensor" ;
    rdfs:subClassOf brick:Sensor ; brick:hasQuantity qudtqk:Dimensionless .
brick:Position a skos:Concept ; skos:broader qudtqk:Dimensionless ;
    qudt:applicableUnit <http://qudt.org/vocab/unit/PERCENT> .
brick:Damper_Position_Sensor a owl:Class ; rdfs:label "Damper Position Sensor" ;
    rdfs:subClassOf brick:Sensor ; brick:hasQuantity brick:Position .
"""

CFM = "cubicFeetPerMinute"
POINTS = [
    # boxes 1-3: airflow with no unit; 4-5: in cfm
    *(DiscoveredPoint(f"analogInput,{i}", "300", f"V{i}Flow", "number", None) for i in (1, 2, 3)),
    *(DiscoveredPoint(f"analogInput,{i}", "300", f"V{i}Flow", "number", CFM) for i in (4, 5)),
    DiscoveredPoint("analogValue,10", "300", "V1HtgReq", "number", None),
    DiscoveredPoint("analogValue,11", "300", "V1OccCount", "number", None),
    DiscoveredPoint("analogValue,12", "300", "V1Cycles", "number", None),
    DiscoveredPoint("analogOutput,13", "300", "V1HwVlv", "number", "percent"),
    DiscoveredPoint("analogInput,14", "300", "V1DP1A", "number", "inchesOfWater"),
    DiscoveredPoint("analogInput,15", "300", "V1DP1B", "number", "inchesOfWater"),
    DiscoveredPoint("analogValue,16", "300", "V1DP1ASP", "number", "inchesOfWater"),
    DiscoveredPoint("analogValue,17", "300", "V1DP1BSP", "number", "inchesOfWater"),
]


def _world(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK)
    ops.brick_load(db, ttl)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    building = ops.create(db, "Building A", "rec:Building", site, commit=True).target.id
    boxes = {
        i: ops.add_equipment(
            db, f"VAV-{i}", "brick:VAV", located_in=building, commit=True
        ).target.id
        for i in range(1, 6)
    }
    _imported(db)
    ops.learn(db, "VAV_201", POINTS, commit=True)
    cp = {p.name: p.id for p in ops.learned_points(db, "VAV_201").points}
    request = ops.add_point_class(db, "Heating Request", "brick:Point", commit=True)
    assert request.ok, request.problems
    flow = "brick:Supply_Air_Flow_Sensor"
    for i in range(1, 6):
        r = ops.bind_points(
            db, boxes[i], [{"point": cp[f"V{i}Flow"], "brick_class": flow}], commit=True
        )
        assert r.ok, r.problems
    dp, dsp = "brick:Differential_Pressure_Sensor", "brick:Differential_Pressure_Setpoint"
    r = ops.bind_points(
        db,
        boxes[1],
        [
            {"point": cp["V1HtgReq"], "brick_class": request.target.curie},
            {"point": cp["V1OccCount"], "brick_class": "brick:Occupancy_Count_Sensor"},
            {"point": cp["V1Cycles"], "brick_class": "brick:On_Off_Cycle_Count_Sensor"},
            {"point": cp["V1HwVlv"], "brick_class": "brick:Valve_Position_Command"},
            {"point": cp["V1DP1A"], "brick_class": dp, "qualifier": "1A"},
            {"point": cp["V1DP1B"], "brick_class": dp, "qualifier": "1B"},
            {"point": cp["V1DP1ASP"], "brick_class": dsp, "qualifier": "1A"},
            {"point": cp["V1DP1BSP"], "brick_class": dsp, "qualifier": "1B"},
        ],
        commit=True,
    )
    assert r.ok, r.problems
    return building, {(p.name): p.id for p in r.points}


def test_brick_load_reads_which_classes_are_counts_from_the_ontology(db, tmp_path):
    _world(db, tmp_path)
    with db.cursor() as cur:
        cur.execute("select curie, no_unit, quantity from brick_class where kind = 'Point'")
        got = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    db.rollback()
    # the Count tag, and a Brick quantity under Dimensionless with no unit to give it
    assert got["brick:On_Off_Cycle_Count_Sensor"][0] is True
    assert got["brick:Occupancy_Count_Sensor"] == (True, "Occupancy_Count")
    # Brick's plain Dimensionless and a quantity with a unit (Position, %) say nothing
    assert got["brick:Energy_Usage_Sensor"][0] is None
    assert got["brick:Damper_Position_Sensor"] == (None, "Position")
    assert got["brick:Supply_Air_Flow_Sensor"] == (None, "VolumeFlowRate")
    # an owner's class is silent unless it says so
    assert got["own:Heating_Request"][0] is None


def test_the_list_says_each_case_in_a_sentence_and_puts_alike_lines_together(db, tmp_path):
    building, pts = _world(db, tmp_path)
    a = ops.needs_attention(db, building)
    assert a.ok, a.problems
    by_kind = {k: [g for g in a.groups if g.kind == k] for k in ("type", "setpoint", "unit")}
    # three boxes' airflow with no unit is one line, with cfm from the other two boxes
    (flow,) = [g for g in by_kind["unit"] if g.lines[0].point == "Supply Air Flow Sensor"]
    assert len(flow.lines) == 3
    first = flow.lines[0]
    assert first.text == "Supply Air Flow Sensor on VAV-1 has no unit."
    assert first.ask == "Set it to cfm?"
    assert first.suggest == {
        "unit": "cfm",
        "why": "the other Supply Air Flow Sensor points on a VAV are in cfm",
    }
    # the request count is asked, with no suggestion; the two counts are not asked
    units = {g.lines[0].point: g for g in by_kind["unit"]}
    assert units["Heating Request"].lines[0].suggest is None
    assert units["Heating Request"].lines[0].ask == "Set its unit, or say it has none."
    assert "Occupancy Count Sensor" not in units and "On Off Cycle Count Sensor" not in units
    assert a.not_asked == 2
    assert a.counts == {"type": 1, "setpoint": 2, "unit": 4}
    # the valve's command on its box
    (valve,) = by_kind["type"]
    line = valve.lines[0]
    assert (
        line.text == "Valve Position Command on VAV-1 is a valve's point, but VAV-1 is not a valve."
    )
    assert line.ask == "Put it on a Reheat Valve that is part of VAV-1?"
    assert line.suggest["how"] == "part" and line.suggest["part_name"] == "VAV-1 Reheat Valve"
    # the setpoints, matched by their names' qualifier
    sp = {g.lines[0].point: g.lines[0] for g in by_kind["setpoint"]}
    one = sp["Differential Pressure Setpoint 1A"]
    assert one.text == "Differential Pressure Setpoint 1A on VAV-1 is not matched to a sensor."
    assert one.ask == "Match it to Differential Pressure Sensor 1A?"

    # the model_points count and missing='unit' follow the same rule
    listed = ops.model_points(db, building, missing="unit")
    assert listed.no_unit == 4 and {p.name for p in listed.points} == {
        "Supply Air Flow Sensor",
        "Heating Request",
    }
    every = {p.name: p for p in ops.model_points(db, building).points}
    assert every["Occupancy Count Sensor"].unitless == "class"


def test_has_no_unit_is_kept_on_the_point_changes_nothing_published_and_is_undone(db, tmp_path):
    building, pts = _world(db, tmp_path)
    req = pts["Heating Request"]
    from plenum.ops import publish_points

    def hash_of():
        with db.cursor() as cur:
            model = publish_points.load(cur, [building])
        db.rollback()
        return model.setups[building][req]

    before = hash_of()
    dry = ops.set_points(db, [req], no_unit=True)
    assert dry.ok and not dry.committed and len(dry.changed) == 1
    done = ops.set_points(db, [req], no_unit=True, by="sam", commit=True)
    assert done.ok and done.committed
    assert hash_of() == before  # not held: nothing that is published changed
    a = ops.needs_attention(db, building)
    assert a.counts["unit"] == 3
    assert [x["point"] for x in a.left if x["kind"] == "unit"] == ["Heating Request"]
    assert ops.model_points(db, building).no_unit == 3
    # a point with a unit cannot be said to have none; a unit clears the answer
    flow = next(p for p in ops.model_points(db, building).points if p.unit == "cfm")
    refused = ops.set_point(db, flow.id, no_unit=True)
    assert refused.problems and "has a unit (cfm)" in refused.problems[0]
    assert ops.set_point(db, req, unit="%", commit=True).ok
    assert ops.model_points(db, building, query="Heating Request").points[0].unitless is None
    # asked again
    assert ops.set_point(db, req, unit="", commit=True).ok
    assert ops.set_points(db, [req], no_unit=True, commit=True).ok
    assert ops.set_points(db, [req], no_unit=False, commit=True).ok
    assert ops.needs_attention(db, building).counts["unit"] == 4


def test_an_owner_class_can_say_it_has_no_unit(db, tmp_path):
    building, _ = _world(db, tmp_path)
    r = ops.add_point_class(db, "Cooling Request", "brick:Point", no_unit=True, commit=True)
    assert r.ok and r.after["no_unit"] is True
    # and a class under it has none either
    under = ops.add_point_class(db, "Zone Cooling Request", r.target.curie, commit=True)
    assert under.ok
    with db.cursor() as cur:
        from plenum.ops.point_list import unitless_classes

        got = unitless_classes(cur)
    db.rollback()
    assert {r.target.id, under.target.id} <= got


def test_leave_it_takes_a_wrong_type_line_off_and_ask_again_brings_it_back(db, tmp_path):
    building, pts = _world(db, tmp_path)
    cmd = pts["Valve Position Command"]
    assert ops.too_general(db, building).findings
    assert ops.leave_as_is(db, [cmd], by="sam", commit=True).committed
    tg = ops.too_general(db, building)
    assert tg.findings == [] and tg.left == 1
    a = ops.needs_attention(db, building)
    assert a.counts["type"] == 0 and [x["kind"] for x in a.left] == ["type"]
    assert ops.leave_as_is(db, [cmd], leave=False, commit=True).committed
    assert ops.needs_attention(db, building).counts["type"] == 1
    assert not ops.leave_as_is(db, [cmd], kind="unit").ok


def test_matches_made_together_are_undone_together(db, tmp_path):
    building, pts = _world(db, tmp_path)
    a = ops.needs_attention(db, building)
    pairs = [
        {"setpoint": x.point_id, "sensor": x.suggest["id"]}
        for g in a.groups
        if g.kind == "setpoint"
        for x in g.lines
    ]
    assert ops.link_setpoints(db, pairs, commit=True).committed
    after = ops.needs_attention(db, building)
    assert after.counts["setpoint"] == 0 and len(after.matched) == 2
    sps = [p["setpoint"] for p in pairs]
    assert ops.unlink_setpoints(db, sps, commit=True).committed
    assert ops.needs_attention(db, building).counts["setpoint"] == 2
    # all or nothing: one that is not linked refuses them all
    assert not ops.unlink_setpoints(db, sps).ok


def test_the_page_reads_it_in_one_request_and_the_mcp_tool_answers_short(db, tmp_path):
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    building, pts = _world(db, tmp_path)
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    got = viewer.get("/api/points/attention", params={"building": building}).json()
    assert got["counts"] == {"type": 1, "setpoint": 2, "unit": 4}
    # a viewer reads; leaving a line is an operator's
    r = viewer.post("/api/points/attention/leave", json={"points": [pts["Heating Request"]]})
    assert r.status_code == 403

    async def go():
        async with Client(build_server(TEST_URL)) as c:
            r = await c.call_tool("needs_attention", {"building": building})
            out = r.structured_content
            assert out["counts"]["unit"] == 4 and out["not_asked"] == 2
            sp = [g for g in out["groups"] if g["kind"] == "setpoint"]
            assert all(g["sensors"][0] for g in sp)

    anyio.run(go)


def test_a_unit_is_suggested_from_the_same_quantity_and_never_guessed(db, tmp_path):
    building, _ = _world(db, tmp_path)
    flows = {p.owner: p.id for p in ops.model_points(db, building, query="Supply Air Flow").points}
    assert ops.set_point(db, flows["VAV-2"], unit="cfm", commit=True).ok
    # another class of the same Brick quantity, with no peer of its class on a box
    assert ops.set_point(db, flows["VAV-3"], brick_class="brick:Air_Flow_Sensor", commit=True).ok
    lines = {
        (x.owner, x.point): x
        for g in ops.needs_attention(db, building).groups
        if g.kind == "unit"
        for x in g.lines
    }
    three = lines[("VAV-3", "Air Flow Sensor")]
    assert three.suggest == {
        "unit": "cfm",
        "why": "the other volume flow rate points in this model are in cfm",
    }
    # the points disagree: no suggestion
    assert ops.set_point(db, flows["VAV-4"], unit="L/s", commit=True).ok
    assert ops.set_point(db, flows["VAV-5"], unit="L/s", commit=True).ok
    lines = {
        (x.owner, x.point): x
        for g in ops.needs_attention(db, building).groups
        if g.kind == "unit"
        for x in g.lines
    }
    assert lines[("VAV-1", "Supply Air Flow Sensor")].suggest is None
    assert lines[("VAV-3", "Air Flow Sensor")].suggest is None


def test_point_check_is_its_own_page_and_its_help_names_only_what_it_has():
    """0.46.1: Needs attention left Data integration for a Point check page
    under Point data, below Trends; the Ontology check is the Model check,
    and the old addresses still open both."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    app = (root / "ui/src/App.tsx").read_text()
    order = [m.group(1) for m in re.finditer(r'label: "([^"]+)"', app)]
    assert order.index("Point check") == order.index("Trends") + 1
    assert "Ontology check" not in order and "Model check" in order
    assert (
        'path="/point-check"' in app
        and 'path="/ontology-check" element={<Navigate to="/model-check"' in app
    )
    integration = (root / "ui/src/pages/DataIntegration.tsx").read_text()
    assert "<NeedsAttention" not in integration and "/point-check?" in integration
    assert "MovedChecks" not in (root / "ui/src/BrickCheck.tsx").read_text()

    page = re.sub(
        r"\s+",
        " ",
        "".join(
            (root / "ui/src" / f).read_text()
            for f in (
                "pages/PointCheck.tsx",
                "NeedsAttention.tsx",
                "BuildingScope.tsx",
                "UnitPicker.tsx",
                "ClassPicker.tsx",
            )
        ),
    )
    help_text = ops.help("pointcheck").text
    assert ops.help("pointcheck").title == "Point check"
    assert ops.help("ontology").title == "Model check"
    named = set(re.findall(r"\*\*([^*]+)\*\*", help_text))
    # buttons with a count in them
    not_controls = {
        "Match N ticked",
        "Change all N like this",
        "Match all N like this",
        "Set all N like this",
        "Leave all N like this",
    }
    for name in sorted(named - not_controls):
        assert name in page, f"the help names {name!r}, which the page does not have"
    assert {"Wrong type", "Setpoint not matched", "No unit", "Match", "Unmatch", "Matched"} <= named
    assert {
        "Change",
        "Leave it",
        "It has none",
        "Pick another",
        "Left as it is",
        "Ask again",
        "Undo",
    } <= named
