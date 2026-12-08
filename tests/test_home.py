"""0.17.5: the home page — every building's model and point data side by side."""

from plenum import ops
from tests.conftest import TEST_URL, signed_in
from tests.test_points import ZAT, ZSP, world  # noqa: F401 - the fixture


def test_a_fresh_install_has_nothing_and_says_so(db):
    r = ops.home(db)
    assert r.buildings == [] and r.totals.buildings == 0 and r.totals.points == 0
    assert [a for a in r.attention if a.about == "point data"] == []


def test_a_building_shows_its_model_and_its_point_data(world):  # noqa: F811
    db, cp = world["db"], world["cp"]
    ops.create(db, "Building B", "rec:Building", "Campus", commit=True)
    r = ops.bind_points(
        db,
        world["vav"],
        [{"point": cp["ZN-T"], "brick_class": ZAT}, {"point": cp["ZN-T-SP"], "brick_class": ZSP}],
        by="sam",
        commit=True,
    )
    assert r.ok, r.problems

    h = ops.home(db)
    a = next(b for b in h.buildings if b.name == "Building A")
    b = next(b for b in h.buildings if b.name == "Building B")
    assert (a.spatial, a.mechanical) == (1, 2)  # Room 210; VAV-201 and VAV-202
    assert (a.points, a.bound, a.devices, a.devices_failing) == (2, 2, 1, 0)
    # built, none of it published: said so, and named under what needs a person
    assert a.published == "unpublished" and not a.sampling and a.last_sample_at is None
    assert b.published == "never"  # nothing built: nothing to publish
    assert any("never published" in x.text and x.count == 1 for x in h.attention)
    assert (b.spatial, b.mechanical, b.points, b.devices) == (0, 0, 0, 0)
    t = h.totals
    assert (t.sites, t.buildings, t.points, t.bound) == (1, 2, 2, 2)
    assert t.devices == len(ops.connections(db).connections) >= 1
    # every gap the completeness checks find is on the page, counted the same way
    gaps = {c.description: c.gap for c in ops.completeness(db).checks if c.gap}
    shown = {x.text: x.count for x in h.attention if x.detail and "closes by" in x.detail}
    assert shown == gaps
    # a device nobody has pinged is named as point data to deal with
    assert any(x.about == "point data" and "never checked" in x.text for x in h.attention)


def test_any_signed_in_user_reads_it(world):  # noqa: F811
    from plenum.web import build_app

    viewer = signed_in(build_app(TEST_URL), role="viewer")
    got = viewer.get("/api/home")
    assert got.status_code == 200
    body = got.json()
    assert {"owner", "version", "totals", "buildings", "attention", "nodes"} <= set(body)
    assert [b["name"] for b in body["buildings"]] == ["Building A"]


def test_the_tree_asks_about_hidden_once_per_building_not_once_per_room(world):  # noqa: F811
    """0.17.8: what is in a building is hidden exactly when the building is,
    so the answer is handed down. The tree reads the same as before."""
    db = world["db"]
    level = ops.create(db, "Level 2", "rec:Level", "Building A", commit=True).target.id
    for n in ("220", "221"):
        assert ops.create(db, f"Room {n}", "rec:Room", level, commit=True).ok
    seen = ops.tree(db, root="Building A", depth=2, attributes=False, equipment=False).roots[0]
    lv = next(c for c in seen.children if c.name == "Level 2")
    assert (lv.child_count, lv.hidden, lv.hidden_children) == (2, False, 0)
    assert [(r.name, r.hidden) for r in lv.children] == [("Room 220", False), ("Room 221", False)]
    assert all(r.identifiers == {} and r.aliases == [] for r in lv.children)

    assert ops.set_hidden(db, "Building A", True, by="sam", commit=True).ok
    # asked for by name, a hidden building is given; what is in it stays out of view
    out = ops.tree(db, root="Building A", depth=2, attributes=False, equipment=False).roots[0]
    assert out.hidden and out.children == [] and out.hidden_children == len(seen.children)
    # and with hidden shown, all of it is there, marked hidden
    all_ = ops.tree(db, root="Building A", depth=2, attributes=False, equipment=False, hidden=True)
    lv = next(c for c in all_.roots[0].children if c.name == "Level 2")
    assert lv.hidden and lv.hidden_children == 2 and [r.hidden for r in lv.children] == [True, True]
    # a floor asked for on its own knows it is in a hidden building
    alone = ops.tree(db, root=level, depth=1, attributes=False, equipment=False, hidden=True)
    assert alone.roots[0].hidden and len(alone.roots[0].children) == 2
