"""0.36.0: ASHRAE 223 beside Brick.

The standard's ontology is loaded from its own file (a copy ships inside
Plenum), the model is written with 223's classes on the same things, a
building is checked against 223's rules, and a feeds link can say what flows
along it.
"""

import pytest

from plenum import cli, ops
from plenum.ops import publish_mechanical as pm
from plenum.s223 import load as s223_load
from plenum.s223.export import _object_id, classes_of
from tests.conftest import TEST_URL, signed_in

pytest.importorskip("brickschema")
S = "http://data.ashrae.org/standard223#"


# first in the file: `db` drops the schema the module's sample building is in
def test_migrate_loads_223_so_an_upgrade_needs_no_step(db):
    with db.cursor() as cur:
        cur.execute("select count(*) from s223_release")
        assert cur.fetchone()[0] == 0
    ops.migrate(db)
    with db.cursor() as cur:
        cur.execute("select source, turtle is null from s223_release")
        assert cur.fetchone() == ("packaged", True)


@pytest.fixture(scope="module")
def demo(db_module):
    """The sample building, with the packaged 223 release loaded."""
    from plenum.ops.demo import demo as build

    r = build(db_module, commit=True)
    assert not getattr(r, "problems", None)
    return db_module


def _link(conn):
    """An air handler and one box it feeds, by id."""
    m = ops.mechanical(conn)
    ahu = next(e for e in m.equipment if e.name == "AHU-1")
    return ahu.id, ahu.feeds[0].id


def test_the_packaged_release_loads_itself_once(demo):
    r = ops.s223_release(demo)
    assert r.packaged and r.release.startswith("ASHRAE 223 of ") and "packaged" in r.release
    assert r.classes > 500 and r.by_family["Medium"] > 200 and r.by_family["Equipment"] > 100
    assert r.crosswalk > 40 and r.own == 0
    assert not s223_load.ensure_loaded(demo)  # there already
    with demo.cursor() as cur:
        cur.execute("select label, family from s223_class where local_name = 'Fluid-Air'")
        assert cur.fetchone() == ("Air", "Medium")
        cur.execute("select family from s223_class where local_name = 'AirHandlingUnit'")
        assert cur.fetchone() == ("Equipment",)
        # the shipped table only names 223 classes the release has
        cur.execute("select count(*) from brick_s223 x join s223_class c on c.iri = x.s223_iri")
        assert cur.fetchone()[0] == r.crosswalk
    demo.rollback()


def test_a_file_that_is_not_223_is_refused(demo):
    r = ops.s223_load(demo, raw=b"@prefix a: <urn:a#> . a:b a a:c .", source="x.ttl", by="t")
    assert not r.ok and "not an ASHRAE 223 release" in r.problems[0]
    r = ops.s223_load(demo, raw=b"\xff\xfe", source="x.ttl", by="t", commit=True)
    assert not r.ok and not r.committed
    assert ops.s223_release(demo).packaged


def test_the_brick_class_decides_the_223_class_and_an_owner_can_say_otherwise(demo):
    rows = {r.brick: r for r in ops.s223_crosswalk(demo).rows}
    assert (rows["brick:AHU"].s223, rows["brick:AHU"].via) == ("AirHandlingUnit", None)
    assert (rows["brick:VAV"].s223, rows["brick:VAV"].via) == (
        "TerminalUnit",
        "brick:Terminal_Unit",
    )
    assert rows["rec:Room"].s223 == "PhysicalSpace" and rows["rec:HVACZone"].s223 == "Zone"

    dry = ops.set_s223_class(demo, "brick:VAV", "SingleDuctTerminal", by="t")
    assert dry.ok and not dry.committed and dry.after == "SingleDuctTerminal" and dry.entities == 4
    assert {r.brick: r for r in ops.s223_crosswalk(demo).rows}["brick:VAV"].s223 == "TerminalUnit"

    # a medium, or a class of another kind, is not a class equipment can be
    for wrong in ("Fluid-Air", "PhysicalSpace", "NoSuchClass"):
        assert not ops.set_s223_class(demo, "brick:VAV", wrong, by="t", commit=True).ok

    assert ops.set_s223_class(demo, "brick:VAV", "s223:SingleDuctTerminal", by="t", commit=True).ok
    row = {r.brick: r for r in ops.s223_crosswalk(demo).rows}["brick:VAV"]
    assert (row.s223, row.own, row.via) == ("SingleDuctTerminal", True, None)
    # "this class has no 223 class here" ends the search: it is not written as its parent's
    assert ops.set_s223_class(demo, "brick:VAV", None, by="t", commit=True).after is None
    with demo.cursor() as cur:
        cur.execute("select iri from brick_class where curie = 'brick:VAV'")
        assert classes_of(cur, [cur.fetchone()[0]]) == {}
    demo.rollback()
    back = ops.set_s223_class(demo, "brick:VAV", clear=True, by="t", commit=True)
    assert back.after == "TerminalUnit" and ops.s223_release(demo).own == 0


def test_a_feeds_link_says_what_flows_along_it(demo):
    ahu, box = _link(demo)
    assert [m.id for m in ops.s223_mediums(demo).mediums][:3] == [
        "Fluid-Air",
        "Water-ChilledWater",
        "Water-HotWater",
    ]
    assert [m.id for m in ops.s223_mediums(demo, "steam").mediums] == ["Water-Steam"]

    dry = ops.set_medium(demo, ahu, box, "air", by="t")
    assert dry.ok and not dry.committed and dry.after["feeds"]["medium"] == "Fluid-Air"
    assert not ops.set_medium(demo, ahu, box, "lemonade", by="t", commit=True).ok
    assert not ops.set_medium(demo, box, ahu, "air", by="t", commit=True).ok  # no such link

    assert ops.set_medium(demo, ahu, box, "air", by="t", commit=True).committed
    m = ops.mechanical(demo)
    fed = next(f for f in next(e for e in m.equipment if e.id == ahu).feeds if f.id == box)
    assert (fed.medium, fed.medium_label) == ("Fluid-Air", "Air")
    back = next(e for e in m.equipment if e.id == box).fed_by[0]
    assert back.medium == "Fluid-Air"
    with demo.cursor() as cur:
        cur.execute("select count(*) from operator_edit where action = 'set_medium'")
        assert cur.fetchone()[0] == 1
    demo.rollback()

    again = ops.set_medium(demo, ahu, box, "Fluid-Air", by="t", commit=True)
    assert again.notes == ["no change"]
    assert (
        ops.set_medium(demo, ahu, box, None, by="t", commit=True).after["feeds"]["medium"] is None
    )
    # a part-of link has no medium; a new feeds link may be given one
    assert "only a feeds link" in ops.relate(demo, ahu, "hasPart", box, medium="air").problems[0]
    assert ops.unrelate(demo, ahu, "feeds", box, by="t", commit=True).ok
    made = ops.relate(demo, ahu, "feeds", box, by="t", commit=True, medium="Fluid-Air")
    assert made.committed and made.after["feeds"]["medium"] == "Fluid-Air"


def test_a_release_that_drops_a_medium_in_use_says_so_before_it_is_loaded(demo):
    ahu, box = _link(demo)
    assert ops.set_medium(demo, ahu, box, "Fluid-Air", by="t", commit=True).ok
    from rdflib import URIRef

    g = s223_load.parse_release(s223_load.packaged_bytes(), "packaged")
    g.remove((URIRef(S + "Fluid-Air"), None, None))
    g.remove((None, None, URIRef(S + "Fluid-Air")))
    later = g.serialize(format="turtle").encode("utf-8")

    dry = ops.s223_load(demo, raw=later, source="223p-later.ttl", by="t")
    assert dry.ok and not dry.committed and "Fluid-Air" in dry.summary["removed"]
    assert dry.summary["mediums_in_use_removed"] == [{"medium": "Fluid-Air", "links": 1}]
    assert ops.s223_release(demo).packaged  # nothing was loaded

    done = ops.s223_load(demo, raw=later, source="223p-later.ttl", by="t", commit=True)
    assert done.committed and not done.release.packaged and done.release.loaded_by == "t"
    assert done.release.source == "223p-later.ttl" and "packaged" in done.release.previous
    with demo.cursor() as cur:  # kept, marked: the link still names it
        cur.execute("select removed from s223_class where local_name = 'Fluid-Air'")
        assert cur.fetchone() == (True,)
    demo.rollback()
    assert "Fluid-Air" not in [m.id for m in ops.s223_mediums(demo).mediums]
    assert s223_load.stored_release(demo)[0] == later  # the checks read the file that was loaded
    demo.rollback()

    same = ops.s223_load(demo, raw=later, source="223p-later.ttl", by="t", commit=True)
    assert not same.ok and "already in use" in same.problems[0]
    back = ops.s223_load(demo, by="t", commit=True)  # no file: the packaged copy
    assert back.committed and back.release.packaged and "Fluid-Air" in back.summary["added"]


def test_the_export_says_the_model_in_223_on_the_same_things(demo, tmp_path):
    from rdflib import RDF, Graph, Namespace, URIRef

    s223, brick = Namespace(S), Namespace("https://brickschema.org/schema/Brick#")
    ahu, box = _link(demo)
    r = ops.export_223(demo, tmp_path / "b.ttl")
    assert r.typed > 40 and r.untyped == 0 and r.triples > 200
    g = Graph().parse(tmp_path / "b.ttl", format="turtle")
    a, b = URIRef("urn:plenum:" + ahu), URIRef("urn:plenum:" + box)
    assert (a, RDF.type, s223.AirHandlingUnit) in g and (b, RDF.type, s223.TerminalUnit) in g
    assert (a, s223.connectedTo, b) in g
    assert not list(g.subjects(RDF.type, brick.AHU))  # 223 alone
    # nothing Plenum does not hold is written
    assert not list(g.triples((None, s223.hasConnectionPoint, None)))
    assert not list(g.triples((None, s223.cnx, None)))
    # a number point is a quantifiable property of its equipment, with its unit and where it is read
    points = list(g.objects(a, s223.hasProperty))
    assert points
    # (the sample's points carry Brick classes, so each is the observable or actuatable kind)
    kinds = (
        s223.QuantifiableProperty,
        s223.QuantifiableObservableProperty,
        s223.QuantifiableActuatableProperty,
    )
    assert any((p, RDF.type, k) in g for p in points for k in kinds)
    assert any((p, RDF.type, s223.QuantifiableObservableProperty) in g for p in points)
    qudt = Namespace("http://qudt.org/schema/qudt/")
    assert any(
        str(g.value(p, qudt.hasUnit) or "").startswith("http://qudt.org/vocab/unit/")
        for p in points
    )
    refs = list(g.subjects(RDF.type, s223.BACnetExternalReference))
    bacnet = Namespace("http://data.ashrae.org/bacnet/2020#")
    assert refs and all(
        str(g.value(x, bacnet["object-identifier"])).startswith(("analog-", "binary-", "multi-"))
        for x in refs
    )
    # one building of it
    one = ops.export_223(demo, building=ops.s223_checks(demo).buildings[0].building_id)
    assert 0 < one.typed <= r.typed

    both = ops.export_brick(demo, tmp_path / "both.ttl", s223=True)
    g2 = Graph().parse(tmp_path / "both.ttl", format="turtle")
    assert both.triples > ops.export_brick(demo).triples
    assert (a, RDF.type, brick.AHU) in g2 and (a, RDF.type, s223.AirHandlingUnit) in g2
    assert (a, brick.feeds, b) in g2 and (a, s223.connectedTo, b) in g2


def test_bacnet_object_ids_are_written_the_way_223_writes_them():
    assert _object_id("analogInput,3") == "analog-input,3"
    assert _object_id("multiStateValue:12") == "multi-state-value,12"
    assert _object_id("analog-value,7") == "analog-value,7"
    assert _object_id("40001") is None and _object_id("AHU1/SAT") is None


def test_the_223_check_tells_what_is_wrong_from_what_is_not_recorded(demo):
    pytest.importorskip("shifty")
    building = ops.s223_checks(demo).buildings[0]
    assert building.checked_at is None and not building.ran

    r = ops.s223_check(demo, building.building_id, by="t", keep=False)
    assert r.ran and r.ok and r.broken == 0 and r.untyped == 0
    # 223 requires inlets and outlets Plenum does not hold: said, and not as a fault
    assert r.missing > 0
    said = {g["message"]: g for g in r.groups}
    inlet = next(g for m, g in said.items() if "AirHandlingUnit" in m and "inlet" in m)
    assert inlet["kind"] == "missing" and inlet["examples"][0]["name"] == "AHU-1"
    assert all(g["kind"] == "missing" for g in r.groups if g["severity"] == "violation")
    assert ops.s223_check(demo, building.building_id, run=False).checked_at is None  # not kept

    kept = ops.s223_check(demo, building.building_id, by="t")
    last = ops.s223_checks(demo).buildings[0]
    assert last.checked_at == kept.checked_at and last.checked_by == "t"
    assert (last.missing, last.broken, last.stale) == (kept.missing, 0, False)
    assert last.groups == kept.groups


def test_the_223_check_is_per_building(demo):
    with demo.cursor() as cur:
        cur.execute(
            "select e.id::text from entity e join brick_class b on b.iri = e.brick_class "
            "where b.curie = 'rec:Level' limit 1"
        )
        floor = cur.fetchone()[0]
    demo.rollback()
    with pytest.raises(ValueError, match="not a building"):
        ops.s223_check(demo, floor, by="t")
    demo.rollback()


def test_serves_carries_the_medium_recorded_on_every_link_of_a_chain():
    def n(i, kind="equipment", loops=()):
        return {
            "id": i,
            "name": i,
            "kind": kind,
            "class_label": kind,
            "building_code": "B",
            "loops": [list(x) for x in loops],
            "publish_no": 1,
        }

    shared = [("l1", "hot water")]
    nodes = [n("P", loops=shared), n("A", loops=shared), n("V"), n("Z", "zone"), n("R", "room")]
    edges = [
        {"up": "P", "down": "A", "side": "E", "medium": "chilled water"},
        {"up": "A", "down": "V", "side": "E", "medium": "air"},
        {"up": "V", "down": "Z", "side": "S", "medium": "air"},
        {"up": "Z", "down": "R", "side": "S", "medium": pm.PASSES},  # a zone and its room
    ]
    s = {(r["upstream_id"], r["downstream_id"]): r["medium"] for r in pm.serves(nodes, edges)}
    assert s["P", "A"] == "chilled water"  # what was said wins over the loop they share
    assert s["A", "V"] == s["A", "Z"] == s["A", "R"] == s["V", "R"] == "air"
    assert s["P", "V"] is None and s["P", "R"] is None  # two mediums along the chain: neither
    # one link of a chain with nothing recorded: the chain is not said to carry it
    edges[1]["medium"] = None
    s = {(r["upstream_id"], r["downstream_id"]): r["medium"] for r in pm.serves(nodes, edges)}
    assert s["A", "R"] is None and s["V", "R"] == "air"
    # edges kept before 0.36.0 have no medium at all: the loop rule, as before
    old = [{k: v for k, v in e.items() if k != "medium"} for e in edges]
    s = {(r["upstream_id"], r["downstream_id"]): r["medium"] for r in pm.serves(nodes, old)}
    assert s["P", "A"] == "hot water" and s["A", "V"] is None


def test_223_over_http_and_the_command_line(demo, capsys):
    from plenum.web import build_app, required_role

    app = build_app(TEST_URL)
    c, viewer = signed_in(app), signed_in(app, role="viewer", username="looks")
    state = c.get("/api/s223").json()
    assert state["release"]["packaged"] and state["buildings"][0]["building"]
    assert viewer.get("/api/s223/mediums").json()["mediums"][0]["id"] == "Fluid-Air"
    assert viewer.get("/api/s223/crosswalk", params={"q": "AHU"}).json()["rows"][0]["s223"]

    ahu, box = _link(demo)
    body = {"subject": ahu, "object": box, "medium": "Water-ChilledWater"}
    assert viewer.post("/api/mechanical/medium", json=body).status_code == 403
    assert c.post("/api/mechanical/medium", json=body).json()["committed"]
    assert c.post("/api/mechanical/medium", json={**body, "medium": None}).json()["committed"]
    assert required_role("POST", "/api/s223/release") == "admin"
    assert required_role("POST", "/api/s223/check") == "operator"
    # reading a release file is a dry run; the packaged one is already in use
    r = c.post("/api/s223/release", files={"file": ("x.ttl", b"not turtle {")}).json()
    assert not r["ok"] and not r["committed"]

    def run(*argv):
        code = cli.main(["--database-url", TEST_URL, *argv])
        return code, capsys.readouterr().out

    code, out = run("s223", "release")
    assert code == 0 and "ASHRAE 223 of" in out and "Medium" in out
    code, out = run("s223", "crosswalk", "AHU")
    assert code == 0 and "brick:AHU -> s223:AirHandlingUnit" in out
    code, out = run("mech", "medium", "AHU-1", "VAV-101", "air", "--dry-run")
    assert code == 0 and "Fluid-Air" in out and "dry run" in out
    code, out = run("s223", "mediums", "steam")
    assert code == 0 and "Water-Steam" in out


# last in the file: it leaves a fan in the module's sample building
def test_a_part_that_feeds_outside_its_unit_is_said_on_the_unit(demo):
    """223 does not let a part inside a unit be connected straight to what is outside it."""
    from plenum.s223.export import _outside, export_graph

    inside = {"fan": "ahu", "motor": "fan", "coil": "ahu", "damper": "box"}
    assert _outside("fan", "box", inside) == ("ahu", "box")
    assert _outside("motor", "damper", inside) == ("ahu", "box")
    assert _outside("fan", "coil", inside) == ("fan", "coil")  # both inside the same unit
    assert _outside("motor", "coil", inside) == ("fan", "coil")
    assert _outside("ahu", "fan", inside) is None  # a unit and its own part
    assert _outside("ahu", "box", {}) == ("ahu", "box")

    from plenum.s223.validate import _lettered

    told = (
        "<urn:t:0a-1> should not be fed by <urn:t:0b-2> because <urn:t:0c-3> contains <urn:t:0a-1>."
    )
    assert (
        _lettered(told, "urn:t:", "urn:t:0a-1") == "X should not be fed by Y because Z contains X."
    )

    pytest.importorskip("shifty")
    s223_load.ensure_loaded(demo)
    demo.commit()
    ahu, box = _link(demo)
    fan = ops.add_equipment(
        demo, "Fan In The Unit", "brick:Supply_Fan", part_of=ahu, by="t", commit=True
    )
    assert fan.committed, fan.problems
    fan_id = next(e.id for e in ops.mechanical(demo).equipment if e.name == "Fan In The Unit")
    assert ops.relate(demo, fan_id, "feeds", box, by="t", commit=True).committed
    try:
        g, _ = export_graph(demo, "urn:t:")
        said = {(str(s), str(o)) for s, o in g.subject_objects(s223_load.S223.connectedTo)}
        assert (f"urn:t:{ahu}", f"urn:t:{box}") in said
        assert not any(fan_id in pair[0] or fan_id in pair[1] for pair in said)
        building = ops.s223_checks(demo).buildings[0]
        assert ops.s223_check(demo, building.building_id, by="t", keep=False).broken == 0
    finally:
        ops.unrelate(demo, fan_id, "feeds", box, by="t", commit=True)
