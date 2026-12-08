"""0.14.1: publishing the mechanical area — equipment, zones, loops, serves."""

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import publish_mechanical as pm
from plenum.publish import design
from tests.test_mechanical import BRICK_LOOPS
from tests.test_publish import CLICKHOUSE_URL, FakeStore


def _id(result):
    assert result.ok and result.committed, result.problems
    return result.target.id


def _loc(db, name, cls, parent=None):
    return _id(ops.create(db, name, cls, parent, commit=True))


def _eq(db, name, cls="brick:Equipment", **kw):
    return _id(ops.add_equipment(db, name, cls, commit=True, **kw))


def _feeds(db, a, b):
    assert ops.relate(db, a, "feeds", b, commit=True).ok


@pytest.fixture
def m(db, tmp_path):
    """Building A: a plant feeds AHU-1 (chilled and hot water); AHU-1 feeds
    VAV-421 (reheat) and VAV-422; the 421 pair is a zone with rooms 421 and
    421A; VAV-422 and EAV-422 are linked to room 422 directly; the exhaust
    boxes feed EF-1. Building B: VAV-B1, fed by AHU-1 across the street."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(
        BRICK_LOOPS
        + 'brick:AHU a owl:Class ; rdfs:label "AHU" ; rdfs:subClassOf brick:Equipment .\n'
    )
    ops.brick_load(db, ttl)
    site = _loc(db, "Campus", "rec:Site")
    a = _loc(db, "Building A", "rec:Building", site)
    f4 = _loc(db, "Floor 4", "rec:Level", a)
    m = {"db": db, "a": a, "f4": f4, "store": FakeStore()}
    for n in ("421", "421A", "422"):
        m[n] = _loc(db, n, "rec:Room", f4)
    m["mech"] = _loc(db, "Mech 401", "rec:Room", f4)
    b = m["b"] = _loc(db, "Building B", "rec:Building", site)
    m["b1"] = _loc(db, "B-101", "rec:Room", _loc(db, "Floor 1", "rec:Level", b))

    system = _id(
        ops.add_collection(db, "Plant System", "brick:Hot_Water_System", located_in=a, commit=True)
    )
    chw = _id(
        ops.add_collection(
            db, "Chilled Water Loop", "brick:Chilled_Water_Loop", located_in=a, commit=True
        )
    )
    hw = _id(
        ops.add_collection(
            db, "Hot Water Loop", "brick:Hot_Water_Loop", part_of=system, located_in=a, commit=True
        )
    )
    air = _id(ops.add_collection(db, "AHU-1 Air Loop", "brick:Air_Loop", located_in=a, commit=True))
    m["plant"] = _eq(db, "Plant", located_in=m["mech"], on=[chw, hw])
    m["ahu"] = _eq(db, "AHU-1", "brick:AHU", fed_by=m["plant"], located_in=a, on=[chw, hw, air])
    m["fan"] = _eq(db, "SF-1", part_of=m["ahu"], located_in=a)
    m["ef"] = _eq(db, "EF-1", located_in=a)
    m["v421"] = _eq(db, "VAV-421", fed_by=m["ahu"], located_in=f4, on=[air, hw])
    m["v422"] = _eq(db, "VAV-422", fed_by=m["ahu"], located_in=f4, on=[air])
    for n in ("421", "422"):
        m[f"e{n}"] = _eq(db, f"EAV-{n}", located_in=f4)
        _feeds(db, m[f"e{n}"], m["ef"])
    for room in ("421", "421A"):
        _feeds(db, m["v421"], m[room])
        _feeds(db, m[room], m["e421"])
    _feeds(db, m["v422"], m["422"])
    _feeds(db, m["422"], m["e422"])
    m["zone"] = _id(ops.add_zone(db, supply="VAV-421", exhaust="EAV-421", commit=True))
    assert ops.set_historian_id(db, m["ahu"], "p:demo:r:ahu1", commit=True).ok
    m["vb"] = _eq(db, "VAV-B1", fed_by=m["ahu"], located_in=b)
    _feeds(db, m["vb"], m["b1"])
    m["loose"] = _eq(db, "Spare Pump")  # located nowhere
    assert pub.publish(db, "buildings", commit=True, store=m["store"]).committed
    return m


def _go(m, area, building):
    r = pub.publish(m["db"], area, building, by="sam", commit=True, store=m["store"])
    assert r.committed, r.problems
    return r


def _serves(m):
    return {(s["upstream_name"], s["downstream_name"]): s for s in m["store"].tables["serves"]}


def test_mechanical_waits_for_spatial(m):
    r = pub.publish(m["db"], "mechanical", "Building A", commit=True, store=m["store"])
    assert r.problems == ["publish Building A's spatial area first"]
    st = {b.name: b for b in pub.publish_status(m["db"]).buildings}
    assert st["Building A"].mechanical.blocked == "publish this building's spatial area first"
    assert st["Building A"].mechanical.count == 13  # 8 equipment, 1 zone, 4 loops and systems
    assert st["Building B"].mechanical.count == 1


def test_one_buildings_mechanical_area(m):
    db, t = m["db"], m["store"].tables
    _go(m, "spatial", "Building A")
    r = _go(m, "mechanical", "Building A")
    assert r.items == 13 and r.rows["equipment"] == 8 and "_serves_node" not in r.rows

    eq = {e["equipment_name"]: e for e in t["equipment"]}
    assert sorted(eq) == [
        "AHU-1",
        "EAV-421",
        "EAV-422",
        "EF-1",
        "Plant",
        "SF-1",
        "VAV-421",
        "VAV-422",
    ]  # Building B's box and the unplaced pump are not here
    ahu = eq["AHU-1"]
    assert (ahu["class_id"], ahu["class_label"], ahu["historian_id"]) == (
        "brick:AHU",
        "AHU",
        "p:demo:r:ahu1",
    )
    assert (ahu["building_name"], ahu["floor_id"], ahu["room_id"]) == ("Building A", None, None)
    assert (eq["SF-1"]["part_of_name"], eq["SF-1"]["part_of_id"]) == ("AHU-1", m["ahu"])
    assert (eq["Plant"]["room_id"], eq["Plant"]["floor_id"]) == (m["mech"], m["f4"])
    assert (eq["VAV-421"]["zone_name"], eq["VAV-421"]["zone_role"]) == ("Zone 421", "supply")
    assert (eq["EAV-421"]["zone_id"], eq["EAV-421"]["zone_role"]) == (m["zone"], "exhaust")
    assert eq["VAV-422"]["zone_id"] is None and eq["VAV-422"]["floor_id"] == m["f4"]

    (zone,) = t["zone"]
    assert (zone["zone_name"], zone["floor_id"], zone["building_name"]) == (
        "Zone 421",
        m["f4"],
        "Building A",
    )
    assert sorted(x["room_name"] for x in t["room_zone"]) == ["421", "421A"]

    loops = {x["loop_name"]: x for x in t["loop"]}
    assert {n: (x["kind"], x["medium"]) for n, x in loops.items()} == {
        "AHU-1 Air Loop": ("loop", "air"),
        "Chilled Water Loop": ("loop", "chilled water"),
        "Hot Water Loop": ("loop", "hot water"),
        "Plant System": ("system", None),
    }
    assert loops["Hot Water Loop"]["part_of_name"] == "Plant System"
    on_hw = sorted(
        x["equipment_name"] for x in t["loop_member"] if x["loop_name"] == "Hot Water Loop"
    )
    assert on_hw == ["AHU-1", "Plant", "VAV-421"]

    s = _serves(m)
    # supply: the air handler is upstream of its boxes, the zone and the rooms
    assert (s["AHU-1", "421"]["hops"], s["AHU-1", "421"]["path"]) == (
        3,
        "AHU-1 > VAV-421 > Zone 421 > 421",
    )
    assert s["AHU-1", "422"]["path"] == "AHU-1 > VAV-422 > 422"  # no zone: the direct link
    assert s["Plant", "421A"]["hops"] == 4
    assert {r["routes"] for r in s.values()} == {1}  # one way to everything here
    row = s["AHU-1", "421"]
    assert (row["upstream_kind"], row["upstream_class_label"], row["downstream_kind"]) == (
        "equipment",
        "AHU",
        "room",
    )
    assert (row["downstream_class_label"], row["downstream_building_code"]) == ("Room", None)
    # exhaust: the room is upstream of its zone, its box and the fan
    assert s["421", "EF-1"]["path"] == "421 > Zone 421 > EAV-421 > EF-1"
    assert s["422", "EF-1"]["path"] == "422 > EAV-422 > EF-1"
    assert (s["Zone 421", "EF-1"]["hops"], s["Zone 421", "421"]["hops"]) == (2, 1)
    # a chain stops at a room: supply is not followed into the exhaust,
    # nor from a room through its zone to the room next door
    assert ("AHU-1", "EF-1") not in s and ("VAV-421", "EAV-421") not in s
    assert ("421", "421A") not in s and ("421", "421") not in s
    # which air handler serves room 421A: one filter
    assert [u for (u, d), x in s.items() if d == "421A" and x["upstream_class_label"] == "AHU"] == [
        "AHU-1"
    ]
    # the medium, only where one loop medium is shared along the whole chain
    assert s["AHU-1", "VAV-422"]["medium"] == "air"
    assert s["AHU-1", "VAV-421"]["medium"] is None  # air and hot water are both shared
    assert s["Plant", "AHU-1"]["medium"] is None  # chilled and hot water
    assert s["EAV-421", "EF-1"]["medium"] is None  # on no loop
    # the other building's box is not published: no chain to it yet
    assert ("AHU-1", "VAV-B1") not in s

    kinds = {(e["kind"], e["area"]) for e in t["entity"]}
    assert {
        ("equipment", "mechanical"),
        ("zone", "mechanical"),
        ("loop", "mechanical"),
        ("system", "mechanical"),
        ("room", "spatial"),
    } <= kinds
    links = {(x["subject_name"], x["predicate"], x["object_name"]) for x in t["relationship"]}
    assert {
        ("AHU-1", "feeds", "VAV-421"),
        ("422", "feeds", "EAV-422"),
        ("AHU-1", "hasPart", "SF-1"),
        ("Zone 421", "hasPart", "421"),
        ("Hot Water Loop", "includes", "VAV-421"),
        ("Plant System", "includes", "Hot Water Loop"),
        ("Plant", "hasLocation", "Mech 401"),
        ("Zone 421", "isPartOf", "Floor 4"),
    } <= links
    assert ("AHU-1", "feeds", "VAV-B1") not in links  # its other end is not published
    found = {(x["text_lower"], x["text_kind"], x["item_kind"]) for x in t["lookup"]}
    assert {
        ("ahu-1", "name", "equipment"),
        ("p:demo:r:ahu1", "historian", "equipment"),
        ("zone 421", "name", "zone"),
        ("plant system", "name", "loop"),
    } <= found
    classes = {c["class_id"] for c in t["class"]}
    assert {"brick:AHU", "brick:Air_Loop", "rec:HVACZone", "brick:Equipment"} <= classes
    cov = {(c["building_name"], c["area"]): c["status"] for c in t["coverage"]}
    assert cov["Building A", "mechanical"] == "published"
    assert cov["Building B", "mechanical"] == "not published"

    st = pub.publish_status(db)
    a = next(b for b in st.buildings if b.name == "Building A")
    assert (a.spatial.status, a.mechanical.status, a.mechanical.items) == ("current", "current", 13)
    assert st.unplaced == {"equipment": ["Spare Pump"]}


def test_a_chain_across_buildings_needs_both_published(m):
    db = m["db"]
    _go(m, "spatial", "Building A")
    _go(m, "mechanical", "Building A")
    _go(m, "spatial", "Building B")
    assert ("AHU-1", "VAV-B1") not in _serves(m)
    # publishing B alone brings the chain in: A is not published again
    _go(m, "mechanical", "Building B")
    s = _serves(m)
    assert s["AHU-1", "B-101"]["path"] == "AHU-1 > VAV-B1 > B-101"
    assert s["Plant", "VAV-B1"]["hops"] == 2
    links = {
        (x["subject_name"], x["predicate"], x["object_name"])
        for x in m["store"].tables["relationship"]
    }
    assert ("AHU-1", "feeds", "VAV-B1") in links
    assert {x.name: x.mechanical.status for x in pub.publish_status(db).buildings} == {
        "Building A": "current",
        "Building B": "current",
    }


def test_changed_since_follows_the_mechanical_model(m):
    db = m["db"]
    _go(m, "spatial", "Building A")
    _go(m, "mechanical", "Building A")
    state = lambda: next(b for b in pub.publish_status(db).buildings if b.name == "Building A")  # noqa: E731
    assert state().mechanical.status == "current"
    # a new link, with nothing renamed or added
    _feeds(db, m["v422"], m["421A"])
    assert (state().mechanical.status, state().spatial.status) == ("changed", "current")
    assert ("AHU-1", "421A") in _serves(m) and "VAV-422" not in _serves(m)["AHU-1", "421A"]["path"]
    _go(m, "mechanical", "Building A")
    assert ("VAV-422", "421A") in _serves(m) and state().mechanical.status == "current"
    # taking an equipment out of the model takes it out of the store at the next publish
    assert ops.remove_mechanical(db, m["v422"], commit=True).committed
    assert state().mechanical.status == "changed"
    _go(m, "mechanical", "Building A")
    names = {e["equipment_name"] for e in m["store"].tables["equipment"]}
    assert "VAV-422" not in names and ("AHU-1", "422") not in _serves(m)
    # spatial published again does not disturb the mechanical rows
    _go(m, "spatial", "Building A")
    assert len(m["store"].tables["equipment"]) == 7 and state().mechanical.status == "current"


def test_serves_walks_flow_and_keeps_the_shortest_chain():
    def n(i, kind="equipment", loops=()):
        return {
            "id": i,
            "name": i,
            "kind": kind,
            "class_label": kind,
            "building_code": "B",
            "loops": [list(x) for x in loops],
            "publish_no": 1,
        }

    nodes = [
        n("P", loops=[("l1", "hot water")]),
        n("A", loops=[("l1", "hot water")]),
        n("B"),
        n("R", "room"),
        n("X"),
    ]
    edges = [
        {"up": "P", "down": "A", "side": "E"},
        {"up": "A", "down": "B", "side": "E"},
        {"up": "P", "down": "B", "side": "E"},  # a shorter way to B
        {"up": "B", "down": "R", "side": "S"},
        {"up": "R", "down": "X", "side": "X"},
        {"up": "B", "down": "A", "side": "E"},  # a ring: A and B feed each other
        {"up": "P", "down": "GONE", "side": "E"},  # its end is not published
    ]
    s = {(r["upstream_id"], r["downstream_id"]): r for r in pm.serves(nodes, edges)}
    assert (s["P", "B"]["hops"], s["P", "B"]["path"]) == (1, "P > B")
    assert s["P", "A"]["medium"] == "hot water" and s["P", "B"]["medium"] is None
    # how many chains there are: P > B and P > A > B; P > A and P > B > A
    assert (s["P", "B"]["routes"], s["P", "A"]["routes"], s["B", "R"]["routes"]) == (2, 2, 1)
    assert s["P", "R"]["routes"] == 2 and s["A", "B"]["routes"] == 1
    assert s["P", "R"]["hops"] == 2 and ("P", "X") not in s  # stops at the room
    assert s["R", "X"]["hops"] == 1
    assert ("A", "A") not in s and ("A", "B") in s and ("B", "A") in s  # the ring ends
    assert not any("GONE" in k for k in s)


def test_an_assistant_can_read_the_state_and_cannot_publish(m):
    import anyio

    from plenum.mcp_server import INSTRUCTIONS

    _go(m, "spatial", "Building A")
    _go(m, "mechanical", "Building A")
    from tests.test_mcp_server import _client, _payload

    async def run():
        async with await _client() as c:
            tools = {t.name for t in (await c.list_tools()).tools}
            return tools, _payload(await c.call_tool("publish_status", {}))

    tools, out = anyio.run(run)
    assert "publish_status" in tools and not {
        t for t in tools if t.startswith("publish") and t != "publish_status"
    }
    assert [b["name"] for b in out["buildings"]] == ["Building A"]  # B has nothing published
    assert out["buildings"][0]["mechanical"]["status"] == "current"
    assert out["buildings"][0]["utilities"]["status"] == "never"
    assert out["unplaced"] == {"equipment": ["Spare Pump"]}
    assert set(out["store"]) == {"host", "database", "configured"}
    assert "You do not publish" in INSTRUCTIONS


@pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
def test_mechanical_against_a_real_clickhouse(m):
    """The mechanical tables on a real server: made, loaded, read back."""
    from urllib.parse import urlparse

    from plenum.publish import clickhouse, design

    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/") or "plenum_test"
    store = clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username or "default", u.password or "", database
    )
    store.client.command(f"CREATE DATABASE IF NOT EXISTS `{database}`")
    for t in design.TABLES:
        store.client.command(f"DROP TABLE IF EXISTS `{database}`.`{t.name}`")
    m["store"] = store
    _go(m, "spatial", "Building A")
    _go(m, "mechanical", "Building A")
    q = store.client.query
    assert q(
        f"SELECT upstream_name, hops, path FROM `{database}`.serves "
        "WHERE downstream_name = '421A' AND upstream_class_label = 'AHU'"
    ).result_rows == [("AHU-1", 3, "AHU-1 > VAV-421 > Zone 421 > 421A")]
    assert q(
        f"SELECT equipment_name, zone_role, historian_id FROM `{database}`.equipment "
        "WHERE zone_name = 'Zone 421' ORDER BY 1"
    ).result_rows == [("EAV-421", "exhaust", None), ("VAV-421", "supply", None)]
    assert q(
        f"SELECT loop_name, medium FROM `{database}`.loop WHERE kind = 'loop' ORDER BY 1"
    ).result_rows == [
        ("AHU-1 Air Loop", "air"),
        ("Chilled Water Loop", "chilled water"),
        ("Hot Water Loop", "hot water"),
    ]
    assert q(
        f"SELECT count() FROM `{database}`.coverage WHERE area = 'mechanical' "
        "AND status = 'published'"
    ).result_rows == [(1,)]
    store.close()


def test_a_box_fed_by_two_air_handlers_has_two_routes_and_one_path():
    """0.15.1: the plant-to-box row shows one chain, and says there are two.
    A reader that counted an air handler's boxes from `path` found none for
    the second unit of a pair; the rows with the unit upstream are the count."""

    def n(i, kind="equipment"):
        return {
            "id": i,
            "name": i,
            "kind": kind,
            "class_label": i,
            "building_code": "A",
            "loops": [],
            "publish_no": 1,
        }

    nodes = [n("Plant"), n("AHU-3A"), n("AHU-3B"), n("VAV-301"), n("VAV-302"), n("D3218", "room")]
    edges = [
        {"up": "Plant", "down": "AHU-3A", "side": "E"},
        {"up": "Plant", "down": "AHU-3B", "side": "E"},
        {"up": "AHU-3A", "down": "VAV-301", "side": "E"},
        {"up": "AHU-3B", "down": "VAV-301", "side": "E"},
        {"up": "AHU-3A", "down": "VAV-302", "side": "E"},  # this one on 3A only
        {"up": "VAV-301", "down": "D3218", "side": "S"},
    ]
    s = {(r["upstream_id"], r["downstream_id"]): r for r in pm.serves(nodes, edges)}
    box = s["Plant", "VAV-301"]
    assert (box["routes"], box["hops"], box["path"]) == (2, 2, "Plant > AHU-3A > VAV-301")
    assert s["Plant", "D3218"]["routes"] == 2 and s["Plant", "VAV-302"]["routes"] == 1
    # what each unit feeds is its own rows, never the path of another row
    feeds = lambda up: sorted(d for (u, d) in s if u == up and d.startswith("VAV"))  # noqa: E731
    assert feeds("AHU-3A") == ["VAV-301", "VAV-302"] and feeds("AHU-3B") == ["VAV-301"]
    assert s["AHU-3B", "VAV-301"]["routes"] == 1
    t = design.BY_NAME["serves"]
    assert "Never work either out from `path`" in t.description
    routes = next(c for c in t.columns if c.name == "routes")
    assert "says nothing about what else feeds" in routes.description  # 0.15.2
    assert design.AREA_VERSION["mechanical"] == 2
