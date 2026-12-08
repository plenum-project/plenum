"""Completeness: counts against the whole population, blocking first."""

from pathlib import Path

from plenum import ops

EX = Path(__file__).parent.parent / "examples"
MAPS = EX / "mappings"
BUILDINGS = (EX / "archibus-buildings-sample.csv", MAPS / "archibus-buildings.toml")
ROOMS = (EX / "archibus-rooms-sample.csv", MAPS / "archibus-rooms.toml")
HEIGHTS = (EX / "ceiling-heights-sample.csv", MAPS / "ceiling-heights.toml")


def _by_code(r):
    return {c.code: c for c in r.checks}


def test_spatial_checks_on_the_sample(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    load = ops.load_locations(db, *ROOMS, commit=True)
    # two sample rooms use REC classes the seed lacks (brick-load adds them);
    # the load names them, so the completeness population is honest at 13
    assert len(load.unknown_classes) == 2
    r = ops.completeness(db)
    c = _by_code(r)
    assert c["building_without_site"].count.population == 5
    assert c["building_without_site"].gap == 0
    rooms = c["room_without_level"].count.population
    assert rooms == 13 and c["room_without_level"].gap == 0
    assert c["missing_unresolved"].gap == 0
    # no heights loaded yet: every room is in the gap, and the check says what closes it
    h = c["room_without_height"]
    assert h.count.population == rooms and h.gap == rooms
    assert "load-attributes" in h.closes_by and len(h.samples) == 5
    assert r.passes  # advisory gaps don't block


def test_enrichment_closes_the_height_gap(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    before = _by_code(ops.completeness(db))["room_without_height"].gap
    w = ops.load_attributes(db, *HEIGHTS, commit=True)
    after = _by_code(ops.completeness(db))["room_without_height"].gap
    assert before - after == w.matched


def test_site_scope_and_stage(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    whole = _by_code(ops.completeness(db))["room_without_height"].count.population
    north = ops.completeness(db, site="NORTH", stage="spatial")
    assert north.site_ids and all(c.stage == "spatial" for c in north.checks)
    scoped = _by_code(north)["room_without_height"].count.population
    assert 0 < scoped < whole
    nowhere = ops.completeness(db, site="NO-SUCH-SITE")
    assert nowhere.site_ids == [] and nowhere.checks == []
    blocking = ops.completeness(db, blocking_only=True)
    assert all(c.severity == "blocking" for c in blocking.checks)


def test_missing_is_blocking(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    # a reload that lists one building's rooms minus one flags that room missing
    with db.cursor() as cur:
        cur.execute(
            "update identifier set missing_since = now() where external_id = '1001-02-A2001'"
        )
    db.commit()
    r = ops.completeness(db, blocking_only=True)
    m = _by_code(r)["missing_unresolved"]
    assert m.gap == 1 and not r.passes
    assert r.checks[0].code == "missing_unresolved"  # blocking gaps sort first
