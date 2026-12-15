"""0.39.0: a project's ASHRAE 223 model read into a building — connection
points, connections, junctions and sensors held; feeds links worked out from
them; everything else kept as said; written back; taken out again."""

import pytest
from rdflib import BNode, Graph

from plenum import cli, ops
from plenum.ops.s223 import sample_model
from tests.conftest import TEST_URL, signed_in

B = "Demo Building"

LOOP = """
@prefix s223: <http://data.ashrae.org/standard223#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix x: <urn:example:plant#> .

x:pump a s223:Pump ; rdfs:label "CHW Pump 1" ; s223:cnx x:pump-in, x:pump-out ;
    x:commissionedBy "the mechanical contractor" .
x:chiller a s223:Chiller ; rdfs:label "Chiller 1" ; s223:cnx x:ch-in, x:ch-out .
x:pump-in a s223:InletConnectionPoint ; rdfs:label "Pump In" ; s223:hasMedium s223:Fluid-Water .
x:pump-out a s223:OutletConnectionPoint ; rdfs:label "Pump Out" ; s223:hasMedium s223:Fluid-Water .
x:ch-in a s223:InletConnectionPoint ; rdfs:label "Chiller In" ; s223:hasMedium s223:Fluid-Water .
x:ch-out a s223:OutletConnectionPoint ; rdfs:label "Chiller Out" ; s223:hasMedium s223:Fluid-Water .
x:supply a s223:Pipe ; rdfs:label "Pump To Chiller" ; s223:hasMedium s223:Fluid-Water ;
    s223:cnx x:pump-out, x:ch-in .
x:back a s223:Pipe ; rdfs:label "Chiller To Pump" ; s223:hasMedium s223:Fluid-Water ;
    s223:cnx x:ch-out, x:pump-in .
"""


@pytest.fixture(scope="module")
def demo(db_module):
    from plenum.ops.demo import demo as build

    r = build(db_module, commit=True)
    assert not getattr(r, "problems", None)
    return db_module


def _count(conn, table):
    with conn.cursor() as cur:
        cur.execute(f"select count(*) from {table}")  # noqa: S608 - a name in this file
        n = cur.fetchone()[0]
    conn.rollback()
    return n


def _medium(conn, a, b):
    with conn.cursor() as cur:
        cur.execute(
            "select m.local_name from relationship r join entity s on s.id = r.subject_id "
            "join entity o on o.id = r.object_id left join s223_class m on m.iri = r.medium "
            "where s.name = %s and o.name = %s and r.predicate = 'feeds'",
            (a, b),
        )
        row = cur.fetchone()
    conn.rollback()
    return row and row[0]


def test_the_dry_run_says_what_the_file_would_do_and_keeps_nothing(demo):
    before = _count(demo, "entity")
    r = ops.s223_import(demo, B, sample=True, by="test")
    assert r.ok and not r.committed and r.source == "demo-air-system.ttl"
    m = r.summary
    # the dampers, the valve, the coil and the fan are new; the rest is the building's own
    assert m["made"] == {"equipment": 9}
    assert m["matched"] == {"spaces": 8, "zones": 4, "equipment": 5, "points": 30}
    assert (m["ports"], m["connections"], m["junctions"], m["domain_spaces"]) == (54, 13, 1, 8)
    # inside the air handler; the links to the boxes and the zones were there
    assert (m["feeds"], m["feeds_already"]) == (4, 8)
    assert m["loops"] == 4 and m["kept"] > 0 and not m["skipped"]
    assert _count(demo, "entity") == before
    assert _count(demo, "s223_port") == 0 and _count(demo, "s223_import") == 0
    words = "\n".join(ops.import_in_words(r))
    assert "would read into Demo Building" in words and "9 equipment" in words


def test_what_is_not_a_223_model_is_refused(demo, tmp_path):
    assert ops.s223_import(demo, B, raw=b"not turtle {", source="x.ttl").problems
    empty = b"@prefix x: <urn:x#> . x:a x:b x:c ."
    r = ops.s223_import(demo, B, raw=empty, source="x.ttl")
    assert r.problems and not _count(demo, "s223_import")
    assert ops.s223_import(demo, B, file=tmp_path / "none.ttl").problems == [
        f"no file at {tmp_path / 'none.ttl'}"
    ]
    assert ops.s223_import(demo, B).problems == ["no file given"]


def test_the_sample_itself_passes_223s_rules(demo):
    pytest.importorskip("shifty")
    r = ops.s223_import(demo, B, sample=True, by="test", check=True)
    assert r.check["broken"] == 0 and r.check["missing"] == 0, r.check["groups"]


def test_reading_it_in_holds_the_connections_and_fills_what_feeds_what(demo):
    assert _medium(demo, "AHU-1", "VAV-101") is None
    r = ops.s223_import(demo, B, sample=True, by="test", commit=True)
    assert r.ok and r.committed and r.import_id
    assert _count(demo, "s223_port") == 54 and _count(demo, "s223_connection") == 13

    box = ops.s223_connections(demo, "VAV-101")
    by_way = {p["direction"]: p for p in box.points}
    assert by_way["in"]["medium"] == "Fluid-Air"
    assert by_way["in"]["ends"][0]["kind"] == "junction"
    assert {e["kind"] for e in by_way["out"]["ends"]} == {"domain_space"}

    m = {e.name: e for e in ops.mechanical(demo).equipment}
    assert m["AHU-1 Supply Fan"].part_of.name == "AHU-1"
    assert [f.name for f in m["AHU-1 Cooling Coil"].feeds] == ["AHU-1 Supply Fan"]
    # nobody had said what flows from the air handler to the box: the file did
    assert _medium(demo, "AHU-1", "VAV-101") == "Fluid-Air"
    assert _medium(demo, "AHU-1 Chilled Water Valve", "AHU-1 Cooling Coil") == "Fluid-Water"
    # the points are the building's own, now with what they measure
    with demo.cursor() as cur:
        cur.execute("select count(*), count(quantity_kind) from s223_point")
        held, kinds = cur.fetchone()
    demo.rollback()
    assert held == 30 and kinds >= 20

    listed = ops.s223_imports(demo, B).imports
    assert [i.import_id for i in listed] == [r.import_id]
    again = ops.s223_import(demo, B, sample=True, by="test", commit=True)
    assert "already read into Demo Building" in again.problems[0]


def test_the_export_writes_back_every_statement_that_went_in(demo, tmp_path):
    out = tmp_path / "out.ttl"
    ops.export_223(demo, out, building=B, as_read=True)
    source, back = (
        Graph().parse(data=sample_model(), format="turtle"),
        Graph().parse(out, format="turtle"),
    )
    named = [t for t in source if not any(isinstance(x, BNode) for x in t)]
    assert named and [t for t in named if t not in back] == []
    # and under Plenum's own names the same things carry both standards
    own = tmp_path / "own.ttl"
    ops.export_223(demo, own, building=B)
    text = own.read_text()
    assert "urn:plenum-demo:air#" not in text and "s223:Duct" in text


def test_the_building_passes_the_check_with_its_connections(demo):
    pytest.importorskip("shifty")
    k = ops.s223_check(demo, B, by="test", keep=False)
    assert k.broken == 0, k.groups
    # what is left is the electric meter, which the file does not describe
    assert {e["name"] for g in k.groups for e in g["examples"]} == {"Demo Main Electric Meter"}


def test_a_way_back_is_held_as_a_connection_and_makes_no_link(demo):
    r = ops.s223_import(demo, B, raw=LOOP.encode(), source="plant.ttl", by="test", commit=True)
    assert r.ok, r.problems
    m = r.summary
    assert m["made"] == {"equipment": 2} and (m["feeds"], m["loops"]) == (1, 1)
    assert m["kept"] >= 1  # who commissioned the pump: Plenum has no table for that
    eq = {e.name: e for e in ops.mechanical(demo).equipment}
    # one way round only: the loop starts at the plant's source, the chiller
    assert [f.name for f in eq["Chiller 1"].feeds] == ["CHW Pump 1"]
    assert eq["CHW Pump 1"].feeds == []
    assert len(ops.s223_connections(demo, "Chiller 1").points) == 2

    gone = ops.s223_import_remove(demo, r.import_id, by="test", commit=True)
    assert gone.committed and gone.removed["equipment"] == 2
    assert "CHW Pump 1" not in {e.name for e in ops.mechanical(demo).equipment}
    assert _count(demo, "s223_port") == 54  # the other import is untouched


def test_reading_in_over_http_the_command_line_and_the_tools(demo, capsys):
    from plenum.web import build_app, required_role

    app = build_app(TEST_URL)
    c, viewer = signed_in(app), signed_in(app, role="viewer", username="looks")
    assert required_role("POST", "/api/s223/import") == "operator"
    q = {"building": B}
    assert viewer.post("/api/s223/import", params={**q, "sample": True}).status_code == 403
    file = {"file": ("plant.ttl", LOOP.encode())}
    r = c.post("/api/s223/import", params=q, files=file).json()
    assert r["ok"] and not r["committed"] and r["summary"]["made"] == {"equipment": 2}
    listed = viewer.get("/api/s223/imports").json()["imports"]
    assert len(listed) == 1 and listed[0]["source"] == "demo-air-system.ttl"
    iid = listed[0]["import_id"]
    assert viewer.post(f"/api/s223/imports/{iid}/remove").status_code == 403
    dry = c.post(f"/api/s223/imports/{iid}/remove").json()
    assert not dry["committed"] and dry["removed"]["ports"] == 54
    points = viewer.get("/api/s223/connections", params={"equipment": "AHU-1"}).json()["points"]
    assert len(points) == 5

    def run(*argv):
        code = cli.main(["--database-url", TEST_URL, *argv])
        out = capsys.readouterr()
        return code, out.out + out.err

    code, out = run("s223", "imports")
    assert code == 0 and "demo-air-system.ttl" in out
    code, out = run("s223", "connections", "VAV-101")
    assert code == 0 and "inlet" in out and "outlet" in out
    code, out = run("s223", "import", B, "--sample")
    assert code == 1 and "already read into" in out
    code, out = run("s223", "check", "No Such Building", "--no-keep")
    assert code == 1 and "Traceback" not in out

    from plenum.mcp_server import build_server

    names = {t.name for t in build_server(TEST_URL)._tool_manager.list_tools()}
    assert {"s223_import", "s223_imports", "s223_import_remove", "s223_connections"} <= names


def test_taking_an_import_out_takes_out_what_it_made_and_no_more(demo):
    iid = ops.s223_imports(demo, B).imports[0].import_id
    dry = ops.s223_import_remove(demo, iid, by="test")
    assert not dry.committed and _count(demo, "s223_port") == 54
    r = ops.s223_import_remove(demo, iid, by="test", commit=True)
    assert r.committed and r.removed["equipment"] == 9 and r.removed["ports"] == 54
    for table in ("s223_port", "s223_connection", "s223_node", "s223_thing", "s223_link"):
        assert _count(demo, table) == 0, table
    assert _count(demo, "s223_point") == 0 and _count(demo, "s223_import") == 0
    names = {e.name for e in ops.mechanical(demo).equipment}
    assert "AHU-1 Supply Fan" not in names and {"AHU-1", "VAV-101"} <= names
    # the building's own links stay, without the medium the file gave them
    assert _medium(demo, "AHU-1", "VAV-101") is None
    assert _count(demo, "point") == 30
