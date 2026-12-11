"""Acquisition: nodes, connections, learned points, binding, the sample view
and the VOLTTRON config export. Against the synthetic Niagara export in
examples/; nothing here reaches a device."""

from __future__ import annotations

import json
from datetime import UTC
from pathlib import Path

from plenum import ops
from plenum.connectors.base import DiscoveredPoint
from plenum.connectors.volttron import device_configs

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "bacnet-device-table-sample.csv"


def test_read_device_table():
    from plenum.connectors.device_list import read_device_list

    dl = read_device_list(EXAMPLE)
    assert dl.layout == "device-table"
    by_name = {d.name: d for d in dl.rows}
    assert len(dl.rows) == 7  # folders are not devices
    assert by_name["AH_1"].address == "192.0.2.21" and by_name["AH_1"].group == "AHU"
    assert by_name["AH_1_SF_VFD"].address == "2010:3"
    assert by_name["PLANT_IO"].address == "2019:0x7F000001B4C2"
    assert by_name["VAV_201"].device_instance == 202201
    assert by_name["Level2_Router"].group == "Bacnet Routers"


def _node(db, code="node1"):
    r = ops.register_node(db, code, "Test node", host="192.0.2.5", commit=True)
    assert r.ok and r.committed
    return r


def test_set_node_changes_host_and_label(db):
    _node(db)
    r = ops.set_node(db, "node1", host="192.0.2.5/24", commit=True)
    assert r.ok and r.committed and r.after["host"] == "192.0.2.5/24"
    assert not ops.set_node(db, "node1", host="not-an-ip").ok
    assert not ops.set_node(db, "nope", label="x").ok
    assert {n.code: n.host for n in ops.nodes(db).nodes}["node1"] == "192.0.2.5/24"


def test_register_node_creates_source(db):
    r = _node(db)
    assert r.after["source"] == "volttron:node1"
    with db.cursor() as cur:
        cur.execute("select kind from source_system where code = 'volttron:node1'")
        assert cur.fetchone()[0] == "bms"
    dup = ops.register_node(db, "node1", commit=True)
    assert not dup.ok
    bad = ops.register_node(db, "Not Valid", commit=True)
    assert not bad.ok
    assert [n.code for n in ops.nodes(db).nodes] == ["node1"]


def test_import_connections_is_dry_run_by_default(db):
    _node(db)
    r = ops.import_devices(db, "node1", EXAMPLE, prefix="campus/bldg")
    assert r.created == 7 and not r.committed
    assert ops.connections(db).connections == []


def test_an_address_that_names_its_router_has_one(db, tmp_path):
    # a Plenum device list carries the router in the address; the import kept
    # it and still counted the device as having none (0.18.9)
    f = tmp_path / "devices.csv"
    f.write_text(
        "name,address,group,vendor,model,notes\n"
        "VFD-1,bacnet://192.0.2.37/3110105?dnet=31101&dadr=05,Drives,,,\n"
        "VFD-2,bacnet://192.0.2.37/3110106?dnet=31101&dadr=06,Drives,,,\n"
        "VFD-3,bacnet://unknown/3120101?dnet=31201&dadr=01,Drives,,,\n"
        "VFD-4,bacnet://192.0.2.38/3130101?dnet=31301&dadr=01,Drives,,,\n"
    )
    _node(db)
    r = ops.import_devices(db, "node1", f, prefix="campus/bldg", routers={31301: "192.0.2.99"})
    assert r.created == 4 and r.networks_seen == {31101: 2, 31201: 1, 31301: 1}
    assert r.route_unknown == 1
    (note,) = [n for n in r.notes if "router" in n]
    assert "1 device(s)" in note and "31201" in note and "31101" not in note
    ops.import_devices(
        db, "node1", f, prefix="campus/bldg", routers={31301: "192.0.2.99"}, commit=True
    )
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["VFD-1"].address == "bacnet://192.0.2.37/3110105?dnet=31101&dadr=05"
    assert not conns["VFD-1"].route_unknown and conns["VFD-3"].route_unknown
    # where the address and `routers` both name one, `routers` is the later word
    assert conns["VFD-4"].address == "bacnet://192.0.2.99/3130101?dnet=31301&dadr=01"


def test_import_connections(db):
    _node(db)
    r = ops.import_devices(db, "node1", EXAMPLE, prefix="campus/bldg", commit=True)
    assert r.committed and r.created == 7 and r.updated == 0
    assert r.route_unknown == 2 and r.networks_seen == {2010: 1, 2019: 1}
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["VAV_201"].device_path == "campus/bldg/VAV_201"
    assert conns["VAV_201"].group == "TerminalUnits"
    assert conns["VAV_201"].address == "bacnet://192.0.2.101/202201"
    assert conns["AH_1_SF_VFD"].address == "bacnet://unknown/201101?dnet=2010&dadr=03"
    assert conns["AH_1_SF_VFD"].route_unknown and not conns["VAV_201"].route_unknown
    assert conns["PLANT_IO"].address == "bacnet://unknown/2011?dnet=2019&dadr=7F000001B4C2"
    # a second import with the routers known updates, never duplicates
    again = ops.import_devices(
        db, "node1", EXAMPLE, prefix="campus/bldg", routers={2010: "192.0.2.41"}, commit=True
    )
    assert again.created == 0 and again.updated == 7 and again.route_unknown == 1
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["AH_1_SF_VFD"].address == "bacnet://192.0.2.41/201101?dnet=2010&dadr=03"
    assert not conns["AH_1_SF_VFD"].route_unknown
    # or the router is filled in on the device itself
    s = ops.set_connection(
        db, "PLANT_IO", address="bacnet://192.0.2.30/2011?dnet=2019&dadr=7F000001B4C2", commit=True
    )
    assert s.ok and s.after["address"].startswith("bacnet://192.0.2.30/")


def test_add_connection_validates(db):
    _node(db)
    bad = ops.add_connection(db, "node1", "bacnet", "X", "bacnet://192.0.2.9/1", "bad path/x")
    assert not bad.ok
    bad = ops.add_connection(db, "node1", "bacnet", "X", "http://192.0.2.9/1", "c/b/X")
    assert not bad.ok and "bacnet://" in bad.problems[0]
    bad = ops.add_connection(db, "node1", "bacnet", "X", "bacnet://192.0.2.9/1?dnet=5", "c/b/X")
    assert not bad.ok
    ok = ops.add_connection(
        db, "node1", "bacnet", "X", "bacnet://192.0.2.9/1", "c/b/X", commit=True
    )
    assert ok.ok and ok.committed and ok.after["device_instance"] == 1
    dup = ops.add_connection(
        db, "node1", "bacnet", "Y", "bacnet://192.0.2.9/1", "c/b/Y", commit=True
    )
    assert not dup.ok  # same address on the node
    # tuning: the kind's default, then a named profile
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["X"].tuning == "1 min" and conns["X"].interval_s == 60
    fast = ops.add_tuning(db, "bacnet", "15 s + COV", 15, use_cov=True, commit=True)
    assert fast.ok
    assert not ops.add_tuning(db, "bacnet", "15 s + COV", 15, commit=True).ok  # exists
    tuned = ops.set_connection(db, "X", tuning="15 s + COV", group="Misc", commit=True)
    assert tuned.ok and tuned.after["tuning_id"] == fast.id and tuned.after["group"] == "Misc"
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["X"].interval_s == 15 and conns["X"].use_cov is True
    # changing the profile changes the device; removing a used profile is refused
    assert ops.set_tuning(db, "15 s + COV", interval_s=20, commit=True).ok
    assert {c.label: c for c in ops.connections(db, "node1").connections}["X"].interval_s == 20
    assert not ops.remove_tuning(db, "15 s + COV", commit=True).ok
    # a profile of another kind cannot be assigned
    other = ops.add_tuning(db, "modbus", "slow", 300, commit=True)
    assert other.ok and not ops.set_connection(db, "X", tuning="slow", commit=True).ok
    # bulk assign
    y = ops.add_connection(
        db, "node1", "bacnet", "Y", "bacnet://192.0.2.10/2", "c/b/Y", commit=True
    )
    assert y.ok
    a = ops.assign_tuning(db, ["X", "Y"], "1 min", commit=True)
    assert a.ok and a.after["assigned"] == 2
    profiles = {t.name: t for t in ops.tuning_profiles(db, "bacnet").profiles}
    assert profiles["1 min"].connections == 2 and profiles["15 s + COV"].connections == 0
    assert ops.remove_tuning(db, "15 s + COV", commit=True).ok


LEARNED = [
    DiscoveredPoint("analogInput,1", "202201", "ZN-T", "number", "degreesFahrenheit"),
    DiscoveredPoint("analogValue,2", "202201", "ZN-T-SP", "number", "degreesFahrenheit", True),
    DiscoveredPoint("analogOutput,1", "202201", "DMPR-POS", "number", "percent", True),
    DiscoveredPoint(
        "binaryInput,1",
        "202201",
        "OCC",
        "bool",
        None,
        False,
        attributes={"enum_labels": ["Unocc", "Occ"]},
    ),
    DiscoveredPoint(
        "multiStateValue,1",
        "202201",
        "MODE",
        "enum",
        None,
        True,
        attributes={"enum_labels": ["Off", "Heat", "Cool"]},
    ),
]


def _imported(db):
    _node(db)
    ops.import_devices(db, "node1", EXAMPLE, prefix="campus/bldg", commit=True)


def test_import_skips_rows_that_clash_with_another_device(db):
    _node(db)
    # a device already there by another name, at the address VAV_201 will claim
    ops.add_connection(
        db, "node1", "bacnet", "OLD-201", "bacnet://192.0.2.101/202201", "old/OLD-201", commit=True
    )
    r = ops.import_devices(db, "node1", EXAMPLE, prefix="campus/bldg")
    assert r.ok and r.created == 6 and len(r.skipped) == 1
    assert r.skipped[0].startswith("VAV_201: address already belongs to OLD-201")
    # and a clash on device path alone is reported the same way
    ops.add_connection(
        db, "node1", "bacnet", "OTHER", "bacnet://192.0.2.250/9", "campus/bldg/VAV_202", commit=True
    )
    r = ops.import_devices(db, "node1", EXAMPLE, prefix="campus/bldg", commit=True)
    assert r.committed and r.created == 5 and len(r.skipped) == 2
    assert any(s.startswith("VAV_202: device path already belongs to OTHER") for s in r.skipped)


def test_remove_connection_drops_learned_points_keeps_bound(db):
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    dry = ops.remove_connection(db, "VAV_201")
    assert dry.ok and not dry.committed and dry.before["learned_points"] == 5
    assert len(ops.connections(db, "node1").connections) == 7
    r = ops.remove_connection(db, "VAV_201", commit=True)
    assert r.committed and r.before["bound_points"] == 5 and r.notes
    assert len(ops.connections(db, "node1").connections) == 6
    with db.cursor() as cur:
        cur.execute("select count(*) from connection_point")
        assert cur.fetchone()[0] == 0
        cur.execute("select count(*) from point where connection_point_id is null")
        assert cur.fetchone()[0] == 5


def test_learn_records_and_refreshes(db):
    _imported(db)
    r = ops.learn(db, "VAV_201", LEARNED, commit=True)
    assert r.ok and r.created == 5 and r.updated == 0 and r.missing == 0
    pts = ops.learned_points(db, "VAV_201").points
    assert [p.name for p in pts] == ["DMPR-POS", "MODE", "OCC", "ZN-T", "ZN-T-SP"]
    assert all(p.bound_to is None for p in pts)
    # a second learn without MODE marks it missing, keeps it
    r2 = ops.learn(db, "VAV_201", LEARNED[:4], commit=True)
    assert r2.updated == 4 and r2.missing == 1
    pts = {p.name: p for p in ops.learned_points(db, "VAV_201").points}
    assert pts["MODE"].missing and not pts["ZN-T"].missing
    assert ops.connections(db, "node1").connections  # learned_at is set
    with db.cursor() as cur:
        cur.execute("select enum_labels from connection_point where name = 'MODE'")
        assert cur.fetchone()[0] == ["Off", "Heat", "Cool"]


def test_bind_whole_controller_to_equipment(db):
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    bldg = ops.create(db, "Bldg", "rec:Building", parent=site, commit=True).target.id
    room = ops.create(db, "201", "rec:Room", parent=bldg, commit=True).target.id
    eq = ops.create_equipment(
        db, "VAV-201", "brick:Equipment", location=room, connection="VAV_201", commit=True
    )
    assert eq.ok and eq.target.curie == "brick:Equipment"
    with db.cursor() as cur:
        cur.execute(
            "select external_id, source_system from identifier where entity_id = %s",
            (eq.target.id,),
        )
        assert cur.fetchone() == ("campus/bldg/VAV_201", "volttron:node1")
        cur.execute("select equipment_id::text from connection where label = 'VAV_201'")
        assert cur.fetchone()[0] == eq.target.id
    dry = ops.bind_connection(db, "VAV_201", "VAV-201")
    assert dry.ok and not dry.committed and len(dry.points) == 5
    b = ops.bind_connection(db, "VAV_201", "VAV-201", commit=True)
    assert b.committed and len(b.points) == 5
    topics = sorted(p.external_id for p in b.points)
    assert topics[0] == "campus/bldg/VAV_201/DMPR-POS"
    assert {c.label: c for c in ops.connections(db, "node1").connections}[
        "VAV_201"
    ].bound_points == 5
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from relationship where subject_id = %s and predicate = 'hasPoint'",
            (eq.target.id,),
        )
        assert cur.fetchone()[0] == 5
        cur.execute("select count(*) from point where equipment_id = %s", (eq.target.id,))
        assert cur.fetchone()[0] == 5
    # nothing left to bind
    again = ops.bind_connection(db, "VAV_201", "VAV-201", commit=True)
    assert not again.ok
    # unbind one: the learned point stays, the model point goes
    zn = next(p for p in b.points if p.name == "ZN-T")
    u = ops.unbind(db, zn.id, commit=True)
    assert u.ok and u.committed
    pts = {p.name: p for p in ops.learned_points(db, "VAV_201").points}
    assert pts["ZN-T"].bound_to is None and pts["OCC"].bound_to is not None


def test_bind_disambiguates_topics_that_collide(db):
    _imported(db)
    # two objects whose names differ only in characters the topic drops, plus one exact twin
    pts = LEARNED[:1] + [
        DiscoveredPoint("analogValue,7", "202201", "ZN T", "number", "degreesFahrenheit"),
        DiscoveredPoint("binaryValue,7", "202201", "ZN-T", "bool", None),
    ]
    ops.learn(db, "VAV_201", pts, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    r = ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    assert r.ok and r.committed
    with db.cursor() as cur:
        cur.execute("select topic from point order by topic")
        topics = [t for (t,) in cur.fetchall()]
    # "ZN T" sanitizes to ZN_T on its own; the exact twin "ZN-T" (a BV) gets its object appended
    assert set(topics) == {
        "campus/bldg/VAV_201/ZN-T",
        "campus/bldg/VAV_201/ZN_T",
        "campus/bldg/VAV_201/ZN-T_BV7",
    }


def test_bind_one_point_to_a_location(db):
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    room = ops.create(db, "201", "rec:Room", parent=site, commit=True).target.id
    zn = next(p for p in ops.learned_points(db, "VAV_201").points if p.name == "ZN-T")
    b = ops.bind(db, zn.id, room, name="Zone temp", commit=True)
    assert b.ok and b.target.id == room and b.points[0].name == "Zone temp"
    with db.cursor() as cur:
        cur.execute(
            "select location_id::text, equipment_id from point where id = %s", (b.points[0].id,)
        )
        assert cur.fetchone() == (room, None)
    twice = ops.bind(db, zn.id, room, commit=True)
    assert not twice.ok  # already bound
    wrong = ops.bind(db, zn.id, "nowhere", commit=True)
    assert not wrong.ok


def _historian_rows(db, topic, values):
    with db.cursor() as cur:
        cur.execute(
            "insert into volttron.topics (topic_name) values (%s) returning topic_id", (topic,)
        )
        tid = cur.fetchone()[0]
        for ts, v in values:
            cur.execute(
                "insert into volttron.data (ts, topic_id, value_string) values (%s, %s, %s)",
                (ts, tid, json.dumps(v)),
            )
    db.commit()


def test_sample_view_types_historian_values(db):
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    with db.cursor() as cur:
        cur.execute("delete from volttron.data; delete from volttron.topics")
    db.commit()
    _historian_rows(
        db,
        "campus/bldg/VAV_201/ZN-T",
        [("2026-01-01 10:00:00", 72.5), ("2026-01-01 10:01:00", 72.75)],
    )
    _historian_rows(db, "campus/bldg/VAV_201/OCC", [("2026-01-01 10:00:00", True)])
    _historian_rows(db, "campus/bldg/VAV_201/MODE", [("2026-01-01 10:00:00", "Heat")])
    _historian_rows(
        db, "campus/bldg/OTHER/X", [("2026-01-01 10:00:00", 1)]
    )  # unbound: not a sample
    with db.cursor() as cur:
        cur.execute(
            "select e.name, s.value_num, s.value_bool, s.value_text, s.ts "
            "from sample s join entity e on e.id = s.point_id order by e.name, s.ts"
        )
        rows = cur.fetchall()
    assert [(r[0], r[1], r[2], r[3]) for r in rows] == [
        ("MODE", None, None, "Heat"),
        ("OCC", None, True, None),
        ("ZN-T", 72.5, None, None),
        ("ZN-T", 72.75, None, None),
    ]
    assert rows[0][4].tzinfo is not None  # naive UTC in the historian, aware out of the view
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["VAV_201"].last_sample_at.isoformat().startswith("2026-01-01T10:01:00")
    node = ops.nodes(db).nodes[0]
    assert node.bound_points == 5 and node.samples_24h == 0  # 2026-01-01 is not within 24h
    # Home asks without the day's count (0.28.2): the same answer from the newest sample
    quick = ops.nodes(db, count=False).nodes[0]
    assert quick.samples_24h is None and not quick.sampling and not node.sampling
    assert quick.last_sample_at == node.last_sample_at


def test_partition_maintenance(db):
    m = ops.maintain(db, days_ahead=2, keep_days=30)
    assert m.partitions_dropped == 0
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from pg_inherits i join pg_class c on c.oid = i.inhrelid "
            "join pg_class p on p.oid = i.inhparent where p.relname = 'data' "
            "and c.relname ~ '^data_\\d{8}$'"
        )
        assert cur.fetchone()[0] >= 4  # yesterday .. +2 at least
        cur.execute("select volttron_drop_partitions_before(current_date + 30)")
        assert cur.fetchone()[0] >= 4
    db.commit()
    assert ops.maintain(db, days_ahead=7).partitions_created >= 9


def test_volttron_config_export(db, tmp_path):
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    ops.add_tuning(
        db, "bacnet", "1 min + COV", 60, use_cov=True, config={"max_per_request": 12}, commit=True
    )
    ops.set_connection(db, "VAV_201", tuning="1 min + COV", commit=True)
    mem = device_configs(db, "node1", timezone="America/Los_Angeles")
    assert [d.device_path for d in mem.devices] == ["campus/bldg/VAV_201"]
    assert len(mem.skipped) == 6  # enabled, nothing bound
    r = ops.export_volttron_config(db, "node1", tmp_path, timezone="America/Los_Angeles")
    cfg = json.loads((tmp_path / "devices" / "campus/bldg/VAV_201").read_text())
    assert cfg["driver_type"] == "bacnet" and cfg["interval"] == 60
    # the historian captures /all; the 2.0 driver publishes /multi unless told otherwise
    assert cfg["publish_depth_first_all"] is True and cfg["publish_depth_first_multi"] is False
    assert cfg["all_publish_interval"] == 60
    assert cfg["driver_config"]["device_address"] == "192.0.2.101"
    assert cfg["driver_config"]["local_interface"] == "192.0.2.5/32"  # the node's host
    assert "router_address" not in cfg["driver_config"]
    assert cfg["driver_config"]["device_id"] == 202201
    assert cfg["driver_config"]["max_per_request"] == 12  # from the profile's config
    # the driver batch-reads whatever this says: Plenum does not send it (0.18.9),
    # a profile cannot carry it, and one put there by hand is left out
    assert "use_read_multiple" not in cfg["driver_config"]
    off = {"use_read_multiple": False}
    refused = ops.add_tuning(db, "bacnet", "single reads", 60, config=off, commit=True)
    assert not refused.ok and "does nothing with this setting" in refused.problems[0]
    assert not ops.set_tuning(db, "1 min + COV", config=off, commit=True).ok
    assert ops.set_tuning(db, "1 min + COV", config={"max_per_request": 8}, commit=True).ok
    with db.cursor() as cur:
        cur.execute(
            "update tuning_profile set config = config || %s::jsonb where name = '1 min + COV'",
            (json.dumps(off),),
        )
    db.commit()
    (dev,) = device_configs(db, "node1", timezone="America/Los_Angeles").devices
    assert "use_read_multiple" not in dev.config["driver_config"]
    assert dev.config["driver_config"]["max_per_request"] == 8
    assert cfg["registry_config"] == "config://registry/campus/bldg/VAV_201.csv"
    reg = (tmp_path / "registry" / "campus/bldg/VAV_201.csv").read_text().splitlines()
    assert reg[0].startswith("Point Name,Volttron Point Name,Units,Unit Details,BACnet Object Type")
    assert "ZN-T,ZN-T,°F,,analogInput,presentValue,FALSE,1,,,TRUE" in reg  # the unit of the list
    assert "ZN-T-SP,ZN-T-SP,°F,,analogValue,presentValue,TRUE,2,,,TRUE" in reg
    script = (tmp_path / "push.sh").read_text()
    assert 'vctl config store platform.driver devices/campus/bldg/VAV_201 "$here/devices/' in script
    assert "bacnet-routes.json" in script and r.script.endswith("push.sh")
    assert json.loads((tmp_path / "bacnet-routes.json").read_text()) == {}  # no routed device bound
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["VAV_201"].pushed_at is not None and conns["AH_1"].pushed_at is None
    # disabling a pushed device withdraws its config on the next export
    ops.set_connection(db, "VAV_201", enabled=False, commit=True)
    r2 = ops.export_volttron_config(db, "node1", tmp_path)
    assert r2.deleted == ["campus/bldg/VAV_201"] and r2.devices == []
    assert (
        "vctl config delete platform.driver devices/campus/bldg/VAV_201"
        in (tmp_path / "push.sh").read_text()
    )


def test_learn_devices_runs_the_set_and_reports_each(db, monkeypatch):
    import sys

    from plenum.connectors import bacnet_learn

    sys.path.insert(0, str(Path(__file__).parent))
    from test_bacnet_learn import FakeApp

    _imported(db)
    monkeypatch.setattr(bacnet_learn, "_make_app", lambda target: FakeApp())
    # VAV_201 is the device the fake answers for; the others get "unknown-object";
    # AH_1_SF_VFD has no router yet
    r = ops.learn_devices(db, node="node1", limit=3)
    assert r.requested == 7 and len(r.results) == 3 and len(r.remaining) == 4
    assert not r.committed  # dry run
    r = ops.learn_devices(db, connections=["VAV_201", "AH_1_SF_VFD", "nope"], commit=True)
    assert r.learned == 1 and r.failed == 2 and r.committed
    by = {x["connection"]: x for x in r.results}
    assert by["VAV_201"]["ok"] and by["VAV_201"]["created"] == 3
    assert "router" in by["AH_1_SF_VFD"]["problem"]
    assert not by["nope"]["ok"]
    r = ops.learn_devices(db, node="node1", unlearned_only=True)
    assert r.requested == 6  # VAV_201 is learned now


def test_learn_device_needs_router_for_routed_address(db):
    _imported(db)
    r = ops.learn_device(db, "AH_1_SF_VFD")
    assert not r.ok and "router" in r.problems[0]


def test_routed_device_config_carries_the_router(db, tmp_path):
    _imported(db)
    ops.set_connection(
        db, "AH_1_SF_VFD", address="bacnet://192.0.2.41/201101?dnet=2010&dadr=03", commit=True
    )
    ops.learn(db, "AH_1_SF_VFD", LEARNED[:1], commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "SF-VFD", location=site, connection="AH_1_SF_VFD", commit=True)
    ops.bind_connection(db, "AH_1_SF_VFD", eq.target.id, commit=True)
    mem = device_configs(db, "node1")
    cfg = mem.devices[0].config["driver_config"]
    assert cfg["device_address"] == "2010:3" and cfg["router_address"] == "192.0.2.41"
    assert cfg["dnet"] == 2010 and mem.routers == {2010: "192.0.2.41"}
    ops.export_volttron_config(db, "node1", tmp_path)
    assert json.loads((tmp_path / "bacnet-routes.json").read_text()) == {"2010": "192.0.2.41"}


def test_removing_an_equipment_takes_its_point_entities(db):
    """0.6.1: the points' entity rows (and the topic identifier each holds)
    go with the equipment, so the same controller can be bound again."""
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    assert len(ops.bind_connection(db, "VAV_201", eq.target.id, commit=True).points) == 5
    r = ops.remove(db, eq.target.id, commit=True)
    assert r.ok and r.descendants == 5
    with db.cursor() as cur:
        cur.execute("select count(*) from entity where kind in ('point', 'equipment')")
        assert cur.fetchone()[0] == 0
        cur.execute("select count(*) from identifier where external_id like 'campus/bldg/VAV_201%'")
        assert cur.fetchone()[0] == 0
    # the learned points are free again, and binding them again works
    assert all(p.bound_to is None for p in ops.learned_points(db, "VAV_201").points)
    eq2 = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    again = ops.bind_connection(db, "VAV_201", eq2.target.id, commit=True)
    assert again.ok and len(again.points) == 5, again.problems


def test_a_point_row_never_outlives_its_entity_or_the_reverse(db):
    """Migration 0019: whichever way a point row goes, its entity goes too."""
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    with db.cursor() as cur:
        cur.execute("delete from equipment where id = %s", (eq.target.id,))  # not through ops
        cur.execute("select count(*) from entity where kind = 'point'")
        assert cur.fetchone()[0] == 0
    db.rollback()


def test_ping_reports_each_device(db, monkeypatch):
    import sys

    from plenum.connectors import bacnet_learn

    sys.path.insert(0, str(Path(__file__).parent))
    from test_bacnet_learn import FakeApp

    class PingApp(FakeApp):
        async def read_property(self, dest, objid, prop):
            if str(objid) == "device,202201" and prop == "object-name":
                return "VAV_201"
            return await super().read_property(dest, objid, prop)

    _imported(db)
    apps = []
    monkeypatch.setattr(
        bacnet_learn, "_make_app", lambda target: apps.append(PingApp()) or apps[-1]
    )
    r = ops.ping_devices(db, ["VAV_201", "VAV_202", "AH_1_SF_VFD", "nope"])
    assert r.ok and r.requested == 4 and r.answered == 1 and r.failed == 3
    by = {x["connection"]: x for x in r.results}
    assert by["VAV_201"]["ok"] and by["VAV_201"]["ms"] is not None
    assert "VAV_201" in by["VAV_201"]["detail"]
    assert not by["VAV_202"]["ok"] and "no answer" in by["VAV_202"]["detail"]
    assert "router" in by["AH_1_SF_VFD"]["detail"]  # never sent: no router to send it to
    assert not by["nope"]["ok"] and by["nope"]["id"] is None
    assert len(apps) == 1 and apps[0].closed  # one local port for the run
    with db.cursor() as cur:  # the model is untouched: nothing learned
        cur.execute("select count(*) from connection_point")
        assert cur.fetchone()[0] == 0
    db.rollback()
    # each answer became the device's status
    st = {c.label: c for c in ops.connections(db, "node1").connections}
    assert st["VAV_201"].status == "ok" and "answered" in st["VAV_201"].status_detail
    assert st["VAV_202"].status == "fail" and "no answer" in st["VAV_202"].status_detail
    assert st["AH_1_SF_VFD"].status == "fail" and "router" in st["AH_1_SF_VFD"].status_detail
    assert st["AH_1"].status == "unknown"  # never asked
    ops.set_connection(db, "VAV_201", enabled=False, commit=True)
    assert {c.label: c for c in ops.connections(db, "node1").connections}[
        "VAV_201"
    ].status == "disabled"


def test_device_status_reads_polling_before_the_last_check():
    from datetime import UTC, datetime, timedelta

    from plenum.ops.acquisition import device_status

    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    ago = lambda s: now - timedelta(seconds=s)  # noqa: E731
    # nothing known
    assert device_status(True, 0, 60, None, None, None, None, now)[0] == "unknown"
    assert device_status(False, 5, 60, ago(10), True, "x", ago(5), now)[0] == "disabled"
    # not polled (nothing bound): the last ping or learn decides
    assert device_status(True, 0, 60, None, True, "answered", ago(900), now) == (
        "ok",
        "answered",
        ago(900),
    )
    assert device_status(True, 0, 60, None, False, "no answer", ago(5), now)[0] == "fail"
    # bound but never sampled (config not pushed yet): still the last check
    assert device_status(True, 5, 60, None, True, "answered", ago(5), now)[0] == "ok"
    # polled: samples within 3 intervals are ok, even after a failed ping
    assert device_status(True, 5, 60, ago(170), False, "no answer", ago(100), now)[0] == "ok"
    # gone quiet: fail, whatever a ping said before or since
    s, why, at = device_status(True, 5, 60, ago(3600), True, "answered", ago(7200), now)
    assert s == "fail" and "no samples for 60 min" in why and at == ago(3600)
    s, why, _ = device_status(True, 5, 60, ago(3600), True, "answered", ago(30), now)
    assert s == "fail" and "it answered Plenum since" in why


def test_a_learn_sets_the_status_too(db, monkeypatch):
    import sys

    from plenum.connectors import bacnet_learn

    sys.path.insert(0, str(Path(__file__).parent))
    from test_bacnet_learn import FakeApp

    _imported(db)
    monkeypatch.setattr(bacnet_learn, "_make_app", lambda target: FakeApp())
    assert ops.learn_device(db, "VAV_201", commit=True).ok
    assert not ops.learn_device(db, "VAV_202", commit=True).ok
    st = {c.label: c for c in ops.connections(db, "node1").connections}
    assert st["VAV_201"].status == "ok" and st["VAV_201"].status_detail == "learned 3 point(s)"
    assert st["VAV_202"].status == "fail" and "did not answer" in st["VAV_202"].status_detail


# --- 0.18.10: a device point's object, and whether a model point is sampled ---


def test_object_tag_is_the_short_form_people_say():
    from plenum.ops.acquisition import object_tag

    # BACnet learn spells the type with hyphens, Distech REST in camel case
    assert object_tag("bacnet", "analog-value,1") == "AV1"
    assert object_tag("distech-rest", "analogValue,1") == "AV1"
    assert object_tag("bacnet", "binary-input,3") == "BI3"
    assert object_tag("distech-rest", "multiStateValue,12") == "MSV12"
    assert object_tag("bacnet", "analog-output, 007") == "AO7"
    # a Modbus point: its table and address, not its register-map name
    assert (
        object_tag("modbus", "kW_Total", {"table": "holding_register", "address": 100}) == "HR100"
    )
    assert object_tag("modbus", "Run", {"table": "coil", "address": 5}) == "C5"
    assert object_tag("modbus", "kW_Total", None) is None
    # nothing is made up for an identifier that is not a type and an instance
    assert object_tag("jasper", "/points/zn-t") is None
    assert object_tag("bacnet", "proprietary-900,1") is None
    assert object_tag("bacnet", None) is None


def test_learned_points_and_names_carry_the_object(db):
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    pts = {p.name: p for p in ops.learned_points(db, "VAV_201").points}
    assert {n: p.object for n, p in pts.items()} == {
        "ZN-T": "AI1",
        "ZN-T-SP": "AV2",
        "DMPR-POS": "AO1",
        "OCC": "BI1",
        "MODE": "MSV1",
    }
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, commit=True)
    named = ops.suggest_point_names(db, eq.target.id, [pts["ZN-T"].id, pts["MODE"].id])
    assert [p.object for p in named.points] == ["AI1", "MSV1"]


def test_point_sampling_states():
    from datetime import datetime, timedelta

    from plenum.ops.acquisition import point_sampling

    now = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    ago = lambda s: now - timedelta(seconds=s)  # noqa: E731
    assert point_sampling(False, None, None, None, now) == ("unbound", "not bound to a device")
    assert point_sampling(True, True, 60, None, now) == (
        "never",
        "no samples yet (polled every 60 s)",
    )
    assert point_sampling(True, True, 60, ago(45), now) == ("ok", "sampling, every 60 s")
    # the device's rule: three poll intervals quiet is not sampling
    assert point_sampling(True, True, 60, ago(180), now)[0] == "ok"
    assert point_sampling(True, True, 60, ago(840), now) == (
        "stale",
        "not sampling: last sample 14 min ago (polled every 60 s)",
    )
    assert point_sampling(True, True, 300, ago(840), now)[0] == "ok"
    assert point_sampling(True, False, 60, ago(30), now)[0] == "disabled"
    assert point_sampling(True, False, 60, None, now)[0] == "disabled"
    # a sync source's point is not judged by how old its newest sample is (0.30.8)
    assert point_sampling(True, True, 900, ago(2 * 86400), now, synced=True) == (
        "synced",
        "sent by its source; newest sample 2 d ago",
    )
    assert point_sampling(True, True, 900, None, now, synced=True)[0] == "synced"
    assert point_sampling(True, False, 900, ago(60), now, synced=True)[0] == "disabled"


def test_a_point_says_whether_it_is_sampled_and_since_when(db):
    from datetime import datetime, timedelta

    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    bound = ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    ids = {p.name: p.id for p in bound.points}
    with db.cursor() as cur:
        cur.execute("delete from volttron.data; delete from volttron.topics")
    db.commit()
    now = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    first = now - timedelta(hours=3)
    _historian_rows(
        db,
        "campus/bldg/VAV_201/ZN-T",
        [(first, 71.0), (now - timedelta(minutes=30), 72.0), (now - timedelta(seconds=20), 72.5)],
    )
    _historian_rows(db, "campus/bldg/VAV_201/OCC", [(first, True)])

    def point(name):
        return ops.tree(db, ids[name], 0).roots[0].point

    zn = point("ZN-T")
    assert zn["sampling"] == "ok" and zn["sampling_why"] == "sampling, every 60 s"
    assert zn["historian_id"] is None  # a device holds no history: nothing is filled in
    assert zn["first_ts"].replace(tzinfo=None) == first
    assert zn["last_ts"].replace(tzinfo=None) == now - timedelta(seconds=20)
    assert zn["object"] == "AI1" and zn["interval_s"] == 60
    occ = point("OCC")  # it has history, and none lately
    assert occ["sampling"] == "stale" and "last sample 3 h ago" in occ["sampling_why"]
    assert occ["first_ts"] == occ["last_ts"]
    mode = point("MODE")  # bound, never sampled
    assert mode["sampling"] == "never" and mode["first_ts"] is None
    # a point read from no device
    ops.unbind(db, ids["DMPR-POS"], commit=True)
    assert ops.set_connection(db, "VAV_201", enabled=False, commit=True).ok
    assert point("ZN-T")["sampling"] == "disabled"


def test_a_devices_newest_sample_is_found_across_days_and_points(db):
    """0.28.1 (migration 0065): the newest sample is read from each topic's
    index, not by reading every sample. Same answer as before."""
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    with db.cursor() as cur:
        cur.execute("delete from volttron.data; delete from volttron.topics")
    db.commit()
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["VAV_201"].last_sample_at is None  # bound, never sampled
    # the newest is on another day, and another point, than the first
    _historian_rows(
        db,
        "campus/bldg/VAV_201/ZN-T",
        [("2026-01-01 10:00:00", 72.5), ("2026-01-03 08:00:00", 71.0)],
    )
    _historian_rows(db, "campus/bldg/VAV_201/OCC", [("2026-01-04 23:59:00", True)])
    _historian_rows(db, "campus/bldg/OTHER/X", [("2026-02-01 00:00:00", 1)])  # not this device's
    conns = {c.label: c for c in ops.connections(db, "node1").connections}
    assert conns["VAV_201"].last_sample_at.isoformat().startswith("2026-01-04T23:59:00")
    assert all(c.last_sample_at is None for label, c in conns.items() if label != "VAV_201")
    assert ops.nodes(db).nodes[0].last_sample_at == conns["VAV_201"].last_sample_at


def test_a_node_is_sampling_when_its_newest_sample_is_within_a_day(db):
    """0.28.2: Home asks whether a node is sampling without counting a day
    of samples. The answer is the count's: some, or none."""
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    ops.maintain(db)  # today's partition
    with db.cursor() as cur:
        cur.execute("delete from volttron.data; delete from volttron.topics")
        cur.execute("select (now() at time zone 'UTC') - interval '1 hour'")
        recent = cur.fetchone()[0]
    db.commit()
    _historian_rows(db, "campus/bldg/VAV_201/ZN-T", [(recent, 72.5)])
    counted = ops.nodes(db).nodes[0]
    quick = ops.nodes(db, count=False).nodes[0]
    assert counted.samples_24h == 1 and counted.sampling
    assert quick.samples_24h is None and quick.sampling
    assert not [a for a in ops.home(db).attention if "no samples in 24 hours" in a.text]
