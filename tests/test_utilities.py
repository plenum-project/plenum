"""0.11.0: Utilities — meters, what is under them, what they measure."""

import psycopg
import pytest

from plenum import ops
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in

BRICK = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.4/Brick> a owl:Ontology ; owl:versionInfo "1.4.4" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Chiller a owl:Class ; rdfs:label "Chiller" ; rdfs:subClassOf brick:Equipment .
brick:Meter a owl:Class ; rdfs:label "Meter" ; rdfs:subClassOf brick:Equipment .
brick:Building_Meter a owl:Class ; rdfs:label "Building Meter" ; rdfs:subClassOf brick:Meter .
brick:Electrical_Meter a owl:Class ; rdfs:label "Electrical Meter" ;
    rdfs:subClassOf brick:Meter .
brick:Building_Electrical_Meter a owl:Class ; rdfs:label "Building Electrical Meter" ;
    rdfs:subClassOf brick:Building_Meter, brick:Electrical_Meter .
brick:Water_Meter a owl:Class ; rdfs:label "Water Meter" ; rdfs:subClassOf brick:Meter .
brick:Chilled_Water_Meter a owl:Class ; rdfs:label "Chilled Water Meter" ;
    rdfs:subClassOf brick:Water_Meter .
"""


def _ok(r):
    assert r.ok, r.problems
    return r.target.id


@pytest.fixture
def world(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK)
    ops.brick_load(db, ttl)
    site = _ok(ops.create(db, "Campus", "rec:Site", commit=True))
    a = _ok(ops.create(db, "Building A", "rec:Building", site, commit=True))
    b = _ok(ops.create(db, "Building B", "rec:Building", site, commit=True))
    room = _ok(ops.create(db, "Suite 300", "rec:Room", a, commit=True))

    def eq(name, cls, where):
        return _ok(ops.add_equipment(db, name, cls, located_in=where, commit=True))

    return {
        "db": db,
        "a": a,
        "b": b,
        "room": room,
        "main": eq("EM-MAIN", "brick:Building_Electrical_Meter", a),
        "sub_a": eq("EM-A", "brick:Electrical_Meter", a),
        "sub_b": eq("EM-B", "brick:Electrical_Meter", b),
        "chw": eq("CHWM-1", "brick:Chilled_Water_Meter", a),
        "plain": eq("M-1", "brick:Meter", a),
        "chiller": eq("CH-1", "brick:Chiller", a),
    }


def _meters(db, under=None):
    res = ops.utilities(db, under=under)
    return res, {m.name: m for m in res.meters}


def _problem(r):
    assert not r.ok and not r.committed
    return r.problems[0]


def test_meters_are_equipment_listed_by_utility_from_their_class(world):
    res, m = _meters(world["db"])
    assert sorted(m) == ["CHWM-1", "EM-A", "EM-B", "EM-MAIN", "M-1"]  # the chiller is not one
    assert m["EM-MAIN"].utility_label == "Electrical"  # a building meter says where, not what
    assert m["CHWM-1"].utility_label == "Chilled Water"  # the finer of water and chilled water
    assert (m["M-1"].utility, m["M-1"].utility_label) == ("", "Other")
    assert m["EM-B"].building.name == "Building B"
    assert [(u.label, u.meters) for u in res.utilities] == [
        ("Chilled Water", 1),
        ("Electrical", 3),
        ("Other", 1),
    ]
    # Mechanical leaves meters to Utilities
    assert [e.name for e in ops.mechanical(world["db"]).equipment] == ["CH-1"]
    assert len(ops.mechanical(world["db"], meters=True).equipment) == 6


def test_a_main_meter_splits_into_submeters_that_measure_buildings(world):
    db = world["db"]
    for sub in ("sub_a", "sub_b"):
        assert ops.meter_link(db, world["main"], "hasSubMeter", world[sub], commit=True).ok
    assert ops.meter_link(db, world["sub_a"], "meters", world["a"], commit=True).ok
    assert ops.meter_link(db, world["sub_b"], "meters", world["b"], commit=True).ok
    assert ops.meter_link(db, world["chw"], "meters", world["chiller"], commit=True).ok
    assert ops.meter_link(db, world["sub_a"], "meters", world["room"], commit=True).ok
    res, m = _meters(db)
    assert [r.name for r in m["EM-MAIN"].submeters] == ["EM-A", "EM-B"]
    assert m["EM-A"].submeter_of.name == "EM-MAIN"
    assert [(r.name, r.kind) for r in m["EM-A"].meters] == [
        ("Building A", "location"),
        ("Suite 300", "location"),
    ]
    assert [(r.name, r.kind) for r in m["CHWM-1"].meters] == [("CH-1", "equipment")]
    assert [r.name for r in res.measured] == ["Building A", "Building B", "CH-1", "Suite 300"]
    # taken away again
    gone = ops.meter_link(db, world["sub_a"], "meters", world["room"], remove=True, commit=True)
    assert gone.ok and gone.action == "unrelate"
    assert [r.name for r in _meters(db)[1]["EM-A"].meters] == ["Building A"]
    assert "no such link" in _problem(
        ops.meter_link(db, world["sub_a"], "meters", world["room"], remove=True, commit=True)
    )


def test_links_that_make_no_sense_are_refused(world):
    db, w = world["db"], world
    assert ops.meter_link(db, w["main"], "hasSubMeter", w["sub_a"], commit=True).ok
    link = lambda s, p, o: _problem(ops.meter_link(db, w[s], p, w[o], commit=True))  # noqa: E731
    assert "already has that link" in link("main", "hasSubMeter", "sub_a")
    assert "already under EM-MAIN" in link("sub_b", "hasSubMeter", "sub_a")  # one meter above
    assert "itself under" in link("sub_a", "hasSubMeter", "main")  # no loop
    assert "cannot be linked to itself" in link("main", "hasSubMeter", "main")
    assert "is not a meter" in link("main", "hasSubMeter", "chiller")
    assert "is not a meter" in link("chiller", "meters", "a")
    assert "is a meter" in link("main", "meters", "sub_b")  # that is a submeter
    assert "unknown link" in link("main", "feeds", "sub_b")
    # a dry run changes nothing
    assert not ops.meter_link(db, w["main"], "hasSubMeter", w["sub_b"]).committed
    assert [r.name for r in _meters(db)[1]["EM-MAIN"].submeters] == ["EM-A"]


def test_a_meter_id_is_on_one_meter_and_an_account_on_several(world):
    db, w = world["db"], world
    s = ops.set_meter_identifier(db, w["sub_a"], "meter-id", " OWN-E-0042 ", by="sam", commit=True)
    assert s.ok and s.after == {"meter-id": "OWN-E-0042"}
    assert ops.set_meter_identifier(db, w["sub_a"], "utility-account", "4455667788", commit=True).ok
    m = _meters(db)[1]["EM-A"]
    assert (m.meter_id, m.account, m.account_shared_with) == ("OWN-E-0042", "4455667788", [])
    taken = ops.set_meter_identifier(db, w["sub_b"], "meter-id", "OWN-E-0042", commit=True)
    assert _problem(taken) == "meter ID OWN-E-0042 is already on EM-A"
    # one utility account may cover several meters (0.13.3); each names the others
    assert ops.set_meter_identifier(db, w["sub_b"], "utility-account", "4455667788", commit=True).ok
    assert ops.set_meter_identifier(db, w["main"], "utility-account", "4455667788", commit=True).ok
    meters = _meters(db)[1]
    assert [r.name for r in meters["EM-A"].account_shared_with] == ["EM-B", "EM-MAIN"]
    assert [r.name for r in meters["EM-MAIN"].account_shared_with] == ["EM-A", "EM-B"]
    # taking it off one leaves it on the others
    assert ops.set_meter_identifier(db, w["main"], "utility-account", "", commit=True).ok
    meters = _meters(db)[1]
    assert meters["EM-MAIN"].account is None
    assert [r.name for r in meters["EM-A"].account_shared_with] == ["EM-B"]
    # the database holds the rule too: a meter ID twice is refused, an account is not
    with db.cursor() as cur:
        cur.execute("select shared from identifier where source_system = 'utility-account'")
        assert {r[0] for r in cur.fetchall()} == {True}
        with pytest.raises(psycopg.errors.UniqueViolation):
            cur.execute(
                "insert into identifier (entity_id, source_system, external_id) "
                "values (%s, 'meter-id', 'OWN-E-0042')",
                (w["sub_b"],),
            )
    db.rollback()
    assert ops.set_meter_identifier(db, w["sub_b"], "utility-account", "", commit=True).ok
    # the same number may be a meter ID on one and an account on another: two systems
    assert ops.set_meter_identifier(db, w["sub_b"], "utility-account", "OWN-E-0042", commit=True).ok
    # found by it, like any identifier
    assert ops.tree(db, root="OWN-E-0042", depth=0, attributes=False).roots
    # refused: not a meter, not a known system, too long, no change
    assert "not a meter" in _problem(
        ops.set_meter_identifier(db, w["chiller"], "meter-id", "X", commit=True)
    )
    assert "unknown identifier" in _problem(
        ops.set_meter_identifier(db, w["sub_a"], "csv", "X", commit=True)
    )
    assert "at most 100" in _problem(
        ops.set_meter_identifier(db, w["sub_a"], "meter-id", "x" * 101, commit=True)
    )
    assert (
        _problem(ops.set_meter_identifier(db, w["sub_a"], "meter-id", "OWN-E-0042", commit=True))
        == "nothing to change"
    )
    # taken off
    assert ops.set_meter_identifier(db, w["sub_a"], "meter-id", "", commit=True).ok
    assert _meters(db)[1]["EM-A"].meter_id is None


def test_a_virtual_meter_is_marked_and_nothing_is_calculated(world):
    db, w = world["db"], world
    assert not _meters(db)[1]["EM-MAIN"].virtual
    assert ops.set_meter_virtual(db, w["main"], True, by="sam", commit=True).ok
    assert _meters(db)[1]["EM-MAIN"].virtual
    assert _problem(ops.set_meter_virtual(db, w["main"], True, commit=True)) == "nothing to change"
    assert "not a meter" in _problem(ops.set_meter_virtual(db, w["chiller"], True, commit=True))
    assert ops.set_meter_virtual(db, w["main"], False, commit=True).ok
    assert not _meters(db)[1]["EM-MAIN"].virtual


def test_a_meter_is_marked_as_measuring_generation(world, capsys, monkeypatch):
    db, w = world["db"], world
    mark = ops.set_meter_generation
    totals = _meters(db)[0].totals
    assert not _meters(db)[1]["EM-MAIN"].generation
    dry = mark(db, w["main"], True)
    assert dry.ok and not dry.committed and not _meters(db)[1]["EM-MAIN"].generation
    r = mark(db, w["main"], True, by="sam", commit=True)
    assert r.committed and (r.before, r.after) == ({"generation": False}, {"generation": True})
    assert _meters(db)[1]["EM-MAIN"].generation
    assert _meters(db)[0].totals == totals
    assert _problem(mark(db, w["main"], True, commit=True)) == "nothing to change"
    assert "not a meter" in _problem(mark(db, w["chiller"], True, commit=True))
    assert ops.duplicate_meter(db, w["main"], commit=True).after["generation"] is True
    assert mark(db, w["main"], False, commit=True).ok
    assert not _meters(db)[1]["EM-MAIN"].generation

    from plenum import cli

    class _Same:
        def __enter__(self):
            return db

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(cli, "connect", lambda *a, **kw: _Same())
    assert cli.main(["mech", "generation", w["main"], "yes"]) == 0
    assert "produces" in capsys.readouterr().out
    assert _meters(db)[1]["EM-MAIN"].generation


def test_an_owner_adds_a_meter_brick_does_not_have(world):
    db, w = world["db"], world
    added = ops.add_equipment_class(
        db, "Compressed Air Meter", "brick:Meter", by="sam", commit=True
    )
    assert added.ok and added.target.curie == "own:Compressed_Air_Meter"
    air = _ok(
        ops.add_equipment(db, "CAM-1", "own:Compressed_Air_Meter", located_in=w["a"], commit=True)
    )
    res, m = _meters(db)
    assert (m["CAM-1"].utility, m["CAM-1"].utility_label) == (
        "Compressed_Air_Meter",
        "Compressed Air",
    )
    assert "Compressed Air" in [u.label for u in res.utilities]
    assert ops.meter_link(db, air, "meters", w["a"], commit=True).ok
    # refused: Brick has it; added twice; not under equipment; not a name
    has = ops.add_equipment_class(db, "electrical meter", "brick:Meter", commit=True)
    assert "Brick already has" in _problem(has)
    again = ops.add_equipment_class(db, "Compressed Air Meter", "brick:Meter", commit=True)
    assert "you already added" in _problem(again)
    # one Plenum brings is not said to be the owner's (0.30.5)
    assert "Plenum already has" in _problem(
        ops.add_equipment_class(db, "steam meter", "brick:Meter", commit=True)
    )
    assert "not an equipment type" in _problem(
        ops.add_equipment_class(db, "Odd Thing", "brick:Point", commit=True)
    )
    assert _problem(ops.add_equipment_class(db, "<script>", "brick:Meter", commit=True))


def test_narrowed_to_a_building_a_chain_is_not_cut_off(world):
    db, w = world["db"], world
    assert ops.meter_link(db, w["main"], "hasSubMeter", w["sub_b"], commit=True).ok
    assert ops.meter_link(db, w["sub_b"], "meters", w["b"], commit=True).ok
    res, m = _meters(db, under=w["b"])
    # EM-B is in B; EM-MAIN is in A but is above it
    assert sorted(m) == ["EM-B", "EM-MAIN"] and res.scope.name == "Building B"
    assert [r.name for r in res.measured] == ["Building B"]


def test_utilities_over_http_and_roles(world):
    w = world
    op = signed_in(build_app(TEST_URL))
    r = op.post(
        "/api/utilities/links",
        json={"meter": w["main"], "predicate": "hasSubMeter", "object": w["sub_a"]},
    )
    assert r.status_code == 200 and r.json()["committed"]
    r = op.put(f"/api/utilities/meters/{w['sub_a']}/identifiers", json={"meter_id": "M-7"})
    assert r.json()["committed"]
    r = op.put(f"/api/utilities/meters/{w['sub_a']}/virtual", json={"virtual": True})
    assert r.json()["committed"]
    got = {m["name"]: m for m in op.get("/api/utilities").json()["meters"]}
    assert got["EM-A"]["meter_id"] == "M-7" and got["EM-A"]["virtual"]
    assert got["EM-A"]["submeter_of"]["name"] == "EM-MAIN"
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.get("/api/utilities").status_code == 200
    for method, path, body in (
        (
            "post",
            "/api/utilities/links",
            {"meter": w["main"], "predicate": "meters", "object": w["a"]},
        ),
        ("put", f"/api/utilities/meters/{w['main']}/identifiers", {"meter_id": "X"}),
        ("put", f"/api/utilities/meters/{w['main']}/virtual", {"virtual": True}),
        ("post", "/api/equipment-classes", {"label": "Steam Meter", "parent": "brick:Meter"}),
    ):
        assert getattr(viewer, method)(path, json=body).status_code == 403, path
    from fastapi.testclient import TestClient

    assert TestClient(build_app(TEST_URL)).get("/api/utilities").status_code == 401


def test_the_agent_reads_and_builds_utilities_and_brick_gets_the_links(world):
    import anyio
    from mcp import Client
    from rdflib import Namespace

    from plenum.export.brick import export_graph
    from plenum.mcp_server import build_server

    db, w = world["db"], world

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            dry = await a.call_tool(
                "meter_link", {"meter": w["main"], "predicate": "hasSubMeter", "object": w["sub_a"]}
            )
            assert not dry.structured_content["committed"]
            for obj, pred, src in (
                (w["sub_a"], "hasSubMeter", w["main"]),
                (w["a"], "meters", w["sub_a"]),
            ):
                r = await a.call_tool(
                    "meter_link", {"meter": src, "predicate": pred, "object": obj, "commit": True}
                )
                assert r.structured_content["committed"]
            r = await a.call_tool(
                "set_meter",
                {"meter": w["main"], "meter_id": "M-1", "virtual": True, "commit": True},
            )
            assert r.structured_content["ok"] and len(r.structured_content["changes"]) == 2
            got = (await a.call_tool("utilities", {})).structured_content
            main = next(m for m in got["meters"] if m["name"] == "EM-MAIN")
            assert main["virtual"] and main["meter_id"] == "M-1"
            assert [s["name"] for s in main["submeters"]] == ["EM-A"]

    anyio.run(go)
    g = export_graph(db, "urn:test#")
    brick = Namespace("https://brickschema.org/schema/Brick#")
    assert len(list(g.triples((None, brick.hasSubMeter, None)))) == 1
    assert len(list(g.triples((None, brick.meters, None)))) == 1
    assert len(list(g.triples((None, brick.isVirtualMeter, None)))) == 1


def test_the_utilities_help_names_only_controls_the_screen_has():
    """As for Mechanical: the help cannot drift from the screen unnoticed."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = "".join(
        (root / "ui/src" / f).read_text()
        for f in (
            "pages/Utilities.tsx",
            "BuildingScope.tsx",
            "UtilDiagram.tsx",
            "HistorianId.tsx",
            "MeasurePicker.tsx",
            "Aliases.tsx",
        )
    )
    page = re.sub(r"\s+", " ", page)
    text = ops.help("utilities").text
    assert ops.help("utilities").title == "Utilities"
    for name in set(re.findall(r"\*\*([^*]+)\*\*", text)):
        assert name in page, f"help mentions {name!r}; the Utilities page has no such control"
    assert "does not calculate anything" in text  # what it does not do is said plainly


def test_a_historian_id_is_on_one_equipment_and_any_equipment_may_have_one(world):
    """0.11.1: an equipment's record id where its history is today — what a
    published model is joined to existing time series by."""
    db, w = world["db"], world
    s = ops.set_historian_id(db, w["chiller"], " p:site:r:2a1b-3c4d ", by="sam", commit=True)
    assert s.ok and s.after == {"historian": "p:site:r:2a1b-3c4d"}  # not only a meter's
    assert ops.set_historian_id(db, w["main"], "p:site:r:9f00-0001", commit=True).ok
    eq = {e.name: e for e in ops.mechanical(db).equipment}
    assert eq["CH-1"].historian_id == "p:site:r:2a1b-3c4d"
    assert _meters(db)[1]["EM-MAIN"].historian_id == "p:site:r:9f00-0001"
    taken = ops.set_historian_id(db, w["sub_a"], "p:site:r:2a1b-3c4d", commit=True)
    assert _problem(taken) == "historian ID p:site:r:2a1b-3c4d is already on CH-1"
    # an equipment is found by it, like any identifier
    assert ops.set_historian_id(db, "p:site:r:2a1b-3c4d", "", commit=True).ok  # and taken off
    assert {e.name: e for e in ops.mechanical(db).equipment}["CH-1"].historian_id is None
    # the meter-only numbers stay a meter's
    assert "not a meter" in _problem(
        ops.set_meter_identifier(db, w["chiller"], "meter-id", "X", commit=True)
    )
    # over HTTP: an operator's to set, a viewer's to read
    op = signed_in(build_app(TEST_URL))
    r = op.put(f"/api/equipment/{w['chiller']}/historian-id", json={"value": "SS-1"})
    assert r.status_code == 200 and r.json()["committed"]
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    got = {e["name"]: e for e in viewer.get("/api/mechanical").json()["equipment"]}
    assert got["CH-1"]["historian_id"] == "SS-1"
    refused = viewer.put(f"/api/equipment/{w['chiller']}/historian-id", json={"value": "X"})
    assert refused.status_code == 403


# --- 0.11.8: custom items, loops, a copy, water meters by use ----------------

MORE = (
    BRICK
    + """
brick:Hot_Water_Meter a owl:Class ; rdfs:label "Hot Water Meter" ;
    rdfs:subClassOf brick:Water_Meter .
brick:Transformer a owl:Class ; rdfs:label "Transformer" ; rdfs:subClassOf brick:Equipment .
brick:Collection a owl:Class ; rdfs:label "Collection" .
brick:Loop a owl:Class ; rdfs:label "Loop" ; rdfs:subClassOf brick:Collection .
brick:Domestic_Water_Loop a owl:Class ; rdfs:label "Domestic Water Loop" ;
    rdfs:subClassOf brick:Loop .
"""
)


@pytest.fixture
def more(world, tmp_path):
    ttl = tmp_path / "Brick2.ttl"
    ttl.write_text(MORE)
    ops.brick_load(world["db"], ttl)
    return world


def test_what_only_a_meter_knows_is_made_here_and_stays_out_of_mechanical(more):
    db = more["db"]
    mri = ops.add_equipment(
        db, "MRI-1", "brick:Equipment", located_in=more["a"], metered_only=True, commit=True
    )
    assert mri.ok and mri.after["metered_only"] is True
    tx = _ok(
        ops.add_equipment(
            db, "TX-1", "brick:Transformer", located_in=more["b"], metered_only=True, commit=True
        )
    )
    # listed in Utilities whether or not a meter measures it yet
    res, _ = _meters(db)
    assert [(c.name, c.label, c.building.name, c.metered_by) for c in res.custom] == [
        ("MRI-1", "Equipment", "Building A", []),
        ("TX-1", "Transformer", "Building B", []),
    ]
    assert ops.meter_link(db, more["sub_a"], "meters", mri.target.id, commit=True).ok
    res, m = _meters(db)
    by = {c.name: c for c in res.custom}
    assert [r.name for r in by["MRI-1"].metered_by] == ["EM-A"]
    assert [t.name for t in m["EM-A"].meters] == ["MRI-1"]
    assert "MRI-1" in [r.name for r in res.measured]
    # it takes a Historian ID like any equipment
    assert ops.set_meter_identifier(db, tx, "historian", "p:x:r:tx1", commit=True).ok
    assert {c.name: c.historian_id for c in _meters(db)[0].custom}["TX-1"] == "p:x:r:tx1"
    # and Mechanical never shows it, with or without meters
    assert [e.name for e in ops.mechanical(db).equipment] == ["CH-1"]
    assert "MRI-1" not in [e.name for e in ops.mechanical(db, meters=True).equipment]
    # narrowed to a building: what is there, and what a meter there measures
    assert [c.name for c in _meters(db, under=more["a"])[0].custom] == ["MRI-1"]
    assert [c.name for c in _meters(db, under=more["b"])[0].custom] == ["TX-1"]
    # it is not mechanical: no parts, feeds or loops; and a meter is added as a meter
    assert "no parts, feeds or loops" in _problem(
        ops.add_equipment(db, "X", fed_by=more["chiller"], metered_only=True, commit=True)
    )
    assert "is a meter: add it as a meter" in _problem(
        ops.add_equipment(db, "X", "brick:Electrical_Meter", metered_only=True, commit=True)
    )
    # removed like any equipment; its link goes with it
    assert ops.remove_mechanical(db, mri.target.id, commit=True).ok
    res, m = _meters(db)
    assert [c.name for c in res.custom] == ["TX-1"] and m["EM-A"].meters == []


def test_a_meter_measures_a_loop_or_a_system(more):
    db = more["db"]
    loop = _ok(
        ops.add_collection(
            db,
            "Domestic Water Loop",
            "brick:Domestic_Water_Loop",
            located_in=more["a"],
            commit=True,
        )
    )
    wm = _ok(ops.add_equipment(db, "WM-1", "brick:Water_Meter", located_in=more["b"], commit=True))
    r = ops.meter_link(db, wm, "meters", loop, commit=True)
    assert r.ok and r.after["meters"]["name"] == "Domestic Water Loop"
    res, m = _meters(db)
    assert [(t.name, t.kind) for t in m["WM-1"].meters] == [("Domestic Water Loop", "collection")]
    assert "Domestic Water Loop" in [x.name for x in res.measured]
    # a meter elsewhere that measures a loop of this building shows with the building
    assert "WM-1" in _meters(db, under=more["a"])[1]
    # exported as Brick says it: the meter `meters` the loop
    from plenum.export.brick import BRICK as B
    from plenum.export.brick import export_graph

    g = export_graph(db, "urn:t:")
    assert any(
        str(s).endswith(wm) and str(o).endswith(loop) for s, o in g.subject_objects(B.meters)
    )
    assert ops.meter_link(db, wm, "meters", loop, remove=True, commit=True).ok


def test_a_copy_of_a_meter_keeps_what_it_is_and_drops_what_is_one_meters_alone(more):
    db = more["db"]
    assert ops.meter_link(db, more["main"], "hasSubMeter", more["sub_a"], commit=True).ok
    assert ops.meter_link(db, more["sub_a"], "meters", more["a"], commit=True).ok
    assert ops.meter_link(db, more["sub_a"], "meters", more["chiller"], commit=True).ok
    assert ops.set_meter_identifier(db, more["sub_a"], "meter-id", "M-100", commit=True).ok
    assert ops.set_meter_identifier(db, more["sub_a"], "historian", "p:x:r:a", commit=True).ok
    assert ops.set_meter_virtual(db, more["sub_a"], True, commit=True).ok

    dry = ops.duplicate_meter(db, more["sub_a"])
    assert dry.ok and not dry.committed and dry.target.name == "EM-A 2"
    r = ops.duplicate_meter(db, more["sub_a"], by="jacob", commit=True)
    assert r.committed and r.after["measures"] == 2 and r.after["virtual"] is True
    _, m = _meters(db)
    copy = m["EM-A 2"]
    assert copy.curie == "brick:Electrical_Meter" and copy.building.name == "Building A"
    assert copy.submeter_of.name == "EM-MAIN"
    assert sorted(t.name for t in copy.meters) == ["Building A", "CH-1"]
    assert copy.virtual is True
    assert (copy.meter_id, copy.account, copy.historian_id) == (None, None, None)
    assert sorted(s.name for s in m["EM-MAIN"].submeters) == ["EM-A", "EM-A 2"]
    # a trailing number is raised past the names already taken
    one = _ok(
        ops.add_equipment(db, "WM-01", "brick:Water_Meter", located_in=more["a"], commit=True)
    )
    _ok(ops.add_equipment(db, "WM-02", "brick:Water_Meter", located_in=more["a"], commit=True))
    assert ops.duplicate_meter(db, one, commit=True).target.name == "WM-03"
    assert ops.duplicate_meter(db, one, name="WM-NORTH", commit=True).target.name == "WM-NORTH"
    assert "is not a meter" in _problem(ops.duplicate_meter(db, more["chiller"], commit=True))


def test_water_meters_by_use_come_with_plenum_as_additions_to_brick(more):
    db = more["db"]
    r = ops.brick_classes(db, kind="Equipment", under="brick:Meter", own_only=True)
    own = {c.label: (c.parent, c.own) for c in r.classes if c.own}
    assert own == {
        "Irrigation Water Meter": ("Water Meter", True),
        "Domestic Water Meter": ("Water Meter", True),
        "Fire Water Meter": ("Water Meter", True),
        "Reclaimed Water Meter": ("Water Meter", True),
        "Makeup Water Meter": ("Water Meter", True),
        "Heating Hot Water Meter": ("Hot Water Meter", True),
        "Domestic Hot Water Meter": ("Hot Water Meter", True),
        "Steam Meter": ("Meter", True),  # 0.30.5
        "Building Steam Meter": (own["Building Steam Meter"][0], True),
    }
    assert own["Building Steam Meter"][0] in ("Steam Meter", "Building Meter")
    wm = _ok(
        ops.add_equipment(db, "MU-1", "own:Makeup_Water_Meter", located_in=more["a"], commit=True)
    )
    _, m = _meters(db)
    assert m["MU-1"].utility_label == "Water"  # the utility is the Brick class above it
    hw = _ok(
        ops.add_equipment(
            db, "DHW-1", "own:Domestic_Hot_Water_Meter", located_in=more["a"], commit=True
        )
    )
    assert _meters(db)[1]["DHW-1"].utility_label == "Hot Water"
    # loading Brick again keeps them, once each
    ops.brick_load(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from brick_class where curie like 'own:%%Water_Meter'")
        assert cur.fetchone()[0] == 7
        cur.execute("select count(*) from brick_subclass where class_iri like 'urn:plenum:own#%%'")
        assert cur.fetchone()[0] == 10  # the seven, Steam Meter, and Building Steam Meter's two
    db.rollback()
    assert wm and hw


def test_steam_meters_come_with_plenum(more):
    """0.30.5: Brick has no steam meter. Steam Meter is a utility of its own;
    Building Steam Meter is the one a building's steam total is read from."""
    db = more["db"]
    r = ops.brick_classes(db, kind="Equipment", under="brick:Meter", own_only=True)
    own = {c.label for c in r.classes if c.own}
    assert {"Steam Meter", "Building Steam Meter"} <= own
    _ok(ops.add_equipment(db, "STM-1", "own:Steam_Meter", located_in=more["a"], commit=True))
    _ok(
        ops.add_equipment(
            db, "STM-B", "own:Building_Steam_Meter", located_in=more["a"], commit=True
        )
    )
    _, m = _meters(db)
    assert (m["STM-1"].utility_label, m["STM-1"].building_meter) == ("Steam", False)
    assert (m["STM-B"].utility_label, m["STM-B"].building_meter) == ("Steam", True)
    assert m["STM-B"].utility == m["STM-1"].utility == "Steam_Meter"
    with db.cursor() as cur:
        cur.execute(
            "select p.curie from brick_subclass s join brick_class p on p.iri = s.parent_iri "
            "where s.class_iri = 'urn:plenum:own#Building_Steam_Meter' order by 1"
        )
        assert [x[0] for x in cur.fetchall()] == ["brick:Building_Meter", "own:Steam_Meter"]
    db.rollback()


def test_a_steam_meter_an_owner_added_is_kept(more):
    """An owner who added Steam Meter by hand before 0.30.5 keeps it and its
    meters: the class Plenum now brings has the same identity."""
    db = more["db"]
    with db.cursor() as cur:
        cur.execute("delete from brick_class where iri like 'urn:plenum:own#%%Steam_Meter'")
    db.commit()
    r = ops.add_equipment_class(db, "Steam Meter", "brick:Meter", commit=True)
    assert r.committed and r.target.curie == "own:Steam_Meter"
    mine = _ok(
        ops.add_equipment(db, "STM-OLD", "own:Steam_Meter", located_in=more["a"], commit=True)
    )
    ops.brick_load(db)
    with db.cursor() as cur:
        cur.execute("select count(*) from brick_class where curie = 'own:Steam_Meter'")
        assert cur.fetchone()[0] == 1
        cur.execute("select count(*) from brick_class where curie = 'own:Building_Steam_Meter'")
        assert cur.fetchone()[0] == 1
    assert _meters(db)[1]["STM-OLD"].utility_label == "Steam" and mine
    db.rollback()


def test_custom_and_copy_over_http(more):
    c = signed_in(build_app(TEST_URL))
    r = c.post(
        "/api/mechanical/equipment",
        json={"name": "MRI-2", "located_in": more["a"], "metered_only": True},
    ).json()
    assert r["committed"] and r["after"]["metered_only"] is True
    u = c.get("/api/utilities").json()
    assert [x["name"] for x in u["custom"]] == ["MRI-2"] and u["custom"][0]["metered_by"] == []
    assert "MRI-2" not in [e["name"] for e in c.get("/api/mechanical").json()["equipment"]]
    d = c.post(f"/api/utilities/meters/{more['sub_a']}/duplicate").json()
    assert d["committed"] and d["target"]["name"] == "EM-A 2"
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.post(f"/api/utilities/meters/{more['sub_a']}/duplicate").status_code == 403


def test_the_agent_makes_a_custom_item_and_a_copy(more):
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            made = await a.call_tool(
                "add_equipment",
                {
                    "name": "TX-9",
                    "brick_class": "brick:Transformer",
                    "located_in": more["a"],
                    "metered_only": True,
                    "commit": True,
                },
            )
            assert made.structured_content["committed"]
            link = await a.call_tool(
                "meter_link",
                {"meter": more["sub_a"], "predicate": "meters", "object": "TX-9", "commit": True},
            )
            assert link.structured_content["committed"]
            dry = await a.call_tool("duplicate_meter", {"meter": more["sub_a"]})
            assert not dry.structured_content["committed"]
            copy = await a.call_tool("duplicate_meter", {"meter": more["sub_a"], "commit": True})
            assert copy.structured_content["target"]["name"] == "EM-A 2"
            solar = await a.call_tool(
                "set_meter", {"meter": "EM-A 2", "generation": True, "commit": True}
            )
            assert solar.structured_content["ok"]
            got = (await a.call_tool("utilities", {})).structured_content
            assert [m["name"] for m in got["meters"] if m["generation"]] == ["EM-A 2"]
            assert [(c["name"], len(c["metered_by"])) for c in got["custom"]] == [("TX-9", 2)]
            mech = (await a.call_tool("mechanical", {})).structured_content
            assert "TX-9" not in str(mech)

    anyio.run(go)


# --- 0.14.3: Utilities shows each building's total as it would be published


def test_the_total_of_a_building_is_shown_while_it_is_built(world):
    db = world["db"]
    # EM-A and EM-B both set to measure Building A, neither under the other
    assert ops.meter_link(db, world["sub_a"], "meters", world["a"], commit=True).ok
    assert ops.meter_link(db, world["sub_b"], "meters", world["a"], commit=True).ok
    (total,) = ops.utilities(db).totals
    assert (total.building.name, total.utility_label, total.status) == (
        "Building A",
        "Electrical",
        "total",
    )
    assert [r.name for r in total.counted] == ["EM-A", "EM-B"] and total.not_counted == []
    assert "EM-A + EM-B are added together" in total.note
    # the building meter, set to measure it too, is read and the others are not added
    assert ops.meter_link(db, world["main"], "meters", world["a"], commit=True).ok
    res, m = _meters(db)
    (total,) = res.totals
    assert (m["EM-MAIN"].building_meter, m["EM-A"].building_meter) == (True, False)
    assert [r.name for r in total.counted] == ["EM-MAIN"]
    assert [r.name for r in total.not_counted] == ["EM-A", "EM-B"]
    assert "Read for this building's Electrical total: EM-MAIN" in total.note
    # one meter on a building: nothing to say
    assert ops.meter_link(db, world["sub_a"], "meters", world["a"], remove=True, commit=True).ok
    assert ops.meter_link(db, world["sub_b"], "meters", world["a"], remove=True, commit=True).ok
    (total,) = ops.utilities(db).totals
    assert total.note is None and [r.name for r in total.counted] == ["EM-MAIN"]
    # narrowed to another building, this one's total is not listed
    assert ops.utilities(db, under="Building B").totals == []


def test_a_virtual_total_gives_way_to_the_meters_under_it():
    """0.18.5. A site's virtual total over three buildings, a real meter for
    one of them and a real meter the other two share: neither of the two is
    read from the site total, which also holds the third building's use."""
    from plenum.ops.utilities import counted

    parent = {"TOTAL": None, "M-A": "TOTAL", "M-BC": "TOTAL", "PUMP": "TOTAL"}
    virtual = {"TOTAL"}
    # building B: the shared meter, not the site total
    assert counted({"TOTAL", "M-BC"}, set(), parent, virtual) == ["M-BC"]
    # building C: the shared meter and its own fire pump meter, added
    assert counted({"TOTAL", "M-BC", "PUMP"}, set(), parent, virtual) == ["M-BC", "PUMP"]
    # building A: a typed building meter is still the person's choice
    assert counted({"TOTAL", "M-A"}, {"M-A"}, parent, virtual) == ["M-A"]
    # ... and so is a virtual meter typed as the building meter
    assert counted({"TOTAL", "M-BC"}, {"TOTAL"}, parent, virtual) == ["TOTAL"]
    # a virtual total with nothing under it that measures the building is read
    assert counted({"TOTAL"}, set(), parent, virtual) == ["TOTAL"]
    # a real meter over a real meter is unchanged: the top one, whose reading holds the other
    assert counted({"TOTAL", "M-BC"}, set(), parent, set()) == ["TOTAL"]
    # a virtual total of virtual totals: down to the real meters
    deep = {"SITE": None, "TOTAL": "SITE", "M-BC": "TOTAL"}
    assert counted({"SITE", "TOTAL", "M-BC"}, set(), deep, {"SITE", "TOTAL"}) == ["M-BC"]
    # under the meters that replace it, the old rule still holds
    under = {"TOTAL": None, "M-BC": "TOTAL", "SUB": "M-BC"}
    assert counted({"TOTAL", "M-BC", "SUB"}, set(), under, {"TOTAL"}) == ["M-BC"]
