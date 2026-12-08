"""Loading a file into one location: a building's floors, a floor's rooms."""

import csv
from pathlib import Path

from plenum import ops

EX = Path(__file__).parent.parent / "examples"
ROOMS = (EX / "archibus-rooms-sample.csv", EX / "mappings" / "archibus-rooms.toml")
BUILDINGS = (EX / "archibus-buildings-sample.csv", EX / "mappings" / "archibus-buildings.toml")


def _names(conn, root, depth=1):
    t = ops.tree(conn, root=root, depth=depth, attributes=False)
    return sorted(c.name for c in t.roots[0].children) if t.roots else None


def test_rooms_export_into_a_hand_made_building_links_and_scopes(db):
    ops.create(db, "Harbor Campus", commit=True)
    ops.create(db, "Lakeside", "rec:Hospital", parent="Harbor Campus", commit=True)
    # the file names two buildings (1001, 2001); Lakeside has no identifier yet
    dry = ops.load_locations(db, *ROOMS, under="Lakeside")
    assert dry.problems and "names 2 locations" in dry.problems[0]
    # tell it which one
    ops.link(db, "Lakeside", "archibus", "1001", commit=True)
    dry = ops.load_locations(db, *ROOMS, under="Lakeside")
    assert not dry.committed and dry.under == "Lakeside"
    assert dry.skipped_other == 4  # building 2001, its floor and its rooms
    assert dry.updated == 1 and not dry.unresolved_parents  # the target itself, matched
    # every row accounted for: loaded, left out, or (the slim test Brick) unclassifiable
    assert dry.created + dry.updated + dry.skipped_other + len(dry.unknown_classes) == 20
    r = ops.load_locations(db, *ROOMS, under="Lakeside", commit=True)
    assert r.committed and r.skipped_other == 4
    assert _names(db, "Lakeside") == ["Level 01", "Level 02"]
    # 2001 was not invented
    with db.cursor() as cur:
        cur.execute("select count(*) from identifier where external_id = '2001'")
        assert cur.fetchone()[0] == 0
    # one building in the tree, named by the operator, class kept
    n = ops.tree(db, root="Lakeside", depth=0).roots[0]
    assert (
        n.name == "Lakeside" and n.curie == "rec:Hospital" and n.identifiers == {"archibus": "1001"}
    )


def test_single_building_file_links_the_target_on_the_way_in(db, tmp_path):
    # a rooms export trimmed to building 1001 only
    rows = list(csv.reader(ROOMS[0].open(encoding="utf-8-sig")))
    out = tmp_path / "rooms-1001.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows[:3] + [r for r in rows[3:] if r[0] == "1001"])
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    r = ops.load_locations(db, out, ROOMS[1], under="Lakeside", commit=True)
    assert r.committed and r.linked == "1001" and r.skipped_other == 0
    assert any("linked Lakeside to archibus 1001" in n for n in r.notes)
    n = ops.tree(db, root="Lakeside", depth=0).roots[0]
    assert n.identifiers == {"archibus": "1001"}
    assert [e.action for e in n.edits] == ["create", "link"] and n.edits[1].edited_by == "load"
    assert _names(db, "Lakeside") == ["Level 01", "Level 02"]


def test_target_linked_to_a_different_code_loads_nothing_from_the_file(db):
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    ops.link(db, "Lakeside", "archibus", "9999", commit=True)
    r = ops.load_locations(db, *ROOMS, under="Lakeside", commit=True)
    assert r.created == 0 and r.skipped_other == 20
    assert _names(db, "Lakeside") == []


def test_floors_only_file_with_no_building_column_goes_under_the_target(db, tmp_path):
    # a file of just floors: floor code, floor name — no building column at all
    out = tmp_path / "floors.csv"
    out.write_text("external_id,name,brick_class\nF1,Level 1,Level\nF2,Level 2,Level\n")
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    r = ops.load_locations(db, out, source="floorplan", under="Lakeside", commit=True)
    assert r.committed and r.created == 2 and r.skipped_other == 0 and r.linked is None
    assert _names(db, "Lakeside") == ["Level 1", "Level 2"]
    # the same file into a level: its own row (F1) is matched, the other floor is left out
    r = ops.load_locations(db, out, source="floorplan", under="Level 1", commit=True)
    assert r.created == 0 and r.unchanged == 1 and r.skipped_other == 1


def test_buildings_export_into_a_site(db):
    ops.create(db, "North Campus", commit=True)
    ops.link(db, "North Campus", "archibus", "NORTH", commit=True)
    r = ops.load_locations(db, *BUILDINGS, under="North Campus", commit=True)
    assert r.committed and r.skipped_other > 0  # the other sites' buildings
    assert _names(db, "North Campus") == ["Example Medical Building", "Example Parking Structure"]


def test_bad_target(db):
    r = ops.load_locations(db, *ROOMS, under="nowhere")
    assert r.problems and "no location matches" in r.problems[0]


def test_quick_load_one_step(db, tmp_path):
    rows = list(csv.reader(ROOMS[0].open(encoding="utf-8-sig")))
    out = tmp_path / "rooms-1001.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows[:3] + [r for r in rows[3:] if r[0] == "1001"])
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    dry = ops.quick_load(db, out, under="Lakeside", source_system="archibus")
    assert dry.kind == "rooms" and dry.rows == 13 and dry.preset == "archibus-rooms"
    assert not dry.committed and dry.load is not None and dry.load.created > 0
    assert dry.pending_groups == 0 and dry.unplaced == []
    assert {c.role for c in dry.columns} >= {"building_code", "level", "room_code", "room_type"}
    assert any("linked Lakeside" in n for n in dry.notes)
    # nothing written by the dry run
    assert ops.tree(db, root="Lakeside", depth=0).roots[0].identifiers == {}
    r = ops.quick_load(db, out, under="Lakeside", source_system="archibus", commit=True)
    assert r.committed and r.mapping == r.scope
    t = ops.tree(db, root="Lakeside", depth=1, attributes=False).roots[0]
    assert t.identifiers == {"archibus": "1001"} and [c.name for c in t.children] == [
        "Level 01",
        "Level 02",
    ]
    # the decisions were recorded, by the load, and the mapping saved under the scope
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from proposal where scope = %s and status = 'accepted' "
            "and decided_by = 'load'",
            (r.scope,),
        )
        assert cur.fetchone()[0] >= 1
        cur.execute("select count(*) from source_mapping where name = %s", (r.scope,))
        assert cur.fetchone()[0] == 1


def test_room_codes_repeat_across_floors_but_are_rooms(db, tmp_path):
    # the operator's own export: room 101 on every floor, headers of its own
    f = tmp_path / "lakeside-rooms.csv"
    f.write_text(
        "Bldg,Floor,Room,Room Name,Division Name\n"
        "2040,01,101,Lobby,Ambulatory\n"
        "2040,01,102,Exam,Admin\n"
        "2040,02,101,Office,Admin\n"
        "2040,02,102,Office,Ambulatory\n",
        encoding="utf-8",
    )
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    r = ops.quick_load(db, f, under="Lakeside", source_system="archibus")
    # not demoted: the code is unique within building and floor, so this is a rooms file
    assert r.kind == "rooms" and r.doubts == [] and r.preset is None
    assert [c.name for c in r.unplaced] == ["Division Name"]
    assert r.load is not None and r.load.created == 2 + 4  # 2 levels, 4 rooms
    # the operator keeps the division as a fact under a key of their choosing
    r = ops.quick_load(
        db,
        f,
        under="Lakeside",
        source_system="archibus",
        scope=r.scope,
        answers={"Division Name": {"role": "attribute", "key": "division"}},
        commit=True,
    )
    assert r.committed and r.unplaced == [] and r.problems == []
    assert any(c.column == "Division Name" and c.role == "attribute" for c in r.columns)
    t = ops.tree(db, root="Lakeside", depth=2).roots[0]
    rooms = {r.name: {a.key: a.value for a in r.attributes} for r in t.children[0].children}
    assert rooms["Lobby"]["division"] == "Ambulatory" and rooms["Exam"]["division"] == "Admin"
    # the answer stands on a rerun: Plenum does not guess at that column again
    again = ops.quick_load(db, f, under="Lakeside", source_system="archibus", scope=r.scope)
    assert again.unplaced == [] and again.doubts == []


def test_a_code_that_repeats_within_a_floor_is_a_doubt_and_the_kind_can_be_forced(db, tmp_path):
    f = tmp_path / "odd.csv"
    f.write_text(
        "Bldg,Floor,Room,Occupant\n3115,01,A,x\n3115,01,A,y\n3115,02,B,z\n",
        encoding="utf-8",
    )
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    r = ops.quick_load(db, f, under="Lakeside", source_system="x")
    assert r.kind == "floors"  # without the room code, floors is what is left
    assert [d.column for d in r.doubts] == ["Room"] and r.doubts[0].role == "room_code"
    assert r.load is None and "not sure" in r.problems[0]
    # the operator says: it is rooms. The doubted column is taken as the room code.
    forced = ops.quick_load(db, f, under="Lakeside", source_system="x", scope=r.scope, kind="rooms")
    assert forced.kind == "rooms" and forced.doubts == [] and forced.missing_role is None
    assert forced.load is not None
    # and a kind nothing in the file supports asks for the column
    g = tmp_path / "floors.csv"
    g.write_text("Bldg,Floor\n3115,01\n3115,02\n", encoding="utf-8")
    need = ops.quick_load(db, g, under="Lakeside", source_system="x", kind="rooms")
    assert need.missing_role == "room_code" and need.load is None
    assert need.all_columns == ["Bldg", "Floor"]
    told = ops.quick_load(
        db,
        g,
        under="Lakeside",
        source_system="x",
        scope=need.scope,
        kind="rooms",
        answers={"Floor": {"role": "room_code"}},
    )
    assert told.missing_role is None and told.kind == "rooms"


def test_preset_fits_an_export_with_fewer_columns(db, tmp_path):
    # the Archibus rooms export with half its columns dropped and one respelled
    rows = list(csv.reader(ROOMS[0].open(encoding="utf-8-sig")))
    header = rows[2]
    keep = [
        i
        for i, h in enumerate(header)
        if h
        in (
            "Building Code",
            "Building Name",
            "Floor Code",
            "Room Code",
            "Room Type",
            "Room Area ft²",
            "Division Name",
        )
    ]
    out = tmp_path / "rooms-slim.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerows(rows[:2])
        for r in rows[2:]:
            if r and r[0] == "1001" or r is header:
                w.writerow([r[i] for i in keep])
    ops.create(db, "Lakeside", "rec:Hospital", commit=True)
    r = ops.quick_load(db, out, under="Lakeside", source_system="archibus")
    assert r.preset == "archibus-rooms" and r.kind == "rooms"
    assert all(p.startswith("unknown brick class") for p in r.problems)  # the slim test Brick
    # only the columns the file carries are reported, and the preset is trimmed to them
    assert {c.column for c in r.columns} <= set(header) and len(r.columns) == len(keep)
    assert r.load is not None and r.load.created > 0
