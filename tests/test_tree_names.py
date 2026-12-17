"""A tree `root` name that more than one thing shares (0.43.2).

Every building has a "Level 02". Asked for by that name alone, the tree used
to hand back whichever came first, and a reader took the wrong building's
rooms for the right one's. Now it refuses and lists each match with its
building; "Level 02 (Lakeside)" or an id picks one."""

import pytest

from plenum import ops


@pytest.fixture
def two(db):
    ops.create(db, "Harbor Campus", commit=True)
    for b in ("Lakeside", "Hilltop"):
        ops.create(db, b, "rec:Building", parent="Harbor Campus", commit=True)
        ops.create(db, "Level 02", "rec:Level", parent=b, commit=True)
    ops.create(db, "Roof", "rec:Level", parent="Lakeside", commit=True)
    return db


def test_a_shared_name_is_refused_with_each_match_and_its_building(two):
    t = ops.tree(two, root="Level 02", depth=0, attributes=False)
    assert t.roots == []
    assert [(m["name"], m["building"]) for m in t.ambiguous] == [
        ("Level 02", "Hilltop"),
        ("Level 02", "Lakeside"),
    ]
    said = t.refusal("Level 02")
    assert "2 things are named 'Level 02'" in said
    assert "Level 02 (Hilltop)" in said and "Level 02 (Lakeside)" in said


def test_the_name_with_its_building_picks_one(two):
    t = ops.tree(two, root="Level 02 (Lakeside)", depth=0, attributes=False)
    assert len(t.roots) == 1 and not t.ambiguous
    by_id = ops.tree(two, root=t.roots[0].id, depth=0, attributes=False)
    assert [n.id for n in by_id.roots] == [t.roots[0].id]
    # the building's name is matched without regard to case
    assert ops.tree(two, root="Level 02 (hilltop)", depth=0, attributes=False).roots


def test_a_unique_name_is_still_found_and_a_missing_one_says_so(two):
    assert [n.name for n in ops.tree(two, root="Roof", depth=0, attributes=False).roots] == ["Roof"]
    t = ops.tree(two, root="Level 09", depth=0, attributes=False)
    assert not t.roots and not t.ambiguous
    assert t.refusal("Level 09").startswith("no location named 'Level 09'")
    # a building that has no such floor is not a match either
    assert not ops.tree(two, root="Roof (Hilltop)", depth=0, attributes=False).roots
