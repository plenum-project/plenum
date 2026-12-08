"""Re-running a load reports what changed and flags what disappeared."""

import csv
from pathlib import Path

from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.loader import load_locations

EXAMPLE = Path(__file__).parent.parent / "examples" / "locations.csv"


def _variant(tmp_path, drop=(), rename=None, area=None, add=None):
    rows = list(csv.DictReader(EXAMPLE.open(encoding="utf-8-sig")))
    out = []
    for r in rows:
        if r["external_id"] in drop:
            continue
        if rename and r["external_id"] == rename[0]:
            r["name"] = rename[1]
        if area and r["external_id"] == area[0]:
            r["area"] = area[1]
        out.append(r)
    if add:
        out.append({k: "" for k in rows[0]} | add)
    path = tmp_path / "locations.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(out)
    return path


def test_reload_reports_changes_and_flags_missing(db, tmp_path):
    first = load_locations(db, CsvLocationAdapter(EXAMPLE))
    assert (first.created, first.updated, first.missing) == (9, 0, [])
    assert first.run_id is not None

    same = load_locations(db, CsvLocationAdapter(EXAMPLE))
    assert (same.created, same.updated, same.unchanged) == (0, 0, 9)
    assert same.missing == []

    changed = _variant(
        tmp_path,
        drop={"B1-L2-202"},
        rename=("B1-L2-201", "OR 1 (Hybrid)"),
        area=("B1-L1-101", "1900"),
        add={
            "external_id": "B1-L2-203",
            "name": "OR 3",
            "brick_class": "OperatingRoom",
            "parent_external_id": "B1-L2",
            "space_type": "operating_room",
        },
    )
    second = load_locations(db, CsvLocationAdapter(changed))
    assert second.created == 1
    assert second.updated == 2  # rename + area change
    assert second.unchanged == 6
    assert [m.external_id for m in second.missing] == ["B1-L2-202"]
    assert second.missing[0].name == "OR 2"

    with db.cursor() as cur:
        # still there, flagged, not deleted
        cur.execute("select count(*) from entity")
        assert cur.fetchone()[0] == 10
        cur.execute("select missing_since from identifier where external_id = 'B1-L2-202'")
        assert cur.fetchone()[0] is not None
        cur.execute("select count(*) from missing_from_source")
        assert cur.fetchone()[0] == 1
        cur.execute(
            "select created, updated, missing from load_run where id = %s", (second.run_id,)
        )
        assert cur.fetchone() == (1, 2, 1)

    # the room comes back: reinstated, flag cleared
    third = load_locations(db, CsvLocationAdapter(EXAMPLE))
    assert third.reinstated == 1
    assert [m.external_id for m in third.missing] == ["B1-L2-203"]  # the added one is now missing
    with db.cursor() as cur:
        cur.execute("select missing_since from identifier where external_id = 'B1-L2-202'")
        assert cur.fetchone()[0] is None
