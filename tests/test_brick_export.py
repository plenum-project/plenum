from pathlib import Path

from rdflib import RDF, Namespace, URIRef

from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.loader import load_locations
from plenum.export.brick import (
    BRICK,
    UNIT,
    AttributeRow,
    EntityRow,
    ParentRow,
    build_graph,
    export_graph,
)

EXAMPLE = Path(__file__).parent.parent / "examples" / "locations.csv"
BLDG = Namespace("urn:test:")
REC = Namespace("https://w3id.org/rec#")


def test_build_graph_is_pure():
    g = build_graph(
        "urn:test:",
        entities=[
            EntityRow("b", str(BRICK.Building), "Building 1"),
            EntityRow("f", str(BRICK.Floor), "Level 1"),
        ],
        parents=[ParentRow(child_id="f", parent_id="b")],
        attributes=[
            AttributeRow("f", "area", 1000, "ft2"),
            AttributeRow("f", "department", "x", None),
        ],
    )
    assert (BLDG["b"], RDF.type, BRICK.Building) in g
    assert (BLDG["b"], BRICK.hasPart, BLDG["f"]) in g
    assert (BLDG["f"], BRICK.isPartOf, BLDG["b"]) in g
    area = next(g.objects(BLDG["f"], BRICK.area))
    assert (area, BRICK.hasUnit, UNIT["FT2"]) in g
    # non-Brick attributes are not exported as entity properties
    assert not list(g.triples((BLDG["f"], URIRef(str(BRICK) + "department"), None)))


def test_export_graph_from_database(db):
    load_locations(db, CsvLocationAdapter(EXAMPLE))
    g = export_graph(db, "urn:test:")
    assert len(list(g.subjects(RDF.type, REC.OperatingRoom))) == 2
    assert len(list(g.subjects(RDF.type, REC.Room))) == 1
    assert len(list(g.subjects(RDF.type, REC.Site))) == 1
    assert len(list(g.subjects(RDF.type, REC.Hospital))) == 1
    # Turtle round-trips
    ttl = g.serialize(format="turtle")
    assert "brick:hasPart" in ttl
