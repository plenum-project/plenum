"""The first proposals: inspect, propose, decide, build, load by name."""

import tomllib
from pathlib import Path

from plenum import ops
from plenum.vocab import spatial as vocab

EX = Path(__file__).parent.parent / "examples"
ROOMS = EX / "archibus-rooms-sample.csv"
BUILDINGS = EX / "archibus-buildings-sample.csv"
ROOMS_MAP = EX / "mappings/archibus-rooms.toml"
BUILDINGS_MAP = EX / "mappings/archibus-buildings.toml"


def _groups(r, kind):
    return [g for g in r.groups if g.kind == kind]


def test_vocabulary():
    assert vocab.guess_role("Room Code") == ("room_code", vocab._ROLE_PATTERNS[6][1])
    assert vocab.guess_role("Bldg Name")[0] == "building_name"
    assert vocab.guess_role("Floor")[0] == "level"
    assert vocab.guess_role("Room Area ft²")[0] == "area"
    assert vocab.guess_role("Revision Comments")[0] == "ignore"
    assert vocab.guess_role("PSA Department Name") is None
    assert vocab.area_unit("Room Area ft²") == "ft2" and vocab.area_unit("Area (m2)") == "m2"
    assert vocab.guess_room_class("OR") == ("rec:OperatingRoom", "vocabulary")
    assert vocab.guess_room_class("Mech Room")[0] == "rec:ClimateControlRoom"
    assert vocab.guess_space_type("CLEAN UTIL") == ("clean_workroom", "vocabulary")
    assert vocab.guess_room_class("GIZMO") is None


def test_inspect_source(db):
    r = ops.inspect_source(ROOMS, db)
    assert r.skip_rows == 2 and r.rows == 15 and r.delimiter == ","
    cols = {c.name: c for c in r.columns}
    assert cols["Room Code"].unique and cols["Room Code"].type == "text"
    assert cols["Room Area ft²"].type == "number"
    assert cols["Department Mgr"].type == "empty"
    assert cols["Room Type"].distinct == 13 and "OR" in cols["Room Type"].samples
    assert [p.name for p in r.presets] == ["archibus-rooms"]
    r2 = ops.inspect_source(BUILDINGS, db)
    assert [p.name for p in r2.presets] == ["archibus-buildings"]


def test_propose_mapping_counts_and_gaps(db):
    r = ops.propose_mapping(db, ROOMS, "draft", "archibus")
    assert r.columns.population == 18 and r.columns.gap == 3
    assert {c.name for c in r.unclassified_columns} == {
        "Division Name",
        "PSA Department Name",
        "Academic or  Clinical",
    }
    assert r.values.population == 13 and r.values.gap == 0
    roles = {
        g.subjects[0]["column"]: g.proposed["role"]
        for g in _groups(r, "column_role")
        if g.count == 1
    }
    assert roles["Room Code"] == "room_code" and roles["Floor Code"] == "level"
    assert roles["Room Category"] == "attribute"  # lost to Room Type on vocabulary hits
    assert _groups(r, "mapping_preset")[0].proposed == {"preset": "archibus-rooms"}
    rt = _groups(r, "room_type")
    assert len(rt) == 13  # one decision per room-type value: class + space type together
    exam = next(g for g in rt if g.subjects[0]["value"] == "EXAM")
    assert exam.proposed == {"class": "rec:TreatmentRoom", "space_type": "exam_room"}
    clean = next(g for g in rt if g.subjects[0]["value"] == "CLEAN UTIL")
    assert clean.proposed == {"class": "rec:Room", "space_type": "clean_workroom"}
    # rerun supersedes, doesn't duplicate
    first_total = sum(g.count for g in r.groups)
    again = ops.propose_mapping(db, ROOMS, "draft", "archibus")
    assert sum(g.count for g in again.groups) == first_total
    assert ops.proposals(db, "draft").total == first_total
    assert ops.proposals(db, "draft", status="superseded").total >= first_total


def test_agent_propose_decide_build_and_load_by_name(db):
    r = ops.propose_mapping(db, ROOMS, "draft", "archibus")
    for c in r.unclassified_columns:
        out = ops.propose(
            db,
            "draft",
            "column_role",
            {"column": c.name},
            {"role": "attribute"},
            evidence={"seen": c.samples},
            confidence=0.99,
        )
        assert out["status"] == "pending"
    pend = ops.proposals(db, "draft")
    agent = [g for g in pend.groups if g.method == "agent"]
    assert len(agent) == 1 and agent[0].count == 3 and agent[0].confidence < 0.95
    # the builder cannot save while anything is pending
    assert ops.build_mapping(db, "draft", "built", "archibus", ROOMS, commit=True).saved is False
    for g in pend.groups:
        if g.kind == "mapping_preset":
            ops.decide(db, "reject", group_key=g.group_key, scope="draft", note="build it")
        elif g.proposed.get("class") == "rec:Reception":
            d = ops.decide(
                db,
                "correct",
                group_key=g.group_key,
                scope="draft",
                value={"class": "rec:Lobby", "space_type": None},
            )
            assert d.decided == 1
        else:
            ops.decide(db, "accept", group_key=g.group_key, scope="draft", by="t")
    assert ops.proposals(db, "draft").total == 0
    b = ops.build_mapping(db, "draft", "built", "archibus", ROOMS, commit=True)
    assert (
        b.saved and b.problems == [] and b.hierarchy == ["rec:Building", "rec:Level", "rec:Room+"]
    )
    m = tomllib.loads(b.toml)
    room = m["level"][2]
    assert room["class"]["map"]["RECEPTION"] == "rec:Lobby"  # the correction
    assert room["attributes"]["area"]["column"] == "Room Area ft²"
    assert room["attributes"]["chargeable_area"]["column"] == "Chargeable Area ft²"
    assert "Cost Center" in m["source"]["ignore"] and m["source"]["skip_rows"] == 2
    assert "built" in [x.name for x in ops.mappings(db).mappings if x.origin == "saved"]
    # loads identically to the hand-written mapping, by name
    ops.load_locations(db, BUILDINGS, BUILDINGS_MAP, commit=True)
    built = ops.load_locations(db, ROOMS, mapping="built")
    hand = ops.load_locations(db, ROOMS, mapping=ROOMS_MAP)
    # one more than the hand-written mapping: the RECEPTION correction to rec:Lobby
    # (a seeded class) made that room loadable where rec:Reception was unknown
    assert built.created == hand.created + 1
    assert built.unknown_classes == [h for h in hand.unknown_classes if "ElevatorShaft" in h]


def test_decisions_teach_aliases(db):
    r = ops.propose_mapping(db, ROOMS, "one", "archibus")
    g = next(g for g in _groups(r, "column_role") if g.proposed == {"role": "room_type"})
    ops.decide(db, "accept", group_key=g.group_key, scope="one")
    g = next(g for g in _groups(r, "room_type") if g.proposed.get("class") == "rec:Reception")
    ops.decide(
        db,
        "correct",
        group_key=g.group_key,
        scope="one",
        value={"class": "rec:Lobby", "space_type": None},
    )
    # a second draft of the same export: the learned answers come back as alias_exact
    r2 = ops.propose_mapping(db, ROOMS, "two", "archibus")
    learned = {g.proposed["class"] for g in _groups(r2, "room_type") if g.method == "alias_exact"}
    assert learned == {"rec:Lobby"}
    assert any(
        g.method == "alias_exact" and g.proposed == {"role": "room_type"}
        for g in _groups(r2, "column_role")
    )
    with db.cursor() as cur:
        cur.execute("select token, canonical, confirmations from alias where kind = 'room_type'")
        rows = cur.fetchall()
    assert rows == [("reception", {"class": "rec:Lobby", "space_type": None}, 1)]


def test_accepted_preset_short_circuits(db):
    r = ops.propose_mapping(db, BUILDINGS, "b", "archibus")
    g = _groups(r, "mapping_preset")[0]
    ops.decide(db, "accept", group_key=g.group_key, scope="b")
    for other in ops.proposals(db, "b").groups:
        ops.decide(db, "accept", group_key=other.group_key, scope="b")
    b = ops.build_mapping(db, "b", "bld", "archibus", BUILDINGS, commit=True)
    assert b.saved and b.toml == BUILDINGS_MAP.read_text(encoding="utf-8")
    assert b.hierarchy[:1] == ["rec:Site"]


def test_vocabulary_lists_real_codes(db):
    v = ops.vocabulary(db)
    assert "room_type" in v.column_roles
    codes = {s["code"] for s in v.space_types}
    assert {"exam_room", "clean_workroom", "operating_room"} <= codes
    assert all(t in codes for t in set(vocab.SPACE_TYPE.values()))  # shipped vocab is valid
    curies = {c["curie"] for c in v.location_classes}
    assert {"rec:Room", "rec:OperatingRoom", "rec:Level"} <= curies


def test_attributes_land_on_the_level_they_vary_at(db, tmp_path):
    # a rooms export carrying the building's address on every row
    f = tmp_path / "rooms.csv"
    f.write_text(
        "Building Code,Building Name,Address,Floor Code,Room Code,Room Type,Dept\n"
        "B1,Main,1 Main St,01,101,OFFICE,HR\n"
        "B1,Main,1 Main St,01,102,OFFICE,IT\n"
        "B1,Main,1 Main St,02,201,STORAGE,IT\n"
        "B2,Annex,2 Side St,01,101,OFFICE,HR\n",
        encoding="utf-8",
    )
    ops.propose_mapping(db, f, "p", "x")
    r = ops.proposals(db, "p")
    for g in r.groups:
        if g.kind == "column_role" and g.subjects[0]["column"] in ("Address", "Dept"):
            ops.decide(db, "correct", group_key=g.group_key, scope="p", value={"role": "attribute"})
        else:
            ops.decide(db, "accept", group_key=g.group_key, scope="p")
    # Address and Dept came back unclassified; propose them as attributes like the agent would
    for col in ("Address", "Dept"):
        ops.propose(db, "p", "column_role", {"column": col}, {"role": "attribute"})
    for g in ops.proposals(db, "p").groups:
        ops.decide(db, "accept", group_key=g.group_key, scope="p")
    b = ops.build_mapping(db, "p", None, "x", f)
    m = tomllib.loads(b.toml)
    building, _level, room = m["level"]
    assert building["attributes"]["address"] == "{Address}"  # constant within a building
    assert "address" not in room.get("attributes", {})
    assert room["attributes"]["dept"] == "{Dept}"  # varies within a building: stays on the room
    assert any("building: 'Address'" in n for n in b.notes)
