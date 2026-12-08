from pathlib import Path

from plenum.adapters.loader import load_locations
from plenum.adapters.mapped_csv import MappedCsvAdapter

EX = Path(__file__).parent.parent / "examples"
MAPS = EX / "mappings"
BUILDINGS = (EX / "archibus-buildings-sample.csv", MAPS / "archibus-buildings.toml")
ROOMS = (EX / "archibus-rooms-sample.csv", MAPS / "archibus-rooms.toml")


def test_buildings_mapping():
    records = list(MappedCsvAdapter(*BUILDINGS).records())
    by_id = {r.external_id: r for r in records}
    assert "1000" not in by_id and "LOC REQ" not in by_id  # excluded placeholder row
    assert len(records) == 9  # 2 sites + 2 leasehold sites + 5 buildings
    assert by_id["NORTH"].brick_class == "rec:Site"
    assert by_id["1001"].parent_external_id == "NORTH"
    # a leasehold is its own site, named after the building
    assert by_id["SITE-3001"].brick_class == "rec:Site"
    assert by_id["SITE-3001"].name == "Example Leased Clinic"
    assert by_id["3001"].parent_external_id == "SITE-3001"
    cols = list(MappedCsvAdapter(*BUILDINGS).collections())
    assert len(cols) == 1
    assert cols[0].external_id == "LEASEHOLDS" and cols[0].brick_class == "rec:Portfolio"
    assert cols[0].member_external_ids == ("3001", "3002")
    attrs = {a.key: a for a in by_id["1001"].attributes}
    assert attrs["total_room_area"].value == 163005.74
    assert attrs["postal_code"].value == "90001"


def test_rooms_mapping_synthesizes_hierarchy():
    records = list(MappedCsvAdapter(*ROOMS).records())
    by_id = {r.external_id: r for r in records}
    # 2 buildings + 3 levels + 15 rooms, each emitted once; no site level here
    assert len(records) == 20
    assert by_id["1001"].parent_external_id is None
    assert by_id["1001-02"].brick_class == "rec:Level"
    assert by_id["1001-02"].parent_external_id == "1001"
    or1 = by_id["1001-02-A2001"]
    assert or1.parent_external_id == "1001-02"
    assert or1.brick_class == "rec:OperatingRoom"
    assert or1.space_type == "operating_room"
    attrs = {a.key: a for a in or1.attributes}
    assert attrs["area"].value == 640.0 and attrs["area"].unit == "ft2"
    assert attrs["room_type"].value == "OR"
    assert attrs["department"].value == "SURGERY"
    assert "revision_date" not in attrs  # blank column yields no attribute
    assert or1.source_ref == "archibus-rooms-sample.csv:9"
    assert by_id["1001-02-A2030"].brick_class == "rec:ElevatorShaft"
    assert by_id["1001-02-A2011"].brick_class == "rec:Room"
    assert by_id["1001-02-A2011"].space_type == "soiled_workroom"


def test_buildings_then_rooms_build_one_tree(ontology_db):
    b = load_locations(ontology_db, MappedCsvAdapter(*BUILDINGS))
    assert b.created == 9 and not b.unknown_classes
    assert (b.collections, b.memberships) == (1, 2)
    with ontology_db.cursor() as cur:
        cur.execute(
            """
            select count(*) from relationship r
            join identifier s on s.entity_id = r.subject_id and s.external_id = 'LEASEHOLDS'
            join identifier o on o.entity_id = r.object_id
            where r.predicate = 'rec:includes' and o.external_id in ('3001', '3002')
            """
        )
        assert cur.fetchone()[0] == 2
        cur.execute(
            "select kind from entity e join identifier i on i.entity_id = e.id "
            "where i.external_id = 'LEASEHOLDS'"
        )
        assert cur.fetchone()[0] == "collection"
    r = load_locations(ontology_db, MappedCsvAdapter(*ROOMS))
    assert r.created == 18  # 3 levels + 15 rooms; the 2 buildings already existed
    assert r.unchanged == 2
    # the room load must not flag the building that has no rooms yet, nor the sites
    assert r.missing == []
    with ontology_db.cursor() as cur:
        cur.execute(
            """
            select e.name from location_ancestor la
            join entity e on e.id = la.ancestor_id
            join identifier i on i.entity_id = la.location_id
            where i.external_id = '1001-02-A2001' and la.depth = 3
            """
        )
        assert cur.fetchone()[0] == "NORTH"  # room -> level -> building -> site
        cur.execute(
            "select count(*) from entity e join brick_class b on b.iri = e.brick_class "
            "where b.curie = 'rec:OperatingRoom'"
        )
        assert cur.fetchone()[0] == 2


def test_missing_is_scoped_to_what_the_run_can_see(ontology_db, tmp_path):
    """A building-only export must not flag rooms; a one-building room export
    must not flag other buildings."""
    load_locations(ontology_db, MappedCsvAdapter(*BUILDINGS))
    load_locations(ontology_db, MappedCsvAdapter(*ROOMS))

    again = load_locations(ontology_db, MappedCsvAdapter(*BUILDINGS))
    assert again.missing == []  # rooms are out of scope for a building export

    # room export covering only building 2001: 1001's rooms are out of scope
    rows = (EX / "archibus-rooms-sample.csv").read_text(encoding="utf-8-sig").splitlines()
    only_2001 = "\n".join(rows[:3] + [r for r in rows[3:] if r.startswith("2001,")]) + "\n"
    f = tmp_path / "rooms-2001.csv"
    f.write_text(only_2001, encoding="utf-8")
    partial = load_locations(ontology_db, MappedCsvAdapter(f, MAPS / "archibus-rooms.toml"))
    assert partial.missing == []

    # but drop one of 2001's own rooms and it is flagged
    without = "\n".join(line for line in only_2001.splitlines() if ",S102," not in line) + "\n"
    f.write_text(without, encoding="utf-8")
    dropped = load_locations(ontology_db, MappedCsvAdapter(f, MAPS / "archibus-rooms.toml"))
    assert [m.external_id for m in dropped.missing] == ["2001-01-S102"]
