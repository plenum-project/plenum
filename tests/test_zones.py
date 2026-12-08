"""0.12.0: HVAC zones.

A supply box and its exhaust partner serve the same rooms. Brick says that
with a zone (rec:HVACZone): the supply box feeds it, it feeds the exhaust
box, and it has the rooms as parts — once, so the two sides cannot differ."""

import pytest

from plenum import ops
from plenum.export.brick import export_graph


def _id(result):
    assert result.ok and result.committed, result.problems
    return result.target.id


def _loc(db, name, cls, parent=None):
    return _id(ops.create(db, name, cls, parent, commit=True))


def _eq(db, name, **kw):
    return _id(ops.add_equipment(db, name, commit=True, **kw))


def _links(db):
    with db.cursor() as cur:
        cur.execute(
            "select s.name, r.predicate, o.name from relationship r "
            "join entity s on s.id = r.subject_id join entity o on o.id = r.object_id "
            "order by 1, 2, 3"
        )
        rows = cur.fetchall()
    db.rollback()
    return rows


@pytest.fixture
def m(db):
    """AHU-1 feeds VAV-421 and VAV-422; EAV-421 and EAV-422 feed EF-1. The
    421 pair serves rooms 421 and 421A on floor 4; 422 serves room 422."""
    b = _loc(db, "Building A", "rec:Building")
    f4 = _loc(db, "Floor 4", "rec:Level", b)
    f5 = _loc(db, "Floor 5", "rec:Level", b)
    m = {"db": db, "building": b, "f4": f4, "f5": f5}
    for n in ("421", "421A", "422"):
        m[n] = _loc(db, n, "rec:Room", f4)
    m["521"] = _loc(db, "521", "rec:Room", f5)
    m["ahu"] = _eq(db, "AHU-1", located_in=b)
    m["ef"] = _eq(db, "EF-1", located_in=b)
    for n in ("421", "422"):
        m[f"VAV-{n}"] = _eq(db, f"VAV-{n}", fed_by=m["ahu"], located_in=b)
        m[f"EAV-{n}"] = _eq(db, f"EAV-{n}", located_in=b)
        assert ops.relate(db, m[f"EAV-{n}"], "feeds", m["ef"], commit=True).ok
    for box, room in (("VAV-421", "421"), ("VAV-421", "421A"), ("VAV-422", "422")):
        assert ops.relate(db, m[box], "feeds", m[room], commit=True).ok
    for room, box in (("421", "EAV-421"), ("421A", "EAV-421"), ("422", "EAV-422")):
        assert ops.relate(db, m[room], "feeds", m[box], commit=True).ok
    return m


def test_a_zone_takes_the_pairs_rooms_and_their_own_links_go(m):
    db = m["db"]
    dry = ops.add_zone(db, supply="VAV-421", exhaust="EAV-421")
    assert dry.ok and not dry.committed
    assert ("VAV-421", "feeds", "421") in _links(db)  # a dry run changed nothing

    r = ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True)
    assert r.ok, r.problems
    assert r.after["zone"] == "Zone 421"  # the box's number
    assert r.after["on"] == "Floor 4"  # the floor its rooms share
    assert r.after["rooms"] == ["421", "421A"]
    assert r.after["direct_links_removed"] == 4
    links = _links(db)
    assert ("VAV-421", "feeds", "Zone 421") in links
    assert ("Zone 421", "feeds", "EAV-421") in links
    assert ("Zone 421", "hasPart", "421") in links and ("Zone 421", "hasPart", "421A") in links
    assert not [x for x in links if x[1] == "feeds" and "421" in (x[0], x[2])]
    assert ("VAV-422", "feeds", "422") in links  # the other pair is untouched

    z = ops.mechanical(db, under="Building A").zones
    assert [(x.name, x.located_in.name, x.building.name) for x in z] == [
        ("Zone 421", "Floor 4", "Building A")
    ]
    assert [r.name for r in z[0].supply] == ["VAV-421"]
    assert [r.name for r in z[0].exhaust] == ["EAV-421"]
    assert [r.name for r in z[0].rooms] == ["421", "421A"]


def test_rooms_across_floors_put_the_zone_on_the_building(m):
    db = m["db"]
    assert ops.relate(db, m["VAV-421"], "feeds", m["521"], commit=True).ok
    r = ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True)
    assert r.ok and r.after["on"] == "Building A"


def test_a_zone_follows_its_rooms_to_the_floor_they_share(m):
    db = m["db"]
    zone = _id(ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True))
    where = lambda: ops.mechanical(db).zones[0].located_in.name  # noqa: E731
    assert ops.relate(db, zone, "hasPart", m["521"], commit=True).ok
    assert where() == "Building A"  # rooms on two floors
    assert ops.unrelate(db, zone, "hasPart", m["521"], commit=True).ok
    assert where() == "Floor 4"


def test_a_box_on_a_zone_takes_no_room_of_its_own(m):
    db = m["db"]
    zone = _id(ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True))
    r = ops.relate(db, m["VAV-421"], "feeds", m["422"])
    assert not r.ok and "add 422 to Zone 421" in r.problems[0]
    r = ops.relate(db, m["422"], "feeds", m["EAV-421"])
    assert not r.ok and "Zone 421" in r.problems[0]
    # the room goes on the zone, and comes off it
    assert ops.relate(db, zone, "hasPart", m["422"], commit=True).ok
    assert ("Zone 421", "hasPart", "422") in _links(db)  # stored as Brick's hasPart
    assert ops.unrelate(db, zone, "hasPart", m["422"], commit=True).ok
    # a box has one zone; a box with rooms of its own is not put on a zone by a bare link
    assert not ops.add_zone(db, supply="VAV-421").ok
    r = ops.relate(db, m["VAV-422"], "feeds", zone)
    assert not r.ok and "directly" in r.problems[0]
    # only a zone has rooms as parts
    assert not ops.relate(db, m["f4"], "hasPart", m["422"]).ok


def test_a_room_two_pairs_share_is_in_both_zones(m):
    db = m["db"]
    assert ops.relate(db, m["VAV-422"], "feeds", m["421A"], commit=True).ok
    rows = [
        {"supply": "VAV-421", "exhaust": "EAV-421"},
        {"supply": "VAV-422", "exhaust": "EAV-422"},
    ]
    dry = ops.add_zones(db, rows)
    assert dry.ok and not dry.committed
    assert (dry.zones, dry.rooms, dry.direct_links_removed) == (2, 4, 7)
    assert not ops.mechanical(db).zones
    done = ops.add_zones(db, rows, commit=True)
    assert done.committed
    z = {x["name"]: x for x in ops.zones(db).zones}
    assert z["Zone 421"]["rooms"] == ["421", "421A"]
    assert z["Zone 422"]["rooms"] == ["421A", "422"]
    assert ops.zones(db).unzoned == []


def test_many_zones_are_all_or_none(m):
    db = m["db"]
    rows = [{"supply": "VAV-421", "exhaust": "EAV-421"}, {"supply": "VAV-999"}]
    r = ops.add_zones(db, rows, commit=True)
    assert not r.ok and not r.committed and "VAV-999" in r.problems[0]
    assert not ops.mechanical(db).zones


def test_what_feeds_a_room_goes_through_its_zone(m):
    db = m["db"]
    ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True)
    r = ops.fed_by(db, m["421"])
    assert [[x.name for x in c] for c in r.chains] == [["Zone 421", "VAV-421", "AHU-1"]]
    assert [[x.name for x in c] for c in r.feeds] == [["Zone 421", "EAV-421", "EF-1"]]
    r = ops.fed_by(db, m["VAV-421"])
    assert [[x.name for x in c] for c in r.feeds] == [["Zone 421"]]
    # a room still linked the old way reads as before
    r = ops.fed_by(db, m["422"])
    assert [[x.name for x in c] for c in r.chains] == [["VAV-422", "AHU-1"]]
    assert [[x.name for x in c] for c in r.feeds] == [["EAV-422", "EF-1"]]


def test_removing_a_zone_gives_the_boxes_their_rooms_back(m):
    db = m["db"]
    before = _links(db)
    zone = _id(ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True))
    r = ops.remove_zone(db, zone, commit=True)
    assert r.ok and r.after["direct_links_restored"] == 4
    assert _links(db) == before
    assert not ops.remove_zone(db, m["f4"]).ok  # a floor is not a zone


def test_zones_are_not_in_the_spatial_tree(m):
    db = m["db"]
    ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True)
    tree = ops.tree(db, "Floor 4", depth=1, equipment=False)
    assert sorted(c.name for c in tree.roots[0].children) == ["421", "421A", "422"]
    assert tree.roots[0].child_count == 3


def test_the_zone_is_exported_the_way_brick_has_it(m):
    db = m["db"]
    zone = _id(ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True))
    g = export_graph(db, "urn:t")
    ttl = g.serialize(format="nt")
    brick, rec = "https://brickschema.org/schema/Brick#", "https://w3id.org/rec#"
    z = f"<urn:t/{zone}>"
    assert f"{z} <http://www.w3.org/1999/02/22-rdf-syntax-ns#type> <{rec}HVACZone>" in ttl
    assert f"<urn:t/{m['f4']}> <{brick}hasPart> {z}" in ttl  # a part of its floor
    assert f"{z} <{brick}hasPart> <urn:t/{m['421']}>" in ttl
    assert f"<urn:t/{m['VAV-421']}> <{brick}feeds> {z}" in ttl
    assert f"{z} <{brick}feeds> <urn:t/{m['EAV-421']}>" in ttl
    assert f"<urn:t/{m['f4']}> <{brick}hasPart> <urn:t/{m['421']}>" in ttl  # the room stays put


def test_a_zone_can_own_points_like_any_space(m):
    db = m["db"]
    zone = _id(ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True))
    tree = ops.tree(db, zone, depth=1, equipment=False)  # asked for by id, it is there
    assert tree.roots[0].name == "Zone 421"
