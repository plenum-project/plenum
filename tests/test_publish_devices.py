"""0.48.1: a building's devices in the data foundation.

`device` is one row per device Plenum reads, with the building worked out;
`device_serves` is what each is for, down to the rooms. The building is
test_points' world, read by the devices of the example device list."""

# ruff: noqa: F811 - the fixtures are imported, then named as arguments
from urllib.parse import urlparse

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import publish_devices
from plenum.publish import clickhouse, design
from tests.test_acquisition import LEARNED
from tests.test_point_data import _start, _state, bound  # noqa: F401  (fixtures)
from tests.test_points import ZAT, world  # noqa: F401  (fixture)
from tests.test_publish import CLICKHOUSE_URL, FakeStore


def _by(rows, key):
    return {r[key]: r for r in rows}


def _publish(w, *areas, building=None):
    for area in areas:
        r = pub.publish(
            w["db"], area, building or w["building"], by="sam", commit=True, store=w["store"]
        )
        assert r.ok and r.committed, r.problems


# --- the address, as columns ---------------------------------------------------------


def test_an_address_is_given_in_parts():
    parts = publish_devices.address_parts
    own = parts("bacnet", "bacnet://192.0.2.11/202201")
    assert (own["host"], own["port"], own["behind_router"]) == ("192.0.2.11", None, False)
    assert own["bacnet_instance"] == 202201 and own["bacnet_network"] is None
    # behind a router the host is the router's, and the row says so
    routed = parts("bacnet", "bacnet://192.0.2.41:47809/201101?dnet=2010&dadr=0a")
    assert (routed["host"], routed["port"], routed["behind_router"]) == ("192.0.2.41", 47809, True)
    assert (routed["bacnet_network"], routed["bacnet_mac"]) == (2010, "0A")
    # a router not known yet is no host, never the word 'unknown'
    lost = parts("bacnet", "bacnet://unknown/201101?dnet=2010&dadr=03")
    assert lost["host"] is None and lost["behind_router"] is True
    rest = parts("distech-rest", "https://192.0.2.17")
    assert (rest["host"], rest["port"], rest["behind_router"]) == ("192.0.2.17", None, False)
    assert parts("distech-rest", "https://box.example.org:8443")["port"] == 8443
    # a Modbus host may be a gateway: Plenum does not know, and says neither
    meter = parts("modbus", "modbus://192.0.2.20:502/3")
    assert (meter["host"], meter["port"], meter["modbus_unit"]) == ("192.0.2.20", None, 3)
    assert meter["behind_router"] is None
    assert set(parts("bacnet", "nonsense").values()) == {None}


# --- device --------------------------------------------------------------------------


def test_a_buildings_devices_are_published_with_its_points(bound):
    store = bound["store"]
    assert store.tables["device"] == []  # nothing before its point data is started
    _start(bound)
    rows = _by(store.tables["device"], "device_name")
    vav = rows["VAV_201"]
    assert (vav["building_id"], vav["building_name"]) == (bound["building"], "Building A")
    assert vav["building_from"] == "points" and vav["point_count"] == 2
    assert (vav["protocol"], vav["host"], vav["bacnet_instance"]) == (
        "bacnet",
        "192.0.2.101",
        202201,
    )
    assert vav["device_group"] == "TerminalUnits" and vav["enabled"] is True
    # the others are filed under the same path: there, though nothing of them is used yet
    assert len(rows) == 7
    assert {r["building_from"] for n, r in rows.items() if n != "VAV_201"} == {"path"}
    assert {r["point_count"] for n, r in rows.items() if n != "VAV_201"} == {0}
    assert rows["PLANT_IO"]["behind_router"] and rows["PLANT_IO"]["host"] is None
    # its points name it
    points = store.tables["point"]
    assert {(p["device_id"], p["device_name"]) for p in points} == {(vav["device_id"], "VAV_201")}


def test_nothing_says_whether_a_device_answers():
    said = {c.name for c in (*design.DEVICE.columns, *design.DEVICE_SERVES.columns)}
    assert not said & {"status", "online", "last_seen", "last_sample_at"}
    assert "not whether it is online" in design.DEVICE.description


def test_a_ping_is_no_change_and_a_new_address_is(bound):
    db = bound["db"]
    _start(bound)
    assert _state(db, bound["building"]).status == "current"
    with db.cursor() as cur:
        cur.execute(
            "update connection set check_ok = false, check_detail = 'no answer', "
            "checked_at = now(), pushed_at = now(), learned_at = now()"
        )
    db.commit()
    assert _state(db, bound["building"]).status == "current"
    r = ops.set_connection(db, "VAV_201", address="bacnet://192.0.2.109/202201", commit=True)
    assert r.ok, r.problems
    state = _state(db, bound["building"])
    assert state.status == "changed"
    _publish(bound, "points")
    (vav,) = [d for d in bound["store"].tables["device"] if d["device_name"] == "VAV_201"]
    assert vav["host"] == "192.0.2.109"


def test_a_device_in_no_known_building_is_left_out(bound):
    db = bound["db"]
    r = ops.add_connection(
        db, "node1", "bacnet", "ELSEWHERE", "bacnet://192.0.2.200/9", "campus/other/X", commit=True
    )
    assert r.ok, r.problems
    r = ops.add_connection(
        db, "node1", "bacnet", "LOOSE", "bacnet://192.0.2.201/10", "LOOSE", commit=True
    )
    assert r.ok, r.problems
    _start(bound)
    names = {d["device_name"] for d in bound["store"].tables["device"]}
    assert "VAV_202" in names or len(names) == 7
    assert not names & {"ELSEWHERE", "LOOSE"}


def test_a_path_that_two_buildings_share_places_nothing(bound):
    """A device read for two buildings is one row, in the one with more of
    its points; the unused ones beside it could be in either, so in neither."""
    db, cp, store = bound["db"], bound["cp"], bound["store"]
    r = ops.create(db, "Building B", "rec:Building", "Campus", commit=True)
    assert r.ok, r.problems
    other = r.target.id
    r = ops.add_equipment(db, "FAN-9", located_in=other, commit=True)
    assert r.ok, r.problems
    r = ops.bind_points(db, r.target.id, [{"point": cp["OCC"], "brick_class": ZAT}], commit=True)
    assert r.ok, r.problems
    # one device in both: still one home, so the path still says one building
    _publish(bound, "spatial", "mechanical", building=other)
    _start(bound)
    from plenum.ops import stream

    assert stream.start_streaming(db, other, by="sam", commit=True, store=store).committed
    (vav,) = [d for d in store.tables["device"] if d["device_name"] == "VAV_201"]
    assert vav["building_id"] == bound["building"] and vav["point_count"] == 3
    serves = [s for s in store.tables["device_serves"] if s["device_id"] == vav["device_id"]]
    assert {(s["item_name"], s["point_count"]) for s in serves} == {("VAV-201", 2), ("FAN-9", 1)}
    # a second device whose points are all in the other building
    ops.learn(db, "VAV_202", LEARNED, commit=True)
    second = {p.name: p.id for p in ops.learned_points(db, "VAV_202").points}
    r = ops.bind_points(db, "FAN-9", [{"point": second["ZN-T"], "brick_class": ZAT}], commit=True)
    if not r.ok:
        r = ops.bind_points(
            db,
            "FAN-9",
            [{"point": second["ZN-T"], "brick_class": ZAT, "qualifier": "Second"}],
            commit=True,
        )
    assert r.ok, r.problems
    _publish(bound, "points", building=other)
    _publish(bound, "points")
    rows = _by(store.tables["device"], "device_name")
    assert set(rows) == {"VAV_201", "VAV_202"}
    assert rows["VAV_202"]["building_id"] == other


def test_points_another_system_sends_have_no_device(bound):
    """A sync source's group is a connection and is no device."""
    db = bound["db"]
    with db.cursor() as cur:
        cur.execute("update connection set kind = 'sync' where label = 'VAV_201'")
    db.commit()
    _start(bound)
    assert bound["store"].tables["device"] == []
    assert bound["store"].tables["device_serves"] == []
    assert all("device_id" not in p for p in bound["store"].tables["point"])


def test_a_removed_point_is_not_what_a_device_serves(bound):
    db, store = bound["db"], bound["store"]
    _start(bound)
    with db.cursor() as cur:  # as if samples of both were sent: the rows stay
        cur.execute("update point_stream set sent_through = now()")
    db.commit()
    for pid in (bound["zat"], bound["zsp"]):
        assert ops.unbind(db, pid, commit=True).ok
    _publish(bound, "points")
    assert all(p["removed_at"] for p in store.tables["point"])
    assert store.tables["device_serves"] == []
    # with no point left to say where it is, no device is placed either
    assert store.tables["device"] == []


# --- device_serves -------------------------------------------------------------------


def _pt(device, owner, name, kind="equipment", removed=None):
    return {
        "device_id": device,
        "device_name": device.upper(),
        "owner_id": owner,
        "owner_name": name,
        "owner_kind": kind,
        "building_code": "B1",
        "removed_at": removed,
        "publish_no": 7,
    }


def _walk(up, down, hops, up_kind="equipment", down_kind="equipment"):
    return {
        "upstream_id": up,
        "upstream_name": up,
        "upstream_kind": up_kind,
        "upstream_class_label": "U",
        "upstream_building_code": "B1",
        "downstream_id": down,
        "downstream_name": down,
        "downstream_kind": down_kind,
        "downstream_class_label": "D",
        "downstream_building_code": "B1",
        "hops": hops,
        "path": f"{up} > {down}",
    }


def test_what_a_device_serves():
    equipment = [
        {"equipment_id": "ahu", "part_of_id": None},
        {"equipment_id": "fan", "part_of_id": "ahu"},
        {"equipment_id": "vav", "part_of_id": None},
        {"equipment_id": "eav", "part_of_id": None},
    ]
    entities = [{"entity_id": "ahu", "entity_name": "AHU-1", "class_label": "AHU"}]
    walked = [
        _walk("ahu", "vav", 1),
        _walk("ahu", "room", 2, down_kind="room"),
        _walk("vav", "room", 1, down_kind="room"),
        _walk("room", "eav", 1, up_kind="room"),
    ]
    points = [
        _pt("ctl", "ahu", "AHU-1"),
        _pt("ctl", "ahu", "AHU-1"),
        _pt("drive", "fan", "Fan"),
        _pt("box", "vav", "VAV"),
        _pt("box", "eav", "EAV"),
        _pt("box", "room", "room", kind="room"),
        _pt("old", "vav", "VAV", removed="2026-12-01"),
        {"device_id": None, "owner_id": "vav", "publish_no": 7},
    ]
    rows = publish_devices.serves(points, equipment, entities, walked)
    got = {(r["device_id"], r["item_id"], r["role"]): r for r in rows}
    assert len(got) == len(rows)  # one row per device, thing and role
    assert set(got) == {
        ("ctl", "ahu", "points"),
        ("ctl", "room", "supply"),
        ("drive", "fan", "points"),
        ("drive", "room", "supply"),  # the fan is a part of what feeds the room
        ("box", "vav", "points"),
        ("box", "eav", "points"),
        ("box", "room", "points"),
        ("box", "room", "supply"),
        ("box", "room", "exhaust"),
    }
    assert got["ctl", "ahu", "points"]["point_count"] == 2
    assert got["ctl", "ahu", "points"]["item_class_label"] == "AHU"
    drive = got["drive", "room", "supply"]
    assert (drive["via_name"], drive["hops"], drive["path"]) == ("Fan", 2, "ahu > room")
    assert got["box", "room", "exhaust"]["via_id"] == "eav"


def test_the_nearest_equipment_is_the_one_named():
    """One controller on an air handler and its box: the room is one link
    away, through the box."""
    rows = publish_devices.serves(
        [_pt("ctl", "ahu", "AHU"), _pt("ctl", "vav", "VAV")],
        [
            {"equipment_id": "ahu", "part_of_id": "vav"},
            {"equipment_id": "vav", "part_of_id": "ahu"},
        ],
        [],
        [_walk("ahu", "room", 2, down_kind="room"), _walk("vav", "room", 1, down_kind="room")],
    )
    (room,) = [r for r in rows if r["role"] == "supply"]  # and a circle of parts ends
    assert (room["via_id"], room["hops"]) == ("vav", 1)


def test_the_rooms_a_device_serves_are_published(bound):
    db, store = bound["db"], bound["store"]
    r = ops.relate(db, bound["vav"], "feeds", bound["room"], commit=True)
    assert r.ok, r.problems
    _publish(bound, "mechanical")
    _start(bound)
    rows = {(s["item_name"], s["role"]): s for s in store.tables["device_serves"]}
    assert set(rows) == {("VAV-201", "points"), ("Room 210", "supply")}
    assert rows["Room 210", "supply"]["hops"] == 1
    assert rows["Room 210", "supply"]["device_name"] == "VAV_201"


@pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
def test_against_a_real_clickhouse(bound):
    """Which devices serve a room, and what a device's newest value is, asked
    the way a reader asks."""
    db = bound["db"]
    assert ops.relate(db, bound["vav"], "feeds", bound["room"], commit=True).ok
    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/") or "plenum_test"
    store = clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username or "default", u.password or "", database
    )
    store.client.command(f"CREATE DATABASE IF NOT EXISTS `{database}`")
    bound["store"] = store
    try:
        _publish(bound, "spatial", "mechanical")
        _start(bound)
        q = store.client.query
        assert q(
            f"SELECT d.device_name, d.host, s.hops FROM `{database}`.device_serves s "
            f"JOIN `{database}`.device d ON d.device_id = s.device_id "
            "WHERE s.item_name = 'Room 210' ORDER BY s.hops"
        ).result_rows == [("VAV_201", "192.0.2.101", 1)]
        assert q(
            f"SELECT count() FROM `{database}`.point p "
            f"JOIN `{database}`.device d ON d.device_id = p.device_id"
        ).result_rows == [(2,)]
        assert q(f"SELECT count() FROM `{database}`.device").result_rows == [(7,)]
    finally:
        store.close()


def test_a_publish_that_never_had_devices_loads(bound):
    """Rows kept from before 0.48.1 name no device: the tables are there, empty."""
    db = bound["db"]
    _start(bound)
    with db.cursor() as cur:
        cur.execute("delete from published_row where table_name = 'device'")
        cur.execute(
            "update published_row set row = row - 'device_id' - 'device_name' "
            "where table_name = 'point'"
        )
    db.commit()
    bound["store"] = store = FakeStore()
    _publish(bound, "spatial")
    assert store.tables["device"] == [] and store.tables["device_serves"] == []
    assert len(store.tables["point"]) == 2
