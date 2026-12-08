"""0.11.7: the model says three things the way Brick says them.

Found by validating a built-out building against the Brick release that was
loaded: what a plant, a loop or a system groups is rec:includes (hasPart is
an equipment and its parts); a point's room is isPointOf, not hasLocation
(tests/test_points.py); and the model is validated against the Brick it was
built from, not the copy packaged with brickschema.
"""

from pathlib import Path

import pytest
from rdflib import RDFS, URIRef

import plenum.db
from plenum import ops

BRICK = "https://brickschema.org/schema/Brick#"
MIGRATION = Path(plenum.db.__file__).parent / "migrations" / "0034_brick_conformance.sql"


def _id(result):
    assert result.ok and result.committed, result.problems
    return result.target.id


def _links(db, subject):
    with db.cursor() as cur:
        cur.execute(
            "select r.predicate, e.name from relationship r join entity e on e.id = r.object_id "
            "where r.subject_id = %s order by e.name",
            (subject,),
        )
        rows = cur.fetchall()
    db.rollback()
    return rows


CLASSES = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.9" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Plant a owl:Class ; rdfs:label "Plant" ; rdfs:subClassOf brick:Equipment .
brick:Chiller_Plant a owl:Class ; rdfs:label "Chiller Plant" ; rdfs:subClassOf brick:Plant .
brick:Chiller a owl:Class ; rdfs:label "Chiller" ; rdfs:subClassOf brick:Equipment .
brick:Boiler a owl:Class ; rdfs:label "Boiler" ; rdfs:subClassOf brick:Equipment .
brick:Pump a owl:Class ; rdfs:label "Pump" ; rdfs:subClassOf brick:Equipment .
brick:AHU a owl:Class ; rdfs:label "AHU" ; rdfs:subClassOf brick:Equipment .
brick:Fan a owl:Class ; rdfs:label "Fan" ; rdfs:subClassOf brick:Equipment .
brick:Supply_Fan a owl:Class ; rdfs:label "Supply Fan" ; rdfs:subClassOf brick:Fan .
brick:Return_Fan a owl:Class ; rdfs:label "Return Fan" ; rdfs:subClassOf brick:Fan .
brick:Collection a owl:Class ; rdfs:label "Collection" .
brick:Loop a owl:Class ; rdfs:label "Loop" ; rdfs:subClassOf brick:Collection .
brick:Chilled_Water_Loop a owl:Class ; rdfs:label "Chilled Water Loop" ;
    rdfs:subClassOf brick:Loop .
brick:System a owl:Class ; rdfs:label "System" ; rdfs:subClassOf brick:Collection .
brick:Chilled_Water_System a owl:Class ; rdfs:label "Chilled Water System" ;
    rdfs:subClassOf brick:System .
"""


@pytest.fixture
def plant_classes(db, tmp_path):
    """The classes these tests build with, loaded as a release file is — Plant
    among them, which the copy packaged with brickschema 0.8.0 predates."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(CLASSES)
    ops.brick_load(db, ttl)
    return db


@pytest.fixture
def built(plant_classes):
    db = plant_classes
    m = {"db": db}
    m["plant"] = _id(ops.add_equipment(db, "Chiller Plant", "brick:Chiller_Plant", commit=True))
    m["ch1"] = _id(ops.add_equipment(db, "CH-1", "brick:Chiller", part_of=m["plant"], commit=True))
    m["ahu"] = _id(ops.add_equipment(db, "AHU-1", "brick:AHU", commit=True))
    m["sf"] = _id(ops.add_equipment(db, "SF-1", "brick:Supply_Fan", part_of=m["ahu"], commit=True))
    m["sys"] = _id(ops.add_collection(db, "CHW System", "brick:Chilled_Water_System", commit=True))
    m["loop"] = _id(
        ops.add_collection(
            db, "Chilled Water Loop", "brick:Chilled_Water_Loop", part_of=m["sys"], commit=True
        )
    )
    return m


def test_grouping_is_includes_and_composition_is_haspart(built):
    db = built["db"]
    # callers say hasPart; what is stored is Brick's word for that subject
    assert ops.relate(db, built["loop"], "hasPart", built["plant"], commit=True).ok
    assert ops.relate(db, built["loop"], "hasPart", built["ahu"], commit=True).ok
    assert _links(db, built["plant"]) == [("rec:includes", "CH-1")]  # a plant groups
    assert _links(db, built["ahu"]) == [("hasPart", "SF-1")]  # an air handler is made of
    assert _links(db, built["sys"]) == [("rec:includes", "Chilled Water Loop")]
    assert _links(db, built["loop"]) == [
        ("rec:includes", "AHU-1"),
        ("rec:includes", "Chiller Plant"),
    ]
    # an equipment put on a loop as it is made
    pump = _id(ops.add_equipment(db, "CHWP-1", "brick:Pump", on=[built["loop"]], commit=True))
    assert ("rec:includes", "CHWP-1") in _links(db, built["loop"])

    # and it reads as it always did: parts, part of, on a loop, a loop's system
    m = ops.mechanical(db)
    eq = {e.name: e for e in m.equipment}
    colls = {c.name: c for c in m.collections}
    assert [p.name for p in eq["Chiller Plant"].parts] == ["CH-1"]
    assert eq["CH-1"].part_of.name == "Chiller Plant"
    assert [p.name for p in eq["AHU-1"].parts] == ["SF-1"]
    assert [x.name for x in eq["AHU-1"].loops] == ["Chilled Water Loop"]
    assert sorted(x.name for x in colls["Chilled Water Loop"].members) == [
        "AHU-1",
        "CHWP-1",
        "Chiller Plant",
    ]
    assert colls["Chilled Water Loop"].part_of.name == "CHW System"
    assert pump


def test_the_rules_hold_whichever_way_it_is_stored(built):
    db = built["db"]
    # a part has one whole, across both words
    again = ops.relate(db, built["plant"], "hasPart", built["ch1"], commit=True)
    assert not again.ok and "already" in again.problems[0]
    other = ops.relate(db, built["ahu"], "hasPart", built["ch1"], commit=True)
    assert not other.ok and "already a part of Chiller Plant" in other.problems[0]
    back = ops.relate(db, built["ch1"], "hasPart", built["plant"], commit=True)
    assert not back.ok and "itself a part of" in back.problems[0]
    # a caller that says Brick's own word is understood
    assert ops.unrelate(db, built["plant"], "rec:includes", built["ch1"], commit=True).ok
    assert _links(db, built["plant"]) == []
    assert ops.relate(db, built["plant"], "rec:includes", built["ch1"], commit=True).ok
    assert ops.unrelate(db, built["plant"], "hasPart", built["ch1"], commit=True).ok
    assert _links(db, built["plant"]) == []


def test_a_class_change_restates_the_parts(built):
    db = built["db"]
    # made as plain equipment with a part, then said to be a plant — and back
    eq = _id(ops.add_equipment(db, "Boiler Plant", "brick:Equipment", commit=True))
    _id(ops.add_equipment(db, "B-1", "brick:Boiler", part_of=eq, commit=True))
    assert _links(db, eq) == [("hasPart", "B-1")]
    assert ops.set_equipment(db, eq, brick_class="brick:Plant", commit=True).ok
    assert _links(db, eq) == [("rec:includes", "B-1")]
    assert ops.set_equipment(db, eq, brick_class="brick:Equipment", commit=True).ok
    assert _links(db, eq) == [("hasPart", "B-1")]


def test_a_table_builds_the_same_way(built):
    db = built["db"]
    rows = [
        {
            "name": "CH-2",
            "type": "brick:Chiller",
            "part_of": "Chiller Plant",
            "on": "Chilled Water Loop",
        },
        {"name": "RF-1", "type": "brick:Return_Fan", "part_of": "AHU-1"},
    ]
    r = ops.import_equipment(db, rows=rows, commit=True)
    assert r.ok and r.committed, r.problems
    assert ("rec:includes", "CH-2") in _links(db, built["plant"])
    assert ("rec:includes", "CH-2") in _links(db, built["loop"])
    assert ("hasPart", "RF-1") in _links(db, built["ahu"])
    # sent again: nothing new, whichever word the link is stored under
    again = ops.import_equipment(db, rows=rows, commit=True)
    assert again.ok
    assert [n for _, n in _links(db, built["plant"])].count("CH-2") == 1


def test_the_migration_restates_what_was_built_before(built):
    db = built["db"]
    assert ops.relate(db, built["loop"], "hasPart", built["ahu"], commit=True).ok
    with db.cursor() as cur:  # as 0.11.6 stored it
        cur.execute(
            "update relationship set predicate = 'hasPart' where predicate = 'rec:includes'"
        )
    db.commit()
    assert _links(db, built["plant"]) == [("hasPart", "CH-1")]
    with db.cursor() as cur:
        cur.execute(MIGRATION.read_text())
    db.commit()
    assert _links(db, built["plant"]) == [("rec:includes", "CH-1")]
    assert _links(db, built["loop"]) == [("rec:includes", "AHU-1")]
    assert _links(db, built["sys"]) == [("rec:includes", "Chilled Water Loop")]
    assert _links(db, built["ahu"]) == [("hasPart", "SF-1")]  # untouched


def test_exported_the_way_brick_says_it(built):
    from plenum.export.brick import BRICK as B
    from plenum.export.brick import REC, export_graph

    g = export_graph(built["db"], "urn:t:")

    def said(s, p, o):
        return (URIRef("urn:t:" + built[s]), p, URIRef("urn:t:" + built[o])) in g

    assert said("plant", REC.includes, "ch1") and not said("plant", B.hasPart, "ch1")
    assert said("sys", REC.includes, "loop") and not said("sys", B.hasPart, "loop")
    assert said("ahu", B.hasPart, "sf")


# --- validated against the Brick that is loaded --------------------------------

RELEASE = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.9" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Plant a owl:Class ; rdfs:subClassOf brick:Equipment ; rdfs:label "Plant" .
"""


def test_the_release_that_was_loaded_is_the_one_validated_against(db, tmp_path):
    pytest.importorskip("brickschema")
    from plenum.brick.load import stored_release

    assert stored_release(db) is None
    db.rollback()
    assert ops.validate_brick(db).brick == "the copy packaged with brickschema"

    file = tmp_path / "Brick.ttl"
    file.write_text(RELEASE)
    assert ops.brick_load(db, file).brick_version == "1.5.9"
    graph, label = stored_release(db)
    db.rollback()
    assert label.startswith("Brick 1.5.9 (Brick.ttl, loaded ")
    assert graph.value(URIRef(BRICK + "Plant"), RDFS.label) is not None
    with db.cursor() as cur:
        cur.execute("select source, length(sha256), version from brick_release")
        assert cur.fetchall() == [("Brick.ttl", 64, "1.5.9")]  # the name, never the path
    db.rollback()
    v = ops.validate_brick(db)
    assert v.brick == label and v.ok

    # loading the packaged copy again makes that the one in use
    ops.brick_load(db)
    assert stored_release(db) is None
    db.rollback()


def test_findings_are_counted_by_what_brick_said(db, monkeypatch):
    pytest.importorskip("brickschema")
    from plenum.brick import validate

    def fake(model, base, ontology=None):
        def block(n):
            return (
                "Constraint Violation in X\n  Severity: sh:Violation\n"
                f"  Focus Node: <urn:plenum:{n}>\n"
                f"  Message: Value <urn:plenum:{n}> does not conform"
            )

        return validate.ValidationResult(
            conforms=False,
            violations=[block("a"), block("b")],
            warnings=["  Severity: sh:Warning\n  Message: Loops should use rec:includes"],
        )

    monkeypatch.setattr(validate, "validate_graph", fake)
    v = ops.validate_brick(db)
    assert not v.ok
    assert v.summary == {
        "Value <a node> does not conform": 2,
        "Loops should use rec:includes": 1,
    }
