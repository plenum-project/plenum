"""Mechanical: equipment built top-down, and what feeds what.

The shapes come from the operator's description (decisions 2026-11-09): a
plant with its parts, feeding air handlers, feeding VAVs, feeding rooms —
where a VAV may feed several rooms, a room may have several VAVs, and an
air handler fed by two plants is still one air handler."""

import pytest

from plenum import ops


def _id(result):
    assert result.ok, result.problems
    assert result.committed
    return result.target.id


def _loc(db, name, cls, parent=None):
    return _id(ops.create(db, name, cls, parent, commit=True))


def _eq(db, name, **kw):
    return _id(ops.add_equipment(db, name, commit=True, **kw))


@pytest.fixture
def building(db):
    """Two buildings; the first has a floor with three rooms."""
    site = _loc(db, "Campus", "rec:Site")
    b = _loc(db, "Building A", "rec:Building", site)
    floor = _loc(db, "Floor 2", "rec:Level", b)
    rooms = {n: _loc(db, n, "rec:Room", floor) for n in ("Room 210", "Room 212", "Room 220")}
    other = _loc(db, "Building B", "rec:Building", site)
    return {"db": db, "site": site, "building": b, "floor": floor, "other": other, **rooms}


@pytest.fixture
def chain(building):
    """Chiller plant (two parts) and boiler plant feed AHU-1; AHU-1 feeds
    three VAVs; the VAVs feed rooms one-to-one, one-to-many and many-to-one."""
    db, b = building["db"], building["building"]
    m = dict(building)
    m["chp"] = _eq(db, "Chiller Plant", located_in=b)
    m["ch1"] = _eq(db, "CH-1", part_of=m["chp"])
    m["chwp1"] = _eq(db, "CHWP-1", part_of=m["chp"])
    m["blr"] = _eq(db, "Boiler Plant", located_in=b)
    m["ahu1"] = _eq(db, "AHU-1", fed_by=m["chp"])
    assert ops.relate(db, m["blr"], "feeds", m["ahu1"], commit=True).ok
    for n in ("VAV-201", "VAV-202", "VAV-203"):
        m[n] = _eq(db, n, fed_by=m["ahu1"])
    links = [
        ("VAV-201", "Room 210"),  # one VAV, two rooms
        ("VAV-201", "Room 212"),
        ("VAV-202", "Room 220"),  # one room, two VAVs
        ("VAV-203", "Room 220"),
    ]
    for vav, room in links:
        assert ops.relate(db, m[vav], "feeds", m[room], commit=True).ok
    return m


def _by_name(db, under=None):
    r = ops.mechanical(db, under=under)
    return r, {e.name: e for e in r.equipment}


def _names(refs):
    return [r.name for r in refs]


def test_top_down_tree_from_the_plants(chain):
    r, eq = _by_name(chain["db"])
    # the tree starts at what nothing feeds and nothing contains
    assert [eq_.name for eq_ in r.equipment if eq_.id in r.roots] == [
        "Boiler Plant",
        "Chiller Plant",
    ]
    assert _names(eq["Chiller Plant"].parts) == ["CH-1", "CHWP-1"]
    assert eq["CH-1"].part_of.name == "Chiller Plant"
    assert _names(eq["Chiller Plant"].feeds) == ["AHU-1"]
    assert _names(eq["AHU-1"].feeds) == ["VAV-201", "VAV-202", "VAV-203"]


def test_an_air_handler_fed_by_two_plants_is_one_air_handler(chain):
    r, eq = _by_name(chain["db"])
    assert _names(eq["AHU-1"].fed_by) == ["Boiler Plant", "Chiller Plant"]
    assert sum(1 for e in r.equipment if e.name == "AHU-1") == 1
    assert _names(eq["Boiler Plant"].feeds) == _names(eq["Chiller Plant"].feeds) == ["AHU-1"]


def test_vav_to_room_is_many_to_many(chain):
    _, eq = _by_name(chain["db"])
    assert _names(eq["VAV-201"].feeds) == ["Room 210", "Room 212"]
    assert [f.kind for f in eq["VAV-201"].feeds] == ["location", "location"]
    assert _names(eq["VAV-202"].feeds) == _names(eq["VAV-203"].feeds) == ["Room 220"]
    up = ops.fed_by(chain["db"], chain["Room 220"])
    assert sorted(_names(c) for c in up.chains) == [
        ["VAV-202", "AHU-1", "Boiler Plant"],
        ["VAV-202", "AHU-1", "Chiller Plant"],
        ["VAV-203", "AHU-1", "Boiler Plant"],
        ["VAV-203", "AHU-1", "Chiller Plant"],
    ]


def test_fed_by_of_an_equipment_and_of_a_room_nothing_feeds(chain):
    up = ops.fed_by(chain["db"], chain["VAV-201"])
    assert sorted(_names(c) for c in up.chains) == [
        ["AHU-1", "Boiler Plant"],
        ["AHU-1", "Chiller Plant"],
    ]
    assert ops.fed_by(chain["db"], chain["floor"]).chains == []


def test_where_an_equipment_is_is_never_guessed(chain):
    _, eq = _by_name(chain["db"])
    assert eq["Chiller Plant"].located_in.name == "Building A"  # said when it was added
    # fed by a plant in a building says nothing about where the box hangs
    assert eq["CH-1"].located_in is None and eq["VAV-201"].located_in is None


def test_located_in_is_not_what_it_feeds(chain):
    db = chain["db"]
    r = ops.set_equipment(db, chain["VAV-201"], located_in=chain["floor"], commit=True)
    assert r.ok and r.before == {"located_in": None} and r.after == {"located_in": "Floor 2"}
    _, eq = _by_name(db)
    assert eq["VAV-201"].located_in.name == "Floor 2"
    assert _names(eq["VAV-201"].feeds) == ["Room 210", "Room 212"]  # untouched
    r = ops.set_equipment(db, chain["VAV-201"], clear_location=True, commit=True)
    assert r.ok
    assert _by_name(db)[1]["VAV-201"].located_in is None


def test_scope_keeps_the_whole_chain_and_leaves_other_buildings_out(chain):
    db = chain["db"]
    _eq(db, "AHU-9", located_in=chain["other"])
    everything, _ = _by_name(db)
    assert "AHU-9" in {e.name for e in everything.equipment}
    scoped, eq = _by_name(db, under=chain["building"])
    assert scoped.scope.name == "Building A"
    assert "AHU-9" not in eq
    assert {"Chiller Plant", "CH-1", "AHU-1", "VAV-203"} <= set(eq)
    # a plant in another building that feeds this one comes with the chain
    central = _eq(db, "Central Plant", located_in=chain["other"])
    assert ops.relate(db, central, "feeds", chain["ahu1"], commit=True).ok
    assert "Central Plant" in _by_name(db, under=chain["building"])[1]


def test_links_that_make_no_sense_are_refused(chain):
    db = chain["db"]

    def problem(r):
        assert not r.ok and not r.committed
        return r.problems[0]

    assert "itself" in problem(ops.relate(db, chain["ahu1"], "feeds", chain["ahu1"], commit=True))
    assert "already feeds" in problem(
        ops.relate(db, chain["chp"], "feeds", chain["ahu1"], commit=True)
    )
    # a part has one whole
    assert "already a part of Chiller Plant" in problem(
        ops.relate(db, chain["blr"], "hasPart", chain["ch1"], commit=True)
    )
    # and a whole is not a part of its own part
    assert "itself a part" in problem(
        ops.relate(db, chain["ch1"], "hasPart", chain["chp"], commit=True)
    )
    assert "unknown relationship" in problem(
        ops.relate(db, chain["chp"], "isFedBy", chain["ahu1"], commit=True)
    )
    # a space feeds equipment (its exhaust box), never another space
    assert "both spaces" in problem(
        ops.relate(db, chain["Room 210"], "feeds", chain["Room 212"], commit=True)
    )
    # and a space is not a part of anything
    assert "not a part" in problem(
        ops.relate(db, chain["ahu1"], "hasPart", chain["Room 210"], commit=True)
    )


def test_dry_run_changes_nothing(building):
    db = building["db"]
    r = ops.add_equipment(db, "Chiller Plant")
    assert r.ok and not r.committed
    assert ops.mechanical(db).equipment == []


def test_unrelate_removes_the_link_only(chain):
    db = chain["db"]
    r = ops.unrelate(db, chain["VAV-203"], "feeds", chain["Room 220"], commit=True)
    assert r.ok
    _, eq = _by_name(db)
    assert eq["VAV-203"].feeds == [] and "VAV-203" in eq
    assert [_names(c)[0] for c in ops.fed_by(db, chain["Room 220"]).chains] == [
        "VAV-202",
        "VAV-202",
    ]
    again = ops.unrelate(db, chain["VAV-203"], "feeds", chain["Room 220"], commit=True)
    assert not again.ok and "does not feed" in again.problems[0]


def test_removing_an_equipment_takes_its_links_and_leaves_the_rest(chain):
    db = chain["db"]
    assert ops.remove(db, chain["ahu1"], commit=True).ok
    r, eq = _by_name(db)
    assert "AHU-1" not in eq
    assert eq["Chiller Plant"].feeds == [] and eq["VAV-201"].fed_by == []
    # the VAVs lost their source, so they are where the tree starts now
    assert {"VAV-201", "VAV-202", "VAV-203"} <= {e.name for e in r.equipment if e.id in r.roots}
    # removing a plant leaves its parts, as top-level equipment
    assert ops.remove(db, chain["chp"], commit=True).ok
    r, eq = _by_name(db)
    assert eq["CH-1"].part_of is None and eq["CH-1"].id in r.roots


def test_removing_a_room_drops_the_links_to_it(chain):
    db = chain["db"]
    assert ops.remove(db, chain["Room 220"], commit=True).ok
    _, eq = _by_name(db)
    assert eq["VAV-202"].feeds == [] and eq["VAV-203"].feeds == []


def test_a_loop_still_shows(building):
    """Tower feeds chiller feeds tower: nothing is 'first', and both show."""
    db = building["db"]
    ct, ch = _eq(db, "CT-1"), _eq(db, "CH-1")
    assert ops.relate(db, ct, "feeds", ch, commit=True).ok
    assert ops.relate(db, ch, "feeds", ct, commit=True).ok
    r = ops.mechanical(db)
    assert len(r.roots) == 1 and len(r.equipment) == 2
    assert [_names(c) for c in ops.fed_by(db, ch).chains] == [["CT-1"]]


def test_rename_and_edits_are_logged(chain):
    db = chain["db"]
    assert ops.rename(db, chain["ahu1"], "AHU-01", by="sam", commit=True).ok
    assert "AHU-01" in _by_name(db)[1]
    with db.cursor() as cur:
        cur.execute(
            "select action from operator_edit where entity_id = %s order by id", (chain["ahu1"],)
        )
        assert [r[0] for r in cur.fetchall()] == ["create", "rename"]
        cur.execute(
            "select action, after from operator_edit where entity_id = %s and action = 'relate'",
            (chain["VAV-202"],),
        )
        action, after = cur.fetchone()
        assert after["feeds"]["name"] == "Room 220"


def test_only_equipment_classes(building):
    db = building["db"]
    r = ops.add_equipment(db, "Bad", brick_class="rec:Room", commit=True)
    assert not r.ok and "not Equipment" in r.problems[0]
    r = ops.add_equipment(db, "Bad", brick_class="brick:No_Such_Thing", commit=True)
    assert not r.ok and "unknown brick class" in r.problems[0]
    r = ops.add_equipment(db, "  ", commit=True)
    assert not r.ok and "empty" in r.problems[0]


def test_exported_as_brick_feeds_and_has_part(chain):
    """The links leave Plenum as Brick's own relationships."""
    from plenum.export.brick import BRICK, export_graph

    g = export_graph(chain["db"], "urn:t:")

    def has(s, p, o):
        return any(
            str(a).endswith(chain[s]) and str(b).endswith(chain[o]) for a, b in g.subject_objects(p)
        )

    assert has("chp", BRICK.hasPart, "ch1")
    assert has("chp", BRICK.feeds, "ahu1")
    assert has("blr", BRICK.feeds, "ahu1")
    assert has("VAV-201", BRICK.feeds, "Room 212")
    # where it is, apart from what it feeds
    assert has("chp", BRICK.hasLocation, "building")
    assert not has("VAV-201", BRICK.hasLocation, "Room 212")


# --- a space feeds equipment: the exhaust side -------------------------------


def test_a_room_feeds_its_exhaust_box(chain):
    """Supply: AHU -> VAV -> room. Exhaust: room -> exhaust box -> fan. Brick
    lets a Space feed Equipment; the room is in both chains."""
    db = chain["db"]
    eav = _eq(db, "EAV-201")
    ef = _eq(db, "EF-1", fed_by=eav)
    r = ops.relate(db, chain["Room 210"], "feeds", eav, commit=True)
    assert r.ok and r.target.name == "Room 210"
    res, eq = _by_name(db)
    assert [(f.name, f.kind) for f in eq["EAV-201"].fed_by] == [("Room 210", "location")]
    assert _names(eq["EAV-201"].feeds) == ["EF-1"]
    # the exhaust side reads from the fan down: the fan starts the chain and
    # the box it draws from sits under it (0.11.5)
    assert ef in res.roots and eav not in res.roots
    # upstream of the exhaust box is the room, and what feeds the room
    assert sorted(_names(c) for c in ops.fed_by(db, eav).chains) == [
        ["Room 210", "VAV-201", "AHU-1", "Boiler Plant"],
        ["Room 210", "VAV-201", "AHU-1", "Chiller Plant"],
    ]
    # and the room shows both directions
    room = ops.fed_by(db, chain["Room 210"])
    assert {_names(c)[0] for c in room.chains} == {"VAV-201"}
    assert [_names(c) for c in room.feeds] == [["EAV-201", "EF-1"]]
    # found by building through the room that feeds it, though it has no location
    assert "EAV-201" in _by_name(db, under=chain["building"])[1]
    assert ops.unrelate(db, chain["Room 210"], "feeds", eav, commit=True).ok
    assert _by_name(db)[1]["EAV-201"].fed_by == []


def test_exhaust_boxes_sit_under_the_fan_they_feed(chain):
    """The fan is the top of the exhaust side; an AHU's own exhaust fan stays
    its part, with the boxes under it. A box that feeds nothing yet is still a
    root, so it can be found and linked."""
    db = chain["db"]
    ef = _eq(db, "EF-1")
    a = _eq(db, "EAV-210")
    rf = _eq(db, "1-E1", part_of=chain["ahu1"])
    b = _eq(db, "EAV-212")
    loose = _eq(db, "EAV-220")
    assert ops.relate(db, a, "feeds", ef, commit=True).ok
    assert ops.relate(db, b, "feeds", rf, commit=True).ok
    for room, box in (("Room 210", a), ("Room 212", b), ("Room 220", loose)):
        assert ops.relate(db, chain[room], "feeds", box, commit=True).ok
    res, eq = _by_name(db)
    assert ef in res.roots and loose in res.roots
    assert a not in res.roots and b not in res.roots and rf not in res.roots
    # every equipment is still reachable from a root
    assert {e.id for e in res.equipment} <= _reach(res)


def _reach(res):
    by_id = {e.id: e for e in res.equipment}
    seen, stack = set(), list(res.roots)
    while stack:
        x = stack.pop()
        if x in seen or x not in by_id:
            continue
        seen.add(x)
        e = by_id[x]
        stack += [r.id for r in (*e.parts, *e.feeds) if r.kind == "equipment"]
        stack += [
            r.id
            for r in e.fed_by
            if r.kind == "equipment"
            and r.id in by_id
            and any(f.kind == "location" for f in by_id[r.id].fed_by)
        ]
    return seen


def test_downstream_stops_at_the_first_space(chain):
    feeds = ops.fed_by(chain["db"], chain["ahu1"]).feeds
    assert sorted(_names(c) for c in feeds) == [
        ["VAV-201", "Room 210"],
        ["VAV-201", "Room 212"],
        ["VAV-202", "Room 220"],
        ["VAV-203", "Room 220"],
    ]


# --- loops and systems: what an equipment is fed with ------------------------

BRICK_LOOPS = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.0" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Collection a owl:Class ; rdfs:label "Collection" .
brick:Loop a owl:Class ; rdfs:label "Loop" ; rdfs:subClassOf brick:Collection .
brick:Water_Loop a owl:Class ; rdfs:label "Water Loop" ; rdfs:subClassOf brick:Loop .
brick:Chilled_Water_Loop a owl:Class ; rdfs:label "Chilled Water Loop" ;
    rdfs:subClassOf brick:Water_Loop .
brick:Hot_Water_Loop a owl:Class ; rdfs:label "Hot Water Loop" ; rdfs:subClassOf brick:Water_Loop .
brick:Air_Loop a owl:Class ; rdfs:label "Air Loop" ; rdfs:subClassOf brick:Loop .
brick:System a owl:Class ; rdfs:label "System" ; rdfs:subClassOf brick:Collection .
brick:Hot_Water_System a owl:Class ; rdfs:label "Hot Water System" ;
    rdfs:subClassOf brick:System .
brick:Heat_Recovery_Hot_Water_System a owl:Class ;
    rdfs:label "Heat Recovery Hot Water System" ; rdfs:subClassOf brick:Hot_Water_System .
brick:Chilled_Water_System a owl:Class ; rdfs:label "Chilled Water System" ;
    rdfs:subClassOf brick:System .
"""


def _coll(db, name, cls, **kw):
    return _id(ops.add_collection(db, name, cls, commit=True, **kw))


@pytest.fixture
def plant(building, tmp_path):
    """A heat recovery plant, the way the operator described one: it feeds
    air handlers chilled and hot water, reheat boxes hot water only, fan
    coils chilled water only. Two air handlers share one air loop."""
    db, b = building["db"], building["building"]
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK_LOOPS)
    ops.brick_load(db, ttl)
    m = dict(building)
    m["hrhw"] = _coll(db, "Hot water", "brick:Heat_Recovery_Hot_Water_System", located_in=b)
    m["chws"] = _coll(db, "Chilled water", "brick:Chilled_Water_System", located_in=b)
    m["hw"] = _coll(db, "HW loop", "brick:Hot_Water_Loop", part_of=m["hrhw"], located_in=b)
    m["chw"] = _coll(db, "CHW loop", "brick:Chilled_Water_Loop", part_of=m["chws"], located_in=b)
    m["air"] = _coll(db, "Air loop 1", "brick:Air_Loop", located_in=b)
    m["plant"] = _eq(db, "Plant", located_in=b, on=[m["chw"], m["hw"]])
    for n in ("AHU-1", "AHU-2"):  # both into one plenum: one air loop
        m[n] = _eq(db, n, fed_by=m["plant"], on=[m["chw"], m["hw"], m["air"]])
    m["vav"] = _eq(db, "VAV-1", fed_by=m["AHU-1"], on=[m["hw"], m["air"]])
    assert ops.relate(db, m["plant"], "feeds", m["vav"], commit=True).ok  # reheat
    m["fcu"] = _eq(db, "FCU-1", fed_by=m["plant"], on=[m["chw"]])
    return m


def test_loops_say_what_each_equipment_is_fed_with(plant):
    res, eq = _by_name(plant["db"])
    assert _names(eq["Plant"].loops) == ["CHW loop", "HW loop"]
    assert _names(eq["AHU-1"].loops) == ["Air loop 1", "CHW loop", "HW loop"]
    assert _names(eq["VAV-1"].loops) == ["Air loop 1", "HW loop"]  # hot water, no chilled
    assert _names(eq["FCU-1"].loops) == ["CHW loop"]  # chilled, no hot
    c = {x.name: x for x in res.collections}
    # two air handlers into a common plenum are on one air loop
    assert _names(c["Air loop 1"].members) == ["AHU-1", "AHU-2", "VAV-1"]
    assert _names(c["CHW loop"].members) == ["AHU-1", "AHU-2", "FCU-1", "Plant"]
    # on a loop is not a part of it: the tree is unchanged
    assert eq["AHU-1"].part_of is None and eq["Plant"].parts == []
    assert [e.name for e in res.equipment if e.id in res.roots] == ["Plant"]


def test_the_kind_of_system_is_said_on_the_system(plant):
    res, _ = _by_name(plant["db"])
    c = {x.name: x for x in res.collections}
    assert c["Hot water"].label == "Heat Recovery Hot Water System" and not c["Hot water"].is_loop
    assert _names(c["Hot water"].loops) == ["HW loop"]
    assert c["HW loop"].is_loop and c["HW loop"].part_of.name == "Hot water"
    assert c["Air loop 1"].part_of is None  # a loop need not have a system yet
    assert [x.name for x in res.collections] == [  # systems first, then loops
        "Chilled water",
        "Hot water",
        "Air loop 1",
        "CHW loop",
        "HW loop",
    ]


def test_putting_on_and_taking_off_a_loop(plant):
    db = plant["db"]

    def problem(r):
        assert not r.ok and not r.committed
        return r.problems[0]

    assert ops.relate(db, plant["chw"], "hasPart", plant["vav"], commit=True).ok
    assert "CHW loop" in _names(_by_name(db)[1]["VAV-1"].loops)
    assert "already" in problem(ops.relate(db, plant["chw"], "hasPart", plant["vav"], commit=True))
    assert ops.unrelate(db, plant["chw"], "hasPart", plant["vav"], commit=True).ok
    assert _names(_by_name(db)[1]["VAV-1"].loops) == ["Air loop 1", "HW loop"]
    # the wrong way round, and the wrong relationship
    assert "not the other way round" in problem(
        ops.relate(db, plant["vav"], "hasPart", plant["chw"], commit=True)
    )
    assert "does not feed or get fed" in problem(
        ops.relate(db, plant["plant"], "feeds", plant["chw"], commit=True)
    )
    # a loop has one system
    assert "already a part of Hot water" in problem(
        ops.relate(db, plant["chws"], "hasPart", plant["hw"], commit=True)
    )
    assert ops.relate(db, plant["hrhw"], "hasPart", plant["air"], commit=True).ok
    # an equipment's part still has one whole, though it may be on many loops
    pump = _eq(db, "HWP-1", part_of=plant["plant"], on=[plant["hw"]])
    assert "already a part of Plant" in problem(
        ops.relate(db, plant["AHU-1"], "hasPart", pump, commit=True)
    )


def test_loop_classes_and_only_those(plant):
    db = plant["db"]
    r = ops.add_collection(db, "X", "brick:Equipment", commit=True)
    assert not r.ok and "not Collection" in r.problems[0]
    r = ops.add_equipment(db, "X", "brick:Air_Loop", commit=True)
    assert not r.ok and "not Equipment" in r.problems[0]
    loops = [c.label for c in ops.brick_classes(db, "Collection", under="brick:Loop").classes]
    assert set(loops) == {"Loop", "Water Loop", "Air Loop", "Hot Water Loop", "Chilled Water Loop"}
    systems = ops.brick_classes(db, "Collection", q="heat rec", under="brick:System").classes
    assert [c.label for c in systems] == ["Heat Recovery Hot Water System"]
    r = ops.set_equipment(db, plant["chws"], brick_class="brick:Hot_Water_System", commit=True)
    assert r.ok and r.after == {"class": "brick:Hot_Water_System"}


def test_loops_follow_the_building(plant):
    db = plant["db"]
    _, eq = _by_name(db, under=plant["other"])
    assert eq == {} and ops.mechanical(db, under=plant["other"]).collections == []
    here = ops.mechanical(db, under=plant["building"])
    assert len(here.collections) == 5
    # an empty loop made for a building shows there before anything is on it
    _coll(db, "CW loop", "brick:Water_Loop", located_in=plant["other"])
    assert [c.name for c in ops.mechanical(db, under=plant["other"]).collections] == ["CW loop"]


def test_removing_a_loop_or_system_leaves_the_equipment(plant):
    db = plant["db"]
    assert ops.rename(db, plant["air"], "Common plenum", commit=True).ok
    assert ops.remove(db, plant["hrhw"], commit=True).ok  # the system: its loop stays
    res, eq = _by_name(db)
    c = {x.name: x for x in res.collections}
    assert "Hot water" not in c and c["HW loop"].part_of is None and "Common plenum" in c
    assert ops.remove(db, plant["hw"], commit=True).ok  # the loop: its equipment stays
    _, eq = _by_name(db)
    assert _names(eq["VAV-1"].loops) == ["Common plenum"] and "Plant" in eq


def test_loops_export_as_brick(plant):
    from plenum.export.brick import BRICK, export_graph

    g = export_graph(plant["db"], "urn:t:")

    def has(s, p, o):
        return any(
            str(a).endswith(plant[s]) and str(b).endswith(plant[o]) for a, b in g.subject_objects(p)
        )

    # what a system and a loop group is rec:includes, Brick's word for it (0.11.7)
    from plenum.export.brick import REC

    assert has("hrhw", REC.includes, "hw") and has("hw", REC.includes, "vav")
    assert not has("hrhw", BRICK.hasPart, "hw") and not has("hw", BRICK.hasPart, "vav")
    assert has("chw", BRICK.hasLocation, "building")
    from rdflib import RDF

    kinds = {str(o) for s, o in g.subject_objects(RDF.type) if str(s).endswith(plant["hrhw"])}
    assert str(BRICK.Heat_Recovery_Hot_Water_System) in kinds


# --- the three fronts: HTTP, the agent's tools, the CLI ---------------------


def test_over_http_and_roles(chain):
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    app = build_app(TEST_URL)
    c = signed_in(app)
    m = c.get("/api/mechanical", params={"under": chain["building"]}).json()
    assert m["scope"]["name"] == "Building A"
    by = {e["name"]: e for e in m["equipment"]}
    assert [f["name"] for f in by["AHU-1"]["fed_by"]] == ["Boiler Plant", "Chiller Plant"]
    # add under the selected node, then link it to a room
    r = c.post(
        "/api/mechanical/equipment", json={"name": "VAV-204", "fed_by": chain["ahu1"]}
    ).json()
    assert r["committed"] and r["after"]["feeds"] == {"from": "AHU-1"}
    vav = r["target"]["id"]
    link = {"subject": vav, "object": chain["Room 210"]}
    assert c.post("/api/mechanical/links", json=link).json()["committed"]
    again = c.post("/api/mechanical/links", json=link).json()
    assert not again["committed"] and "already feeds" in again["problems"][0]
    up = c.get("/api/mechanical/fed-by", params={"target": chain["Room 210"]}).json()
    assert {ch[0]["name"] for ch in up["chains"]} == {"VAV-201", "VAV-204"}
    assert c.post("/api/mechanical/links", json={**link, "remove": True}).json()["committed"]
    patch = {"located_in": chain["floor"]}
    r = c.put(f"/api/mechanical/equipment/{vav}", json=patch).json()
    assert r["after"] == {"located_in": "Floor 2"}
    assert c.get("/api/mechanical/fed-by", params={"target": "nope"}).status_code == 400
    assert c.get("/api/brick-classes").json()["classes"][0]["curie"] == "brick:Equipment"
    # reading is a viewer's; building the model is an operator's
    viewer = signed_in(app, role="viewer")
    assert viewer.get("/api/mechanical").status_code == 200
    assert viewer.post("/api/mechanical/links", json=link).status_code == 403
    assert viewer.post("/api/mechanical/equipment", json={"name": "X"}).status_code == 403


def test_the_agent_has_the_same_operations(chain):
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from tests.conftest import TEST_URL

    async def go():
        async with Client(build_server(TEST_URL)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert {
                "mechanical",
                "collections",
                "find_equipment",
                "equipment",
                "fed_by",
                "brick_classes",
                "add_equipment",
                "set_equipment",
                "relate",
                "unrelate",
            } <= set(tools)
            assert tools["mechanical"].annotations.read_only_hint is True
            assert tools["relate"].annotations.read_only_hint is False

            async def call(name, args):
                r = await c.call_tool(name, args)
                assert not r.is_error, r.content[0].text
                return r.structured_content

            dry = await call("add_equipment", {"name": "VAV-205", "fed_by": "AHU-1"})
            assert dry["committed"] is False  # a dry run unless the operator says go
            made = await call(
                "add_equipment", {"name": "VAV-205", "fed_by": "AHU-1", "commit": True}
            )
            assert made["committed"]
            await call("relate", {"subject": "VAV-205", "object": "Room 212", "commit": True})
            up = await call("fed_by", {"target": "Room 212"})
            assert {ch[0]["name"] for ch in up["chains"]} == {"VAV-201", "VAV-205"}
            m = await call("mechanical", {"under": "Building A"})
            assert "VAV-205" in {e["name"] for e in m["equipment"]}

    anyio.run(go)


def test_the_cli_prints_the_tree_top_down(chain, monkeypatch, capsys):
    from plenum import cli
    from tests.conftest import TEST_URL

    def run(*argv):
        code = cli.main(["--database-url", TEST_URL, "mech", *argv])
        out = capsys.readouterr()
        return code, out.out, out.err

    code, out, _ = run("tree")
    assert code == 0
    lines = out.splitlines()
    assert lines[0].startswith("Boiler Plant  [Equipment]  @ Building A")
    assert "  > AHU-1  [Equipment]" in lines  # under the boiler plant ...
    i = lines.index("Chiller Plant  [Equipment]  @ Building A")
    assert lines[i + 1 : i + 4] == [  # ... and again under the chiller plant, after its parts
        "  + CH-1  [Equipment]",
        "  + CHWP-1  [Equipment]",
        "  > AHU-1  [Equipment]",
    ]
    assert "      > Room 210  [Room]" in lines
    code, out, _ = run("fed-by", "Room 212")
    assert out.splitlines() == [
        "Room 212 <- VAV-201 <- AHU-1 <- Boiler Plant",
        "Room 212 <- VAV-201 <- AHU-1 <- Chiller Plant",
    ]
    code, out, err = run("link", "VAV-202", "Room 220")
    assert code == 1 and "refused" in err and "already feeds" in err
    code, out, _ = run("add", "EF-1", "--fed-by", "AHU-1", "--dry-run")
    assert code == 0 and "[dry run]" in out
    code, out, _ = run("tree")
    assert "EF-1" not in out


def test_brick_load_takes_a_release_file(db, tmp_path):
    """The packaged Brick can trail the published release of the same version
    (the Plant classes); a release file brings a deployment up to it."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(
        """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.0" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Plant a owl:Class ; rdfs:label "Plant" ; rdfs:subClassOf brick:Equipment .
brick:Chiller_Plant a owl:Class ; rdfs:label "Chiller Plant" ; rdfs:subClassOf brick:Plant .
"""
    )
    assert not ops.add_equipment(db, "CHP", "brick:Chiller_Plant", commit=True).ok
    r = ops.brick_load(db, ttl)
    assert r.brick_version == "1.5.0" and r.classes == 5
    made = ops.add_equipment(db, "CHP", "brick:Chiller_Plant", commit=True)
    assert made.ok and made.target.curie == "brick:Chiller_Plant"
    assert ops.brick_classes(db, q="plant").classes[0].label == "Plant"
    # still there: a load adds and updates, it never removes
    with db.cursor() as cur:
        cur.execute("select count(*) from brick_class where curie = 'rec:Room'")
        assert cur.fetchone()[0] == 1
    with pytest.raises(FileNotFoundError):
        ops.brick_load(db, tmp_path / "missing.ttl")
    bad = tmp_path / "other.ttl"
    bad.write_text("<urn:a> <urn:b> <urn:c> .")
    with pytest.raises(ValueError, match="not a Brick release"):
        ops.brick_load(db, bad)


def test_loops_and_exhaust_over_http_the_agent_and_the_cli(plant, capsys):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    c = signed_in(build_app(TEST_URL))
    classes = c.get(
        "/api/brick-classes", params={"kind": "Collection", "under": "brick:Loop", "q": "air"}
    ).json()["classes"]
    assert [x["label"] for x in classes] == ["Air Loop"]
    r = c.post(
        "/api/mechanical/collections",
        json={
            "name": "Air loop 2",
            "brick_class": "brick:Air_Loop",
            "located_in": plant["building"],
        },
    ).json()
    assert r["committed"]
    air2 = r["target"]["id"]
    r = c.post(
        "/api/mechanical/equipment",
        json={"name": "EAV-1", "on": [air2]},
    ).json()
    assert r["committed"] and r["after"]["on"] == ["Air loop 2"]
    eav = r["target"]["id"]
    room = plant["Room 210"]
    assert c.post("/api/mechanical/links", json={"subject": room, "object": eav}).json()[
        "committed"
    ]
    m = c.get("/api/mechanical", params={"under": plant["building"]}).json()
    by = {e["name"]: e for e in m["equipment"]}
    assert by["EAV-1"]["fed_by"][0]["kind"] == "location"
    assert [x["name"] for x in by["EAV-1"]["loops"]] == ["Air loop 2"]
    assert {x["name"] for x in m["collections"]} >= {"Air loop 2", "HW loop", "Hot water"}
    assert c.get("/api/mechanical/fed-by", params={"target": room}).json()["feeds"] == [
        [{"id": eav, "name": "EAV-1", "curie": "brick:Equipment", "kind": "equipment",
          "label": "Equipment"}]
    ]  # fmt: skip
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.post("/api/mechanical/collections", json={"name": "x", "brick_class": "y"}
                       ).status_code == 403  # fmt: skip

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            tools = {t.name for t in (await a.list_tools()).tools}
            assert "add_collection" in tools
            r = await a.call_tool(
                "add_collection",
                {"name": "CW loop", "brick_class": "brick:Water_Loop", "commit": True},
            )
            assert r.structured_content["committed"]
            r = await a.call_tool(
                "relate",
                {"subject": "CW loop", "object": "Plant", "predicate": "hasPart", "commit": True},
            )
            assert r.structured_content["committed"]

    anyio.run(go)

    def run(*argv):
        code = cli.main(["--database-url", TEST_URL, "mech", *argv])
        return code, capsys.readouterr().out

    code, out = run("loops")
    assert code == 0
    assert "Hot water  [Heat Recovery Hot Water System]" in out
    assert "  HW loop  [Hot Water Loop]: AHU-1, AHU-2, Plant, VAV-1" in out.splitlines()
    assert "CW loop  [Water Loop]: Plant" in out.splitlines()
    code, out = run("tree")
    assert "Plant  [Equipment]  @ Building A  on CHW loop, CW loop, HW loop" in out.splitlines()
    assert "EAV-1  [Equipment]  < Room 210  on Air loop 2" in out.splitlines()
    code, out = run("fed-by", "Room 210")
    assert out.splitlines() == ["Room 210 -> EAV-1"]
    code, out = run("add", "FCU-2", "--fed-by", "Plant", "--on", "CHW loop")
    assert code == 0 and "[written]" in out


def test_help_is_one_text_for_the_screen_and_the_agent(db):
    """What the Help button shows is what the agent answers from."""
    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    listed = ops.help()
    assert ("mechanical", "Mechanical") in [(t.topic, t.title) for t in listed.topics]
    assert listed.text is None
    text = ops.help("Mechanical").text
    # it covers what the operator asked for on first use
    for needle in ("Add equipment it feeds", "tick what feeds X", "Heat Recovery Hot Water System",
                   "Put on a loop", "There is no commit step"):  # fmt: skip
        assert needle in text, needle
    with pytest.raises(ValueError, match="no help topic 'nope': there is .*mechanical"):
        ops.help("nope")

    viewer = signed_in(build_app(TEST_URL), role="viewer")  # help is for everyone signed in
    assert "mechanical" in [t["topic"] for t in viewer.get("/api/help").json()["topics"]]
    assert viewer.get("/api/help/mechanical").json()["text"] == text
    assert viewer.get("/api/help/nope").status_code == 404

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            tools = {t.name: t for t in (await a.list_tools()).tools}
            assert tools["help"].annotations.read_only_hint is True
            r = await a.call_tool("help", {"topic": "mechanical"})
            assert r.structured_content["text"] == text

    anyio.run(go)


def test_the_help_names_only_controls_the_screen_has():
    """Every button the help tells the operator to click exists on the page,
    under that name: the help cannot drift from the screen unnoticed."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = "".join(
        (root / "ui/src" / f).read_text()
        for f in (
            "pages/Mechanical.tsx",
            "BuildingScope.tsx",
            "MechDiagram.tsx",
            "HistorianId.tsx",
            "EquipmentFacts.tsx",
            "MediumSelect.tsx",
            "S223Connections.tsx",
            "Service.tsx",  # 0.45.0: in service, out of service
            "PointDetail.tsx",  # a point, to read: it is changed on Data integration
        )
    )
    page = re.sub(r"\s+", " ", page)
    named = set(re.findall(r"\*\*([^*]+)\*\*", ops.help("mechanical").text))
    # the bold terms that are controls, not concepts or field names
    not_controls = {
        "Building",
        "Data integration",
        "Left panel",
        "Middle",
        "Spaces",
        "Right panel",
        "Located in…",
        "Unit",
        "Read from",
        "Part",
        "Feeds",
        "A loop",
        "A system",
        "What feeds a room",
        "Spatial shows spatial facts only",
        "Located in",
        "A plant, or anything nothing else feeds:",
        "A part of the selected equipment:",
        "Something the selected equipment feeds:",
    }
    for name in sorted(named - not_controls):
        probe = name.rstrip(":").replace(" X", "")  # "tick what feeds X" -> "tick what feeds"
        assert probe in page, f"help mentions {name!r}; the Mechanical page has no such control"


# --- a building on every equipment: thousands of them, and every building has a VAV-101 ---


def test_every_equipment_knows_its_building(chain):
    db = chain["db"]
    res, eq = _by_name(db)
    assert eq["Chiller Plant"].building.name == "Building A"  # located in the building itself
    assert eq["VAV-201"].building is None  # made without one: nothing is guessed
    # set to a floor: still that building, because the floor is in it
    assert ops.set_equipment(db, chain["VAV-201"], located_in=chain["floor"], commit=True).ok
    eq = _by_name(db)[1]
    assert (
        eq["VAV-201"].located_in.name == "Floor 2" and eq["VAV-201"].building.name == "Building A"
    )
    # a campus plant located at the site is in no building: it shows the site
    central = _eq(db, "Central Plant", located_in=chain["site"])
    assert central and _by_name(db)[1]["Central Plant"].building.name == "Campus"


def test_the_same_name_in_two_buildings(building):
    """Every building has a VAV-101. By id nothing is ambiguous; by name the
    answer names the buildings, and Building/Name picks one."""
    db = building["db"]
    a = _eq(db, "VAV-101", located_in=building["building"])
    b = _eq(db, "VAV-101", located_in=building["other"])
    ahu = _eq(db, "AHU-1", located_in=building["building"])
    res, _ = _by_name(db)
    assert sorted(e.building.name for e in res.equipment if e.name == "VAV-101") == [
        "Building A",
        "Building B",
    ]
    assert [e.name for e in ops.mechanical(db, under=building["other"]).equipment] == ["VAV-101"]
    with pytest.raises(ValueError) as exc:
        ops.relate(db, ahu, "feeds", "VAV-101", commit=True)
    said = str(exc.value)
    assert (
        "matches 2" in said and "VAV-101 in Building A" in said and "VAV-101 in Building B" in said
    )
    assert "'Building A/VAV-101'" in said
    r = ops.relate(db, "Building A/AHU-1", "feeds", "Building A/VAV-101", commit=True)
    assert r.ok and r.after["feeds"]["id"] == a
    assert _names(ops.fed_by(db, "Building A/VAV-101").chains[0]) == ["AHU-1"]
    assert ops.fed_by(db, "Building B/VAV-101").chains == []
    # inside the building too: a box located on a floor is still Building A's
    assert ops.set_equipment(db, a, located_in=building["floor"], commit=True).ok
    assert ops.fed_by(db, "Building A/VAV-101").target.id == a
    with pytest.raises(ValueError, match="no equipment named 'VAV-999' in Building A"):
        ops.fed_by(db, "Building A/VAV-999")
    with pytest.raises(ValueError, match="no building or location matches 'Nowhere'"):
        ops.fed_by(db, "Nowhere/VAV-101")
    assert b != a


def test_loops_know_their_building_and_resolve_by_it(plant):
    db = plant["db"]
    res, _ = _by_name(db)
    assert {c.building.name for c in res.collections} == {"Building A"}
    # every building has an HW loop
    _coll(db, "HW loop", "brick:Hot_Water_Loop", located_in=plant["other"])
    with pytest.raises(ValueError, match="HW loop in Building A, HW loop in Building B"):
        ops.relate(db, "HW loop", "hasPart", plant["fcu"], commit=True)
    assert ops.relate(db, "Building B/HW loop", "hasPart", plant["fcu"], commit=True).ok


def test_a_shared_name_means_the_one_in_the_new_equipments_building(plant):
    """0.12.2: every building has a "Hot Water Loop". An equipment made in a
    building and put on it means that building's; so does what feeds it, and
    the system a new loop goes under. With no building it is still refused,
    and Building/Name still reaches across."""
    db = plant["db"]
    b_loop = _coll(db, "HW loop", "brick:Hot_Water_Loop", located_in=plant["other"])
    a_ahu = _eq(db, "AHU-9", located_in=plant["building"])
    b_ahu = _eq(db, "AHU-9", located_in=plant["other"])

    def loops_of(eid):
        with db.cursor() as cur:
            cur.execute(
                "select subject_id::text from relationship "
                "where predicate = 'rec:includes' and object_id = %s",
                (eid,),
            )
            found = {r[0] for r in cur.fetchall()}
        db.rollback()
        return found

    def fed_by(eid):
        with db.cursor() as cur:
            cur.execute(
                "select subject_id::text from relationship "
                "where predicate = 'feeds' and object_id = %s",
                (eid,),
            )
            found = {r[0] for r in cur.fetchall()}
        db.rollback()
        return found

    made = ops.add_equipment(
        db,
        "CP-3",
        "brick:Equipment",
        located_in=plant["other"],
        on=["HW loop"],
        fed_by="AHU-9",
        commit=True,
    )
    assert made.ok and made.committed
    assert loops_of(made.target.id) == {b_loop} and fed_by(made.target.id) == {b_ahu}

    here = ops.add_equipment(
        db,
        "CP-4",
        "brick:Equipment",
        located_in=plant["building"],
        on=["HW loop"],
        fed_by="AHU-9",
        commit=True,
    )
    assert loops_of(here.target.id) != {b_loop} and fed_by(here.target.id) == {a_ahu}

    # no building given: nothing says which, so it is refused as before
    with pytest.raises(ValueError, match="HW loop in Building A, HW loop in Building B"):
        ops.add_equipment(db, "CP-5", "brick:Equipment", on=["HW loop"], commit=True)
    # a plant in one building on the other building's loop: say so
    across = ops.add_equipment(
        db,
        "CP-6",
        "brick:Equipment",
        located_in=plant["building"],
        on=["Building B/HW loop"],
        commit=True,
    )
    assert loops_of(across.target.id) == {b_loop}

    # a loop under the system of its own building
    _coll(db, "HW system", "brick:Hot_Water_System", located_in=plant["building"])
    b_system = _coll(db, "HW system", "brick:Hot_Water_System", located_in=plant["other"])
    loop = ops.add_collection(
        db,
        "Reheat loop",
        "brick:Hot_Water_Loop",
        part_of="HW system",
        located_in=plant["other"],
        commit=True,
    )
    assert loop.ok and loops_of(loop.target.id) == {b_system}


def test_the_spatial_tree_without_the_mechanical_side(chain):
    """Spatial shows spaces, and the points that measure a space itself;
    the equipment located in a building is the mechanical tree's."""
    from tests.test_acquisition import LEARNED, _imported

    db = chain["db"]
    assert ops.set_equipment(db, chain["VAV-201"], located_in=chain["Room 210"], commit=True).ok
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    zn = next(p for p in ops.learned_points(db, "VAV_201").points if p.name == "ZN-T")
    assert ops.bind(db, zn.id, chain["Room 210"], name="Room temp", commit=True).ok

    def under(node_id, **kw):
        node = ops.tree(db, root=node_id, depth=1, attributes=False, **kw).roots[0]
        return node.child_count, [(c.name, c.kind) for c in node.children]

    # as the agent and the CLI see it: everything located there
    assert under(chain["building"]) == (
        3,
        [("Floor 2", "location"), ("Boiler Plant", "equipment"), ("Chiller Plant", "equipment")],
    )
    assert under(chain["Room 210"]) == (2, [("VAV-201", "equipment"), ("Room temp", "point")])
    # as Spatial asks for it
    assert under(chain["building"], equipment=False) == (1, [("Floor 2", "location")])
    assert under(chain["Room 210"], equipment=False) == (1, [("Room temp", "point")])
    assert under(chain["Room 212"], equipment=False) == (0, [])


def test_a_loop_says_what_it_is_from_its_class_never_its_name():
    """0.9.2: the diagram draws one loop in the loop's colour."""
    from plenum.ops.mechanical import _loop_carries

    assert _loop_carries({"Chilled_Water_Loop", "Water_Loop", "Loop"}) == "chilled_water"
    assert _loop_carries({"Air_Loop", "Loop"}) == "air"
    assert _loop_carries({"Loop"}) is None


def test_mechanical_says_what_each_loop_carries(plant):
    db = plant["db"]
    m = ops.mechanical(db)
    assert {c.name: c.carries for c in m.collections} == {
        "Hot water": None,  # a system is not a medium
        "Chilled water": None,
        "HW loop": "hot_water",
        "CHW loop": "chilled_water",
        "Air loop 1": "air",
    }
    assert not hasattr(m.equipment[0], "carries")  # nothing is said about equipment or links
