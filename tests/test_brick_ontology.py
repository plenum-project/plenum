"""Loading the Brick release and SHACL-validating the export.

These need `brickschema` (the `brick` extra) and a database.
"""

from pathlib import Path

import pytest

from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.loader import load_locations
from plenum.export.brick import export_graph

brickschema = pytest.importorskip("brickschema")

EXAMPLE = Path(__file__).parent.parent / "examples" / "locations.csv"
BASE = "urn:test:"


def test_brick_load_populates_classes(ontology_db):
    with ontology_db.cursor() as cur:
        cur.execute("select brick_version from brick_class where curie = 'brick:AHU'")
        assert cur.fetchone()[0].startswith("1.")
        cur.execute("select kind, deprecated from brick_class where curie = 'brick:AHU'")
        assert cur.fetchone() == ("Equipment", False)
        cur.execute(
            "select kind, deprecated, replaced_by from brick_class where curie = 'brick:Room'"
        )
        assert cur.fetchone() == ("Location", True, "https://w3id.org/rec#Room")
        cur.execute("select kind from brick_class where curie = 'rec:OperatingRoom'")
        assert cur.fetchone()[0] == "Location"
        cur.execute("select kind from brick_class where curie = 'rec:Reception'")  # rdfs:Class
        assert cur.fetchone()[0] == "Location"
        cur.execute(
            "select kind from brick_class where curie = 'brick:Zone_Air_Temperature_Sensor'"
        )
        assert cur.fetchone()[0] == "Point"
        # multiple inheritance survives the load
        cur.execute(
            "select count(*) from brick_subclass where class_iri = "
            "'https://brickschema.org/schema/Brick#Building_Gas_Meter'"
        )
        assert cur.fetchone()[0] == 2


def test_brick_load_is_rerunnable(ontology_db):
    from plenum.brick.load import load_ontology

    first = load_ontology(ontology_db)
    second = load_ontology(ontology_db)
    assert (first.classes, first.subclass_edges) == (second.classes, second.subclass_edges)


def test_example_export_validates(ontology_db):
    from plenum.brick.validate import validate_graph

    load_locations(ontology_db, CsvLocationAdapter(EXAMPLE))
    graph = export_graph(ontology_db, BASE)
    result = validate_graph(graph, BASE)
    assert result.violations == []
    assert result.warnings == []  # no deprecated classes in the example
