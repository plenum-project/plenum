"""0.14.6: an equipment and a meter take aliases, as a building does. Large
equipment goes by more than one name; the alias finds it wherever an
equipment is given by name, is returned by the reads, and is published."""

import pytest

from plenum import ops
from plenum.ops import publish as pub
from tests.test_mechanical import _eq, building, chain  # noqa: F401  (fixtures)
from tests.test_publish_mechanical import _go
from tests.test_publish_mechanical import m as published  # noqa: F401  (fixture)
from tests.test_utilities import _meters, world  # noqa: F401  (fixture)


def _one(db, sql, *params):
    with db.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def test_an_equipment_alias_is_added_matched_and_removed(chain):  # noqa: F811
    db = chain["db"]
    dry = ops.add_alias(db, "AHU-1", "Penthouse AHU")
    assert not dry.committed and dry.after == {"aliases": ["Penthouse AHU"]}
    assert ops.equipment_detail(db, "Penthouse AHU").equipment == []

    r = ops.add_alias(db, "AHU-1", "  Penthouse   AHU ", by="sam", commit=True)
    assert r.committed and r.target.id == chain["ahu1"] and r.notes == []
    assert ops.add_alias(db, chain["ahu1"], "AH-1", commit=True).committed  # by its id

    # the reads return it and find by it, in any case
    [full] = ops.equipment_detail(db, "penthouse ahu").to_dict()["equipment"]
    assert full["name"] == "AHU-1" and full["aliases"] == ["Penthouse AHU", "AH-1"]
    found = ops.find_equipment(db, text="penthouse").to_dict()
    assert [(e["name"], e["aliases"]) for e in found["equipment"]] == [
        ("AHU-1", ["Penthouse AHU", "AH-1"])
    ]
    # a line carries aliases only when there are some
    assert "aliases" not in ops.find_equipment(db, text="VAV-201").to_dict()["equipment"][0]
    by_name = {e.name: e for e in ops.mechanical(db).equipment}
    assert by_name["AHU-1"].aliases == ["Penthouse AHU", "AH-1"] and by_name["CH-1"].aliases == []

    # and it is taken wherever an equipment is given by name
    vav = ops.add_equipment(db, "VAV-204", fed_by="Penthouse AHU", commit=True)
    assert vav.ok, vav.problems
    assert "VAV-204" in [f.name for f in by_name_now(db)["AHU-1"].feeds]
    assert ops.fed_by(db, "ah-1").target.id == chain["ahu1"]

    gone = ops.remove_alias(db, "AHU-1", "penthouse ahu", commit=True)
    assert gone.committed and gone.after == {"aliases": ["AH-1"]}
    assert ops.equipment_detail(db, "Penthouse AHU").equipment == []
    assert _one(
        db,
        "select array_agg(action order by id) from operator_edit "
        "where entity_id = %s and action like '%%alias'",
        chain["ahu1"],
    ) == (["add_alias", "add_alias", "remove_alias"],)


def by_name_now(db):
    return {e.name: e for e in ops.mechanical(db).equipment}


def test_what_takes_an_alias_and_what_does_not(chain):  # noqa: F811
    db = chain["db"]
    ops.add_alias(db, "AHU-1", "Penthouse AHU", commit=True)
    again = ops.add_alias(db, "AHU-1", "penthouse ahu", commit=True)
    assert not again.committed and "already has the alias" in again.problems[0]
    assert "is its name already" in ops.add_alias(db, "AHU-1", "ahu-1").problems[0]
    room = ops.add_alias(db, "Room 210", "The corner office", commit=True)
    assert not room.committed
    assert "only a building, an equipment or a meter takes an alias" in room.problems[0]
    assert "no location or equipment matches" in ops.add_alias(db, "nothing", "x").problems[0]
    assert ops.remove_alias(db, "AHU-1", "nope").problems == ["no alias 'nope'"]
    # a building still does
    assert ops.add_alias(db, "Building A", "Bldg A", commit=True).committed


def test_two_in_one_building_may_share_an_alias_and_it_is_said(chain):  # noqa: F811
    db, a = chain["db"], chain["building"]
    _eq(db, "EF-1", located_in=a)
    _eq(db, "EF-2", located_in=chain["Room 210"])  # in a room of the same building
    assert ops.add_alias(db, "EF-1", "the roof fan", commit=True).notes == []
    r = ops.add_alias(db, "EF-2", "The Roof Fan", commit=True)
    assert r.committed  # allowed
    assert r.notes == [
        "'The Roof Fan' is also what EF-1 goes by in Building A: "
        "give the id when you mean one of them"
    ]
    # an alias that is another equipment's name in the building is said too
    assert "Chiller Plant" in ops.add_alias(db, "EF-1", "chiller plant", commit=True).notes[0]
    # the bare name is then refused with both named, never guessed
    with pytest.raises(ValueError, match="matches 2: EF-1 in Building A, EF-2 in Building A"):
        ops.fed_by(db, "the roof fan")
    db.rollback()
    both = ops.equipment_detail(db, "the roof fan").to_dict()["equipment"]
    assert sorted(e["name"] for e in both) == ["EF-1", "EF-2"]


def test_the_same_alias_in_two_buildings_is_ordinary(chain):  # noqa: F811
    db = chain["db"]
    mine = _eq(db, "AHU-9", located_in=chain["building"])
    other = _eq(db, "AHU-9", located_in=chain["other"])  # Building B has an AHU-9 too
    with pytest.raises(ValueError, match="'AHU-9' matches 2"):
        ops.add_alias(db, "AHU-9", "x")
    db.rollback()
    assert ops.add_alias(db, "Building A/AHU-9", "Penthouse AHU", commit=True).target.id == mine
    r = ops.add_alias(db, "Building B/AHU-9", "Penthouse AHU", commit=True)
    assert r.committed and r.target.id == other and r.notes == []
    # given with its building, the alias finds the one meant
    assert ops.fed_by(db, "Building B/penthouse ahu").target.id == other
    under = ops.equipment_detail(db, "Penthouse AHU", under="Building A").to_dict()["equipment"]
    assert [e["building"] for e in under] == ["Building A"]
    assert ops.remove_alias(db, "Building B/Penthouse AHU", "penthouse ahu", commit=True).committed
    assert ops.fed_by(db, "Penthouse AHU").target.id == mine  # one left: the bare alias is enough


def test_a_meter_and_a_custom_item_take_aliases(world):  # noqa: F811
    db = world["db"]
    r = ops.add_alias(db, "EM-MAIN", "Main switchgear meter", commit=True)
    assert r.committed and r.target.id == world["main"]
    _, meters = _meters(db)
    assert meters["EM-MAIN"].aliases == ["Main switchgear meter"] and meters["EM-A"].aliases == []
    assert ops.utilities(db).to_dict()["meters"][0].keys() >= {"aliases"}
    # the alias is taken where a meter is given by name
    link = ops.meter_link(db, "main switchgear meter", "meters", world["a"], commit=True)
    assert link.ok, link.problems
    assert ops.remove_alias(db, world["main"], "Main switchgear meter", commit=True).committed


def test_an_alias_is_published_with_the_equipment_and_marks_the_area_changed(published):  # noqa: F811
    db, t = published["db"], published["store"].tables
    _go(published, "spatial", "Building A")
    _go(published, "mechanical", "Building A")
    state = lambda: next(b for b in pub.publish_status(db).buildings if b.name == "Building A")  # noqa: E731
    assert state().mechanical.status == "current"
    assert ops.add_alias(db, "Building A/AHU-1", "Penthouse AHU", commit=True).committed
    assert (state().mechanical.status, state().spatial.status) == ("changed", "current")
    _go(published, "mechanical", "Building A")
    rows = [x for x in t["lookup"] if x["text_kind"] == "alias"]
    assert [(x["text"], x["text_lower"], x["item_kind"], x["item_name"]) for x in rows] == [
        ("Penthouse AHU", "penthouse ahu", "equipment", "AHU-1")
    ]
    assert state().mechanical.status == "current"


def test_an_equipment_alias_is_in_the_brick_export(chain):  # noqa: F811
    from rdflib import SKOS, Literal

    from plenum.export.brick import export_graph

    db = chain["db"]
    ops.add_alias(db, "AHU-1", "Penthouse AHU", commit=True)
    g = export_graph(db, "https://example.org/site")
    assert (None, SKOS.altLabel, Literal("Penthouse AHU")) in g


def test_the_help_says_how_and_names_the_control():
    from pathlib import Path

    page = (Path(__file__).resolve().parents[1] / "ui/src/Aliases.tsx").read_text()
    for topic in ("mechanical", "utilities"):
        text = ops.help(topic).text
        assert "**Alias**" in text and "Alias" in page
