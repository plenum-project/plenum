from pathlib import Path

from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.loader import load_locations

EXAMPLE = Path(__file__).parent.parent / "examples" / "locations.csv"


def test_csv_adapter_reads_records():
    records = list(CsvLocationAdapter(EXAMPLE).records())
    assert len(records) == 9
    or1 = next(r for r in records if r.external_id == "B1-L2-201")
    assert or1.brick_class == "OperatingRoom"
    assert or1.parent_external_id == "B1-L2"
    assert or1.space_type == "operating_room"
    keys = {a.key: a for a in or1.attributes}
    assert keys["area"].value == 640 and keys["area"].unit == "ft2"
    assert keys["height"].value == 10
    assert keys["department"].value == "Surgery"
    assert or1.source_ref == "locations.csv:8"


def test_load_builds_tree_and_is_rerunnable(db):
    adapter = CsvLocationAdapter(EXAMPLE)
    first = load_locations(db, adapter)
    assert first.created == 9 and first.updated == 0
    assert not first.unresolved_parents and not first.unknown_classes

    second = load_locations(db, adapter)
    assert second.created == 0 and second.unchanged == 9

    with db.cursor() as cur:
        cur.execute("select count(*) from entity")
        assert cur.fetchone()[0] == 9
        # OR 1 -> Level 2 -> Building 1 -> Site
        cur.execute(
            """
            select count(*) from location_ancestor la
            join identifier i on i.entity_id = la.location_id
            where i.external_id = 'B1-L2-201'
            """
        )
        assert cur.fetchone()[0] == 3
        cur.execute(
            """
            select e.name from location_ancestor la
            join entity e on e.id = la.ancestor_id
            join identifier i on i.entity_id = la.location_id
            where i.external_id = 'B1-L2-201' and la.depth = 3
            """
        )
        assert cur.fetchone()[0] == "Example Medical Center"
        cur.execute(
            "select source_ref from attribute a join identifier i on i.entity_id = a.entity_id "
            "where i.external_id = 'B1-L2-201' and a.key = 'area'"
        )
        assert cur.fetchone()[0] == "locations.csv:8"
