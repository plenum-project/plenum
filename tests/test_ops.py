"""The service layer: dry run by default, structured results, counts."""

import json
from pathlib import Path

import pytest

from plenum import ops

EX = Path(__file__).parent.parent / "examples"
MAPS = EX / "mappings"
BUILDINGS = (EX / "archibus-buildings-sample.csv", MAPS / "archibus-buildings.toml")
ROOMS = (EX / "archibus-rooms-sample.csv", MAPS / "archibus-rooms.toml")
HEIGHTS = (EX / "ceiling-heights-sample.csv", MAPS / "ceiling-heights.toml")


def _count(conn, sql):
    with conn.cursor() as cur:
        cur.execute(sql)
        return cur.fetchone()[0]


def test_load_is_dry_run_by_default(db):
    r = ops.load_locations(db, *BUILDINGS)
    assert not r.committed and r.run_id is None
    assert r.created == 9 and r.ok
    assert _count(db, "select count(*) from entity") == 0
    assert _count(db, "select count(*) from load_run") == 0


def test_load_commit_writes_and_reports_population(db):
    r = ops.load_locations(db, *BUILDINGS, commit=True)
    assert r.committed and r.run_id is not None
    assert r.locations.population == 9 and r.locations.gap == 0
    assert _count(db, "select count(*) from entity where kind = 'location'") == 9
    again = ops.load_locations(db, *BUILDINGS, commit=True)
    assert again.created == 0 and again.unchanged == 9


def test_load_attributes_dry_run_and_commit(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    dry = ops.load_attributes(db, *HEIGHTS)
    assert not dry.committed and dry.rows.population > 0
    assert _count(db, "select count(*) from attribute where key = 'height'") == 0
    wet = ops.load_attributes(db, *HEIGHTS, commit=True)
    assert wet.committed and wet.matched == dry.matched
    assert _count(db, "select count(*) from attribute where key = 'height'") == wet.matched


def test_results_are_json(db):
    r = ops.load_locations(db, *BUILDINGS)
    d = json.loads(json.dumps(r.to_dict()))
    assert d["committed"] is False
    assert d["locations"] == {"have": 9, "population": 9, "gap": 0}
    assert isinstance(d["missing"], list)


def test_status_and_tree(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    s = ops.status(db)
    assert {c.curie: c.entities for c in s.by_class}["rec:Site"] == 4
    assert s.migrations_pending == []
    t = ops.tree(db, root="NORTH", depth=3)
    assert len(t.roots) == 1
    site = t.roots[0]
    assert site.curie == "rec:Site" and site.identifiers["archibus"] == "NORTH"
    building = next(b for b in site.children if b.identifiers["archibus"] == "1001")
    level = next(lv for lv in building.children if lv.curie == "rec:Level")
    room = level.children[0]
    assert room.attributes and all(a.source_system for a in room.attributes)
    assert room.child_count == 0
    shallow = ops.tree(db, root="NORTH", depth=0)
    assert shallow.roots[0].children == [] and shallow.roots[0].child_count > 0
    json.dumps(t.to_dict())


def test_export_and_validate_from_db(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    e = ops.export_brick(db)
    assert e.triples > 0 and e.path is None
    import pytest

    pytest.importorskip("brickschema")
    v = ops.validate_brick(db)
    assert v.ok, v.violations


def test_cli_json(db, capsys):
    from plenum.cli import main
    from tests.conftest import TEST_URL

    rc = main(
        [
            "--database-url",
            TEST_URL,
            "--json",
            "load-locations",
            str(BUILDINGS[0]),
            "--mapping",
            str(BUILDINGS[1]),
            "--dry-run",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["committed"] is False and out["created"] == 9


# --- 0.14.4: an attribute load from rows given in the call ----------------

GSF_SPEC = {
    "source": {
        "system": "real-estate",
        "kind": "document",
        "confidence": 0.9,
        "ref": "Buildings list: {Name}",
    },
    "match": {"source": "archibus", "id": "{Code}"},
    "attributes": {
        "gross_area": {"column": "GSF", "unit": "ft²", "type": "number"},
        "year_built": {"column": "Year", "type": "integer"},
    },
}


def _a_building_code(db):
    """An Archibus building code from the sample load (no dash: rooms have two)."""
    with db.cursor() as cur:
        cur.execute(
            "select external_id, entity_id from identifier where source_system = 'archibus' "
            "and external_id not like '%-%' and external_id ~ '^[0-9]+$' order by 1 limit 1"
        )
        code, eid = cur.fetchone()
    db.rollback()
    return code, eid


def test_load_attributes_from_rows_dry_run_then_plan(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    code, eid = _a_building_code(db)
    rows = [
        {"Code": code, "Name": "The Tower", "GSF": "182,800", "Year": 2024},
        {"Code": "no-such-code", "Name": "Nowhere", "GSF": 10, "Year": 1900},
    ]
    dry = ops.load_attributes(db, rows=rows, spec=GSF_SPEC, name="buildings list", by="sam")
    assert not dry.committed and dry.plan and dry.matched == 1 and dry.attributes == 2
    assert dry.unmatched == ["buildings list:2 no-such-code"]
    assert dry.rows.population == 2 and dry.rows.gap == 1
    assert _count(db, "select count(*) from attribute where source_system = 'real-estate'") == 0
    wet = ops.load_attributes(db, plan=dry.plan, commit=True)
    assert wet.committed and wet.matched == 1 and wet.plan is None
    with db.cursor() as cur:
        cur.execute(
            "select key, value, unit, source_ref, confidence from attribute "
            "where entity_id = %s and source_system = 'real-estate' order by key",
            (eid,),
        )
        got = cur.fetchall()
    db.rollback()
    assert [(k, v, u) for k, v, u, _, _ in got] == [
        ("gross_area", 182800.0, "ft²"),
        ("year_built", 2024, None),  # a whole number, not 2024.0 and not "2024"
    ]
    assert {r for _, _, _, r, _ in got} == {"Buildings list: The Tower"}
    assert {float(c) for *_, c in got} == {0.9}
    # a plan is loaded once
    with pytest.raises(ValueError, match="already"):
        ops.load_attributes(db, plan=dry.plan, commit=True)


def test_load_attributes_rows_are_checked(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    row = [{"Code": "x", "GSF": 1, "Year": 2000}]
    bad_system = GSF_SPEC | {"source": {"system": "Real Estate; drop table"}}
    for kwargs, said in [
        ({"rows": row}, "need a spec"),
        ({"rows": row, "spec": bad_system}, "source.system"),
        ({"rows": row, "spec": GSF_SPEC | {"source": {"system": "s", "kind": "x"}}}, "kind"),
        ({"rows": [], "spec": GSF_SPEC}, "no rows"),
        ({"rows": row, "spec": {"source": {"system": "s"}}}, "no match"),
        ({"rows": row, "spec": GSF_SPEC, "file": "a.csv"}, "one of them"),
        ({"plan": "p-nope"}, "no plan"),
        ({}, "one of them"),
    ]:
        with pytest.raises(ValueError, match=said):
            ops.load_attributes(db, **kwargs)
    with pytest.raises(ValueError, match="at most"):
        ops.load_attributes(db, rows=[{"Code": "x"}] * 5001, spec=GSF_SPEC)
    year = [{"Code": _a_building_code(db)[0], "GSF": 1, "Year": "19x5"}]
    with pytest.raises(ValueError):
        ops.load_attributes(db, rows=year, spec=GSF_SPEC)
    assert _count(db, "select count(*) from attribute where source_system = 'real-estate'") == 0
    # an equipment plan is not an attribute plan
    with db.cursor() as cur:
        cur.execute(
            "insert into import_plan (id, kind, payload, created_by, expires_at) "
            "values ('p-equip', 'equipment_table', '{}', 'sam', now() + interval '1 hour')"
        )
    db.commit()
    with pytest.raises(ValueError, match="no plan"):
        ops.load_attributes(db, plan="p-equip", commit=True)
