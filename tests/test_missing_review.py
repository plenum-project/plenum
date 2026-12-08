"""0.18.6: a missing flag says which load set it, and a person can answer it.

The case it comes from: a site with several buildings, and a file holding
one new building loaded as the site's building list. Every other building is
flagged "no longer listed", the site's spatial area is held back, and there
was no way to say "they are still there".
"""

from __future__ import annotations

import csv

from plenum import ops
from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.loader import load_locations

COLS = ["external_id", "name", "brick_class", "parent_external_id"]
SITE = ("OAK", "Oakland", "Site", "")
FIRST = [SITE] + [(f"70{i:02d}", f"Building {i}", "Building", "OAK") for i in range(1, 5)]
ONE = [SITE, ("7038", "Parking Structure", "Building", "OAK")]


def _file(tmp_path, name, rows):
    path = tmp_path / name
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(COLS)
        w.writerows(rows)
    return path


def _site(db, tmp_path):
    first = load_locations(db, CsvLocationAdapter(_file(tmp_path, "all.csv", FIRST)))
    db.commit()
    assert first.created == 5 and first.missing == []
    return first


def _gap(db):
    return {c.code: c for c in ops.completeness(db).checks}["missing_unresolved"].count.gap


def test_the_dry_run_says_first_what_a_one_building_file_would_flag(db, tmp_path):
    _site(db, tmp_path)
    dry = ops.load_locations(db, _file(tmp_path, "one.csv", ONE))
    assert not dry.committed and dry.created == 1
    assert [m.external_id for m in dry.flagged] == ["7001", "7002", "7003", "7004"]
    # in words, before every other note: what happens, to which, and what to do instead
    said = dry.notes[0]
    assert said.startswith("4 location(s) already in Plenum are not in this file and will be")
    assert "Building 1, Building 2" in said and "(it lists 2)" in said
    assert "partial=true" in said and "review_missing" in said
    # nothing was written
    assert _gap(db) == 0
    # into the site it reads the same way: a site's row and one building says "one building"
    under = ops.load_locations(db, _file(tmp_path, "one.csv", ONE), under="Oakland")
    assert len(under.flagged) == 4
    # said to be an addition, the same file flags nothing, dry or written
    part = ops.load_locations(db, _file(tmp_path, "one.csv", ONE), partial=True)
    assert part.flagged == [] and part.missing == [] and part.created == 1
    assert not any("no longer listed" in n for n in part.notes)
    done = ops.load_locations(db, _file(tmp_path, "one.csv", ONE), partial=True, commit=True)
    assert done.committed and done.created == 1 and _gap(db) == 0


def test_a_flag_records_its_load_and_the_load_is_undone_as_one(db, tmp_path):
    _site(db, tmp_path)
    run = ops.load_locations(db, _file(tmp_path, "one.csv", ONE), commit=True)
    assert run.committed and len(run.flagged) == 4 and _gap(db) == 4

    listed = ops.missing_locations(db)
    assert listed.total == 4 and listed.runs == {str(run.run_id): 4}
    one = listed.locations[0]
    assert (one.name, one.external_id, one.run, one.run_file, one.under) == (
        "Building 1", "7001", run.run_id, "one.csv", "Oakland",
    )  # fmt: skip

    # it has to be said which flags, and what is said is "still there"
    assert "say which flags" in ops.review_missing(db).problems[0]
    assert "remove_location" in ops.review_missing(db, decision="retire", run=1).problems[0]
    assert ops.review_missing(db, run=run.run_id + 99).problems == ["nothing flagged matches"]

    dry = ops.review_missing(db, run=run.run_id, by="sam", note="one-building file")
    assert dry.ok and not dry.committed and dry.total == 4 and _gap(db) == 4
    done = ops.review_missing(db, run=run.run_id, by="sam", note="one-building file", commit=True)
    assert done.committed and done.total == 4
    assert _gap(db) == 0 and ops.missing_locations(db).total == 0
    with db.cursor() as cur:
        # the buildings are as they were, and the answer is kept
        cur.execute("select count(*) from entity where kind = 'location'")
        assert cur.fetchone()[0] == 6
        cur.execute(
            "select external_id, missing_run, decision, decided_by, note from missing_review "
            "order by external_id"
        )
        rows = cur.fetchall()
    db.rollback()
    assert [r[0] for r in rows] == ["7001", "7002", "7003", "7004"]
    assert set(rows[0][1:]) == {run.run_id, "still_there", "sam", "one-building file"}


def test_chosen_locations_and_a_place_can_be_answered_too(db, tmp_path):
    _site(db, tmp_path)
    ops.load_locations(db, _file(tmp_path, "one.csv", ONE), commit=True)
    ids = [m.id for m in ops.missing_locations(db).locations[:1]]
    assert ops.review_missing(db, ids=ids, commit=True).total == 1 and _gap(db) == 3
    assert ops.review_missing(db, under="Oakland", commit=True).total == 3 and _gap(db) == 0


def test_a_removed_location_has_had_its_review(db, tmp_path):
    _site(db, tmp_path)
    ops.load_locations(db, _file(tmp_path, "one.csv", ONE), commit=True)
    assert _gap(db) == 4
    assert ops.remove(db, "Building 4", by="sam", commit=True).ok
    assert _gap(db) == 3
    assert [m.name for m in ops.missing_locations(db).locations] == [
        "Building 1", "Building 2", "Building 3",
    ]  # fmt: skip


def test_a_later_load_that_lists_it_still_clears_the_flag(db, tmp_path):
    _site(db, tmp_path)
    ops.load_locations(db, _file(tmp_path, "one.csv", ONE), commit=True)
    again = ops.load_locations(db, _file(tmp_path, "all2.csv", FIRST + ONE[1:]), commit=True)
    assert again.reinstated == 4 and again.flagged == []
    with db.cursor() as cur:
        cur.execute("select count(*) from identifier where missing_run is not null")
        assert cur.fetchone()[0] == 0
    db.rollback()
