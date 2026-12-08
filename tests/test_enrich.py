from pathlib import Path

from plenum.adapters.enrich import EnrichmentLoad, load_attributes
from plenum.adapters.loader import load_locations
from plenum.adapters.mapped_csv import MappedCsvAdapter

EX = Path(__file__).parent.parent / "examples"
MAPS = EX / "mappings"

CURRENT_BY_ID = """
    select ac.value, ac.unit, ac.source_system, ac.source_ref, ac.confidence
    from attribute_current ac
    join identifier i on i.entity_id = ac.entity_id
    where i.source_system = 'archibus' and i.external_id = %s and ac.key = %s
"""


def test_enrichment_adds_provenanced_attributes(ontology_db):
    load_locations(
        ontology_db,
        MappedCsvAdapter(EX / "archibus-buildings-sample.csv", MAPS / "archibus-buildings.toml"),
    )
    load_locations(
        ontology_db,
        MappedCsvAdapter(EX / "archibus-rooms-sample.csv", MAPS / "archibus-rooms.toml"),
    )
    result = load_attributes(
        ontology_db,
        EnrichmentLoad(EX / "ceiling-heights-sample.csv", MAPS / "ceiling-heights.toml"),
    )
    assert result.matched == 4
    assert result.attributes == 4
    assert result.unmatched == ["ceiling-heights-sample.csv:6 1001-01-Z9999"]

    with ontology_db.cursor() as cur:
        cur.execute(CURRENT_BY_ID, ("1001-02-A2001", "height"))
        value, unit, source, ref, conf = cur.fetchone()
        assert (value, unit, source) == (10, "ft", "drawings")
        assert ref == "A-202 Reflected Ceiling Plan Level 2 p.3"
        assert abs(conf - 0.8) < 1e-6
        # the Archibus-sourced area is untouched and still current
        cur.execute(CURRENT_BY_ID, ("1001-02-A2001", "area"))
        assert cur.fetchone()[2] == "archibus"
        # completeness: rooms still missing height
        cur.execute(
            """
            select count(*) from location l
            join entity e on e.id = l.id
            join brick_class b on b.iri = e.brick_class
            where b.curie not in ('rec:Site', 'rec:Building', 'rec:Level')
              and not exists (
                  select 1 from attribute a where a.entity_id = l.id and a.key = 'height')
            """
        )
        assert cur.fetchone()[0] == 15 - 4


def test_higher_confidence_source_wins(ontology_db):
    """A manual entry at confidence 1.0 outranks the drawing takeoff."""
    with ontology_db.cursor() as cur:
        cur.execute(
            """
            insert into attribute
                (entity_id, key, value, unit, source_system, source_ref, confidence)
            select i.entity_id, 'height', '9.5', 'ft', 'manual', 'field measurement', 1.0
            from identifier i
            where i.source_system = 'archibus' and i.external_id = '1001-02-A2001'
            """
        )
        cur.execute(CURRENT_BY_ID, ("1001-02-A2001", "height"))
        value, _, source, _, _ = cur.fetchone()
        assert (value, source) == (9.5, "manual")
    ontology_db.commit()
