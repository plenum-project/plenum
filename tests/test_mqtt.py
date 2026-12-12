"""0.31.0: MQTT sources. Plenum listens to a broker, reads each message by
the source's layout, lists the values it sees, and keeps the samples of the
ones a person bound. The building is test_points' world; the broker, where a
test needs one, is a real Mosquitto started for the test."""

import datetime as dt
import json
import shutil
import socket
import subprocess
import time

import pytest

from plenum import keystore, ops
from plenum.ops import credentials as creds
from plenum.ops import mqtt, sync
from tests.test_point_data import _clear
from tests.test_points import BRICK_POINTS, ZAT, world  # noqa: F401  (fixture)

assert BRICK_POINTS

UP = "application/7c1e/device/a1b2c3d400000001/event/up"


def _up(water=1204, time_="2026-12-11T20:56:01.123456789+00:00", name="Meter 1", **more):
    doc = {
        "deviceInfo": {"applicationName": "Water meters", "deviceName": name},
        "fPort": 85,
        "data": "AXVkA8g=",
        "object": {"water": water, "battery": 98, "temperature": 21.5, "leak": False, **more},
    }
    if time_:
        doc["time"] = time_
    return json.dumps(doc).encode()


LORA, _ = mqtt.check_layout("lorawan-uplink")


# --- reading one message ---------------------------------------------------------------


def test_an_uplink_is_read_as_its_values_with_the_device_its_group_and_its_time():
    got = {r.name: r for r in mqtt.read_message(LORA, UP, _up())}
    assert set(got) == {"water", "battery", "temperature", "leak"}  # not fPort, not data
    r = got["water"]
    assert (r.group, r.device, r.device_name) == ("Water meters", "a1b2c3d400000001", "Meter 1")
    assert (r.value, r.kind, r.external_id) == (1204, "number", "a1b2c3d400000001/water")
    assert sync._when(r.ts) == dt.datetime(2026, 12, 11, 20, 56, 1, 123456)
    assert got["leak"].kind == "bool" and got["temperature"].value == 21.5


def test_a_message_with_no_time_or_one_that_cannot_be_read_is_stamped_on_arrival():
    assert mqtt.read_message(LORA, UP, _up(time_=None))[0].ts is None
    assert mqtt.read_message(LORA, UP, _up(time_="yesterday"))[0].ts is None


def test_json_at_the_top_level_and_values_inside_values():
    layout, problems = mqtt.check_layout(
        {"kind": "json", "device_part": 2, "time_at": "ts", "name_at": "label"}
    )
    assert not problems
    doc = {"ts": 1797022561, "label": "AHU 3", "sat": 12.5, "fan": {"speed": 40, "on": True}}
    got = {
        r.name: r.value
        for r in mqtt.read_message(layout, "plant/ahu3/state", json.dumps(doc).encode())
    }
    assert got == {
        "sat": 12.5,
        "fan.speed": 40,
        "fan.on": True,
    }  # the time and the name are not values
    r = mqtt.read_message(layout, "plant/ahu3/state", json.dumps(doc).encode())[0]
    assert (r.device, r.device_name, r.group) == ("ahu3", "AHU 3", "")


def test_one_value_per_topic():
    layout, _ = mqtt.check_layout("value")
    (r,) = mqtt.read_message(layout, "plant/ahu3/sat", b"12.5")
    assert (r.device, r.name, r.value, r.kind) == ("plant/ahu3", "sat", 12.5, "number")
    (r,) = mqtt.read_message(layout, "plant/ahu3/mode", b"cooling")
    assert (r.value, r.kind) == ("cooling", "string")
    (r,) = mqtt.read_message(layout, "plant/ahu3/on", b"true")
    assert (r.value, r.kind) == (True, "bool")


def _read(layout, topic, doc):
    return mqtt.read_message(layout, topic, json.dumps(doc).encode())


def test_a_list_of_records_with_a_name_and_a_value_is_read():
    # what a building system publishes for the points it was told to: a list,
    # one record a point. A unit in a record is not a value.
    layout, _ = mqtt.check_layout({"kind": "json", "device_part": 2, "values_at": "sensors"})
    doc = {
        "sensors": [
            {"id": "sat", "value": 12.5, "unit": "degC"},
            {"id": "fan-on", "value": True},
            {"id": "mode", "value": "cooling"},
            {"id": "broken", "value": None},
            "not a record",
        ]
    }
    got = {r.name: (r.value, r.kind, r.device) for r in _read(layout, "plant/ahu3/state", doc)}
    assert got == {
        "sat": (12.5, "number", "ahu3"),
        "fan-on": (True, "bool", "ahu3"),
        "mode": ("cooling", "string", "ahu3"),
    }
    # read from the top level, the list's own name comes first
    top, _ = mqtt.check_layout("json")
    assert [r.name for r in _read(top, "plant/ahu3", doc)] == [
        "sensors.sat",
        "sensors.fan-on",
        "sensors.mode",
    ]
    # the other names a record may go by
    doc = [{"name": "a", "val": 1}, {"point": "b", "v": 2}, {"tag": 7, "value": 3}]
    assert {r.name: r.value for r in _read(top, "plant/ahu3", doc)} == {"a": 1, "b": 2, "7": 3}


def test_a_record_carries_the_time_it_was_measured():
    top, _ = mqtt.check_layout({"kind": "json", "time_at": "sent"})
    # one point's readings over time: the list names the value
    doc = {
        "sent": "2026-12-11T10:31:00Z",
        "sat": [
            {"ts": "2026-12-11T10:00:00Z", "value": 12.5},
            {"ts": "2026-12-11T10:15:00Z", "value": 12.75},
            {"ts": "no time at all", "value": 13.0},
        ],
    }
    assert [(r.name, r.value, r.ts) for r in _read(top, "plant/ahu3", doc)] == [
        ("sat", 12.5, "2026-12-11T10:00:00Z"),
        ("sat", 12.75, "2026-12-11T10:15:00Z"),
        ("sat", 13.0, "2026-12-11T10:31:00Z"),  # the message's time stands in
    ]
    # the message itself a list, with a number for the time
    doc = [{"id": "sat", "t": 1797022561, "v": 1}, {"id": "sat", "t": 1797023461, "v": 2}]
    assert [(r.name, r.ts) for r in _read(top, "plant/ahu3", doc)] == [
        ("sat", 1797022561),
        ("sat", 1797023461),
    ]
    # nothing names it: it is the topic's value
    doc = [{"time": "2026-12-11T10:00:00Z", "value": 4}]
    (r,) = _read(top, "plant/ahu3/sat", doc)
    assert (r.device, r.name, r.value) == ("plant/ahu3/sat", "value", 4)


def test_a_record_with_no_value_of_its_own_is_a_thing_with_values():
    top, _ = mqtt.check_layout("json")
    doc = {
        "equip": [
            {"name": "ahu1", "time": "2026-12-11T10:00:00Z", "sat": 12.5, "fan": {"speed": 40}},
            {"name": "ahu2", "sat": 13.0},
            {"sat": 14.0},
        ]
    }
    assert [(r.name, r.value, r.ts) for r in _read(top, "plant", doc)] == [
        ("equip.ahu1.sat", 12.5, "2026-12-11T10:00:00Z"),
        ("equip.ahu1.fan.speed", 40, "2026-12-11T10:00:00Z"),
        ("equip.ahu2.sat", 13.0, None),
        ("equip.2.sat", 14.0, None),  # named by its place, as a list of plain values is
    ]
    # past the sixteenth, a place names nothing
    doc = {"rows": [{"x": i} for i in range(20)]}
    assert len(_read(top, "plant", doc)) == 16


def test_a_long_list_is_read_up_to_its_limits():
    top, _ = mqtt.check_layout("json")
    # many readings of one value are all read
    doc = [{"id": "sat", "t": 1797022561 + i, "v": i} for i in range(mqtt.MAX_RECORDS + 10)]
    assert len(_read(top, "plant/ahu3", doc)) == mqtt.MAX_RECORDS
    # many different values: as many as one message may hold
    doc = [{"id": f"p{i}", "value": i} for i in range(mqtt.MAX_VALUES + 10)]
    assert len(_read(top, "plant/ahu3", doc)) == mqtt.MAX_VALUES


def test_the_readings_in_one_message_are_each_a_sample():
    top, _ = mqtt.check_layout("json")
    c = mqtt.Collector(top)
    c.bound.add(("", "plant/ahu3/sat"))
    doc = [
        {"id": "sat", "ts": "2026-12-11T10:00:00Z", "value": 12.5},
        {"id": "sat", "ts": "2026-12-11T10:15:00Z", "value": 12.75},
        {"id": "rat", "ts": "2026-12-11T10:15:00Z", "value": 21.0},
    ]
    c.on_message("plant/ahu3", json.dumps(doc).encode(), dt.datetime.now(dt.UTC))
    got = c.drain()
    assert [p["id"] for p in got["points"]] == ["plant/ahu3/sat", "plant/ahu3/rat"]
    assert got["samples"] == [
        {
            "group": "",
            "id": "plant/ahu3/sat",
            "samples": [["2026-12-11T10:00:00Z", 12.5], ["2026-12-11T10:15:00Z", 12.75]],
        }
    ]
    assert got["counts"] == {"messages": 1, "unreadable": 0, "unbound": 1}


@pytest.mark.parametrize(
    ("topic", "payload", "why"),
    [
        (UP, b"\xff\xfe", "not text"),
        (UP, b"21.5", "not a JSON object or a list of records"),
        (UP, b"{not json", "not JSON"),
        (UP, b'{"data": "AXVk"}', "no values at 'object'"),  # an uplink nothing decoded
        (UP, b'{"object": {"raw": [{"a": null}, 7]}}', "no values in it"),
        ("a/b", _up(), "its topic has no part 4"),
        (UP, b"x" * (mqtt.MAX_MESSAGE + 1), "larger than"),
    ],
)
def test_a_message_the_layout_does_not_fit_says_why(topic, payload, why):
    with pytest.raises(mqtt.Unreadable, match=why):
        mqtt.read_message(LORA, topic, payload)


def test_topics_and_layouts_are_checked():
    assert mqtt.check_topic("application/+/device/+/event/up") is None
    assert mqtt.check_topic("site/#") is None
    assert "comes last" in mqtt.check_topic("site/#/x")
    assert "stands alone" in mqtt.check_topic("site/a+/x")
    assert "broker's own" in mqtt.check_topic("$SYS/#")
    assert mqtt.check_topic("")
    assert mqtt.check_layout("nope")[1]
    assert mqtt.check_layout({"kind": "json", "device_part": 0})[1]
    assert mqtt.check_layout({"kind": "json", "values_at": "a b"})[1]
    assert not mqtt.check_layout({"kind": "json", "values_at": "payload.fields"})[1]


# --- a source, in Postgres ---------------------------------------------------------------


@pytest.fixture
def key(world, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(tmp_path / "keys" / "master.key"))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert creds.init_key(world["db"], actor="test").ok
    return world


@pytest.fixture
def source(key):
    """The world, and an MQTT source `lora` with a broker login."""
    db = key["db"]
    _clear(db)
    assert creds.set_credential(
        db, "broker", "s3cret-pw!", username="plenum", source_kind="mqtt"
    ).ok
    r = mqtt.add_mqtt_source(
        db,
        "lora",
        "broker.example",
        "LoRaWAN",
        tls=False,
        credential="broker",
        by="sam",
        commit=True,
    )
    assert r.ok and r.committed and r.client_id.startswith("plenum-lora-"), r.problems
    with db.cursor() as cur:
        cur.execute("select id::text from acquisition_node where code = 'lora'")
        key["nid"] = cur.fetchone()[0]
    db.rollback()
    yield key
    db.rollback()
    _clear(db)


def _hear(w, collector, *messages, at=None):
    """What the listener does with messages, without a broker."""
    db, nid = w["db"], w["nid"]
    collector.known, collector.bound = mqtt.listed(db, nid)
    for topic, payload in messages:
        collector.on_message(topic, payload, at or dt.datetime.now(dt.UTC))
    return mqtt.store(db, nid, "lora", collector.drain(), connected=True)


def _bind(w, name="water", cls=ZAT):
    cp = {p.name: p.id for p in ops.learned_points(w["db"], "Water meters").points}
    r = ops.bind_points(
        w["db"], w["vav"], [{"point": cp[name], "brick_class": cls}], by="sam", commit=True
    )
    assert r.committed, r.problems
    return r.points[0].id


def _samples_of(db, point):
    with db.cursor() as cur:
        cur.execute("select ts, value_num from sample where point_id = %s order by ts", (point,))
        rows = cur.fetchall()
    db.rollback()
    return rows


def _one(db):
    return mqtt.mqtt_sources(db).sources[0]


def test_adding_a_source_is_a_dry_run_until_it_is_meant(key):
    db = key["db"]
    r = mqtt.add_mqtt_source(db, "lora", "broker.example")
    assert r.ok and not r.committed
    assert mqtt.mqtt_sources(db).sources == []
    assert mqtt.add_mqtt_source(db, "lora", "broker.example", commit=True).committed
    s = _one(db)
    assert (s.port, s.tls, s.topics) == (8883, True, ["application/+/device/+/event/up"])
    assert s.layout["values_at"] == "object" and s.status == "no listener" and s.discover
    again = mqtt.add_mqtt_source(db, "lora", "broker.example", commit=True)
    assert not again.ok and "already exists" in again.problems[0]


def test_what_a_person_gives_is_checked(source):
    db = source["db"]
    bad = mqtt.add_mqtt_source(
        db, "two", "mqtt://broker.example/x", port=70000, topics=["a/#/b"], layout="nope",
        credential="missing", client_id="has spaces", commit=True,
    )  # fmt: skip
    text = " ".join(bad.problems)
    for part in (
        "name or address alone",
        "1 to 65535",
        "comes last",
        "no layout",
        "no login",
        "client name",
    ):
        assert part in text, part
    # a login made for another kind of source is not a broker's
    assert creds.set_credential(db, "ctl", "pw", username="x", source_kind="distech-rest").ok
    assert (
        "not a broker's"
        in mqtt.add_mqtt_source(db, "two", "h", credential="ctl", commit=True).problems[0]
    )
    # a broker keeps one connection a client name: two sources may not share one
    mine = _one(db).client_id
    r = mqtt.add_mqtt_source(db, "two", "h", client_id=mine, commit=True)
    assert not r.ok and "may not share" in r.problems[0]


def test_a_source_is_changed_and_only_what_is_given_changes(source):
    db = source["db"]
    r = mqtt.set_mqtt_source(db, "lora", port=1884, topics=["application/#"], commit=True)
    assert r.ok and r.committed
    s = _one(db)
    assert (s.host, s.port, s.topics, s.credential) == (
        "broker.example",
        1884,
        ["application/#"],
        "broker",
    )
    # a login a source uses is not removed from under it
    kept = creds.remove_credential(db, "broker")
    assert not kept.ok and "the MQTT source lora logs in" in kept.problems[0]
    assert mqtt.set_mqtt_source(db, "lora", credential="", enabled=False, commit=True).ok
    s = _one(db)
    assert s.credential is None and s.status == "off"
    assert mqtt.listen_config(db) == []  # the listener lets go of a source that is off
    assert not mqtt.set_mqtt_source(db, "nope", port=1, commit=True).ok


def test_the_listener_is_given_the_login_and_nobody_else_is(source):
    db = source["db"]
    (cfg,) = mqtt.listen_config(db)
    assert (cfg.username, cfg.password, cfg.host, cfg.port) == (
        "plenum",
        "s3cret-pw!",
        "broker.example",
        1883,
    )
    assert cfg.layout.values_at == "object" and cfg.problem is None
    assert "s3cret" not in repr(mqtt.mqtt_sources(db).to_dict())


def test_values_are_listed_as_they_are_seen_and_only_bound_ones_keep_samples(source):
    db = source["db"]
    c = mqtt.Collector(LORA)
    got = _hear(source, c, (UP, _up()), (UP, _up(water=1210, time_="2026-12-11T21:00:01Z")))
    assert got == {"listed": 4, "accepted": 0}
    s = _one(db)
    assert (s.groups, s.points, s.bound_points, s.samples) == (1, 4, 0, 0)
    assert (s.messages, s.unreadable, s.unbound, s.status) == (2, 0, 8, "connected")
    # on Bind it is a sync source's tree: the application, the device, its values
    tree = sync.sync_tree(db, "lora")
    assert [x["name"] for x in tree.sites] == ["Water meters"]
    site = tree.sites[0]["id"]
    assert [e["name"] for e in sync.sync_tree(db, "lora", site).equips] == ["Meter 1"]
    # a group seen for the first time is expected to be heard from every hour
    conn = next(x for x in ops.connections(db).connections if x.kind == "sync")
    assert (conn.label, conn.interval_s, conn.status) == ("Water meters", 3600, "ok")
    assert "none of its values is bound" in conn.status_detail

    point = _bind(source)
    now = dt.datetime.now(dt.UTC).replace(microsecond=0)
    stamp = (now - dt.timedelta(minutes=4)).isoformat()
    got = _hear(source, c, (UP, _up(water=1215, time_=stamp)))
    assert got == {"listed": 0, "accepted": 1}
    assert _samples_of(db, point) == [((now - dt.timedelta(minutes=4)), 1215.0)]
    # the same report sent twice (a broker may) is kept once; its newer value stands
    _hear(source, c, (UP, _up(water=1216, time_=stamp)))
    assert [v for _, v in _samples_of(db, point)] == [1216.0]
    # no time in the message: the arrival is the time
    _hear(source, c, (UP, _up(water=1220, time_=None)), at=now)
    assert _samples_of(db, point)[-1] == (now, 1220.0)
    s = _one(db)
    assert (s.bound_points, s.samples, s.messages) == (1, 3, 5)
    conn = next(x for x in ops.connections(db).connections if x.kind == "sync")
    assert conn.status == "ok" and "expected at least every 60 min" in conn.status_detail


def test_an_unreadable_message_is_counted_and_the_last_reason_is_kept(source):
    c = mqtt.Collector(LORA)
    _hear(source, c, (UP, b'{"data": "AXVk"}'), (UP, _up()))
    s = _one(source["db"])
    assert (s.messages, s.unreadable, s.points) == (2, 1, 4)
    assert "no values at 'object'" in s.last_unreadable and UP in s.last_unreadable


def test_a_sample_too_old_or_ahead_of_the_clock_is_not_taken(source):
    db = source["db"]
    c = mqtt.Collector(LORA)
    _hear(source, c, (UP, _up()))
    point = _bind(source)
    ahead = (dt.datetime.now(dt.UTC) + dt.timedelta(hours=2)).isoformat()
    got = _hear(source, c, (UP, _up(time_="2019-01-01T00:00:00Z")), (UP, _up(time_=ahead)))
    assert got["accepted"] == 0 and _samples_of(db, point) == []
    s = _one(db)
    assert s.refused == 2 and "older than Plenum keeps" in s.last_refusal


def test_with_discovery_off_nothing_new_is_listed(source):
    db = source["db"]
    c = mqtt.Collector(LORA)
    _hear(source, c, (UP, _up()))
    assert mqtt.set_mqtt_source(db, "lora", discover=False, commit=True).ok
    (cfg,) = mqtt.listen_config(db)
    c.discover = cfg.discover
    other = UP.replace("0001", "0002")
    assert _hear(source, c, (other, _up(name="Meter 2")), (UP, _up(extra=1)))["listed"] == 0
    assert _one(db).points == 4


def test_what_could_not_be_written_is_handed_over_again(source):
    c = mqtt.Collector(LORA)
    c.on_message(UP, _up(), dt.datetime.now(dt.UTC))
    drained = c.drain()
    assert len(drained["points"]) == 4
    c.restore(drained)
    again = c.drain()
    assert len(again["points"]) == 4 and again["counts"]["messages"] == 1


def test_an_mqtt_source_is_a_sync_source_with_no_sender(source):
    db = source["db"]
    (s,) = sync.sync_sources(db).sources
    assert (s.code, s.via) == ("lora", "mqtt")
    for refused in (
        sync.renew_sync_token(db, "lora", commit=True),
        sync.ask_points(db, "lora", commit=True),
        sync.set_sync_source(db, "lora", "x", commit=True),
    ):
        assert not refused.ok and "is an MQTT source" in refused.problems[0]
    assert sync.add_sync_source(db, "hist", commit=True).ok
    assert {x.code: x.via for x in sync.sync_sources(db).sources} == {
        "hist": "sender",
        "lora": "mqtt",
    }
    assert "not an MQTT source" in mqtt.set_mqtt_source(db, "hist", port=1, commit=True).problems[0]


def test_the_screens_the_tools_and_the_shell_do_the_same(source, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import ADMIN_TOOLS, build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db = source["db"]
    _hear(source, mqtt.Collector(LORA), (UP, _up()))
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        got = viewer.get("/api/mqtt-sources").json()
        (s,) = got["sources"]
        assert (s["code"], s["points"], s["credential"]) == ("lora", 4, "broker")
        assert "lorawan-uplink" in got["presets"] and "s3cret" not in repr(got)
    # where Plenum connects out to, and with which login, is an admin's to say
    body = {"code": "two", "host": "broker.example", "layout": "value", "commit": True}
    with signed_in(build_app(TEST_URL), "operator") as operator:
        assert operator.post("/api/mqtt-sources", json=body).status_code == 403
        assert operator.post("/api/mqtt-sources/lora", json={"port": 1}).status_code == 403
    with signed_in(build_app(TEST_URL), "admin") as admin:
        dry = admin.post("/api/mqtt-sources", json={**body, "commit": False}).json()
        assert not dry["committed"] and not dry["problems"]
        made = admin.post("/api/mqtt-sources", json=body).json()
        assert made["committed"] and made["client_id"].startswith("plenum-two-")
        set_ = admin.post(
            "/api/mqtt-sources/two", json={"topics": ["plant/#"], "tls": False, "commit": True}
        ).json()
        assert set_["committed"]
        bad = admin.post("/api/mqtt-sources/two", json={"topics": ["a/#/b"], "commit": True})
        assert bad.json()["problems"] and not bad.json()["committed"]
    two = next(x for x in mqtt.mqtt_sources(db).sources if x.code == "two")
    assert (two.topics, two.tls, two.layout["kind"]) == (["plant/#"], False, "value")

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["mqtt_sources"].annotations.read_only_hint is True
            for name in ("add_mqtt_source", "set_mqtt_source"):
                assert listed[name].annotations.read_only_hint is False and name in ADMIN_TOOLS
            got = (await c.call_tool("mqtt_sources", {})).structured_content
            assert sorted(x["code"] for x in got["sources"]) == ["lora", "two"]
            dry = (
                await c.call_tool("add_mqtt_source", {"code": "third", "host": "h"})
            ).structured_content
            assert not dry["committed"] and not dry["problems"]
            off = (
                await c.call_tool(
                    "set_mqtt_source", {"source": "two", "enabled": False, "commit": True}
                )
            ).structured_content
            assert off["committed"]

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["mqtt", "list"]) == 0
    out = capsys.readouterr().out
    assert "lora  LoRaWAN: connected" in out and "4 values in 1 groups" in out
    assert "two  two: off" in out and "(not encrypted)" in out
    assert cli.main(["mqtt", "presets"]) == 0
    assert "LoRaWAN uplink" in capsys.readouterr().out
    assert cli.main(["mqtt", "add", "fourth", "broker.example"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(
        ["mqtt", "add", "fourth", "broker.example", "--tls", "off", "--topic", "a/#", "--layout",
         '{"kind": "json", "device_part": 2}', "--commit"]
    ) == 0  # fmt: skip
    assert "connecting as plenum-fourth-" in capsys.readouterr().out
    assert cli.main(["mqtt", "set", "fourth", "--discover", "off", "--commit"]) == 0
    capsys.readouterr()
    fourth = next(x for x in mqtt.mqtt_sources(db).sources if x.code == "fourth")
    assert (fourth.port, fourth.discover, fourth.layout["device_part"]) == (1883, False, 2)
    assert cli.main(["mqtt", "add", "lora", "h", "--commit"]) == 1
    assert cli.main(["mqtt", "set", "nope", "--port", "1", "--commit"]) == 1
    assert cli.main(["mqtt", "check", "nope"]) == 1
    # a sender's commands are not an MQTT source's
    assert cli.main(["sync", "token", "lora", "--commit"]) == 1


# --- against a real broker -----------------------------------------------------------------

MOSQUITTO = shutil.which("mosquitto") or shutil.which("mosquitto", path="/usr/sbin:/usr/local/sbin")
PASSWD = shutil.which("mosquitto_passwd")


@pytest.fixture
def broker(tmp_path):
    """A Mosquitto on a free port that wants a login: `plenum` may connect."""
    pytest.importorskip("paho.mqtt.client")
    if not MOSQUITTO or not PASSWD:
        pytest.skip("mosquitto is not installed")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    pw = tmp_path / "passwd"
    subprocess.run([PASSWD, "-b", "-c", str(pw), "plenum", "s3cret-pw!"], check=True)  # noqa: S603
    subprocess.run([PASSWD, "-b", str(pw), "device", "device-pw"], check=True)  # noqa: S603
    pw.chmod(0o644)  # read by the broker below, whoever it runs as
    conf = tmp_path / "mosquitto.conf"
    conf.write_text(
        f"listener {port} 127.0.0.1\nallow_anonymous false\npassword_file {pw}\n"
        f"persistence false\nuser root\n"
    )
    proc = subprocess.Popen(  # noqa: S603
        [MOSQUITTO, "-c", str(conf)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    else:
        proc.kill()
        pytest.skip("mosquitto did not start")
    yield port
    proc.terminate()
    proc.wait(timeout=5)


def _publish(port, *messages):
    import paho.mqtt.client as paho

    client = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id="a-device")
    client.username_pw_set("device", "device-pw")
    client.connect("127.0.0.1", port)
    client.loop_start()
    for topic, payload in messages:
        client.publish(topic, payload, qos=1).wait_for_publish(5)
    client.disconnect()
    client.loop_stop()


def _until(what, step, tries=60):
    for _ in range(tries):
        step()
        got = what()
        if got:
            return got
        time.sleep(0.1)
    raise AssertionError("it did not happen")


def test_the_listener_against_a_real_broker(source, broker):
    from plenum import mqtt_listener as listener

    db = source["db"]
    assert mqtt.set_mqtt_source(db, "lora", host="127.0.0.1", port=broker, commit=True).ok
    links: dict = {}

    def step():
        listener._step(db, links)

    try:
        _until(lambda: _one(db).status == "connected", step)
        _publish(broker, (UP, _up()), ("somewhere/else", b"1"))  # only its topics are heard
        _until(lambda: _one(db).points == 4, step)
        assert _one(db).messages == 1
        point = _bind(source)
        step()  # the listener learns of the binding at its next turn
        stamp = dt.datetime.now(dt.UTC).replace(microsecond=0)
        _publish(broker, (UP, _up(water=1300, time_=stamp.isoformat())))
        _until(lambda: _samples_of(db, point), step)
        assert _samples_of(db, point) == [(stamp, 1300.0)]

        # topics changed: the listener connects anew, lets go of the topic taken
        # away (a broker remembers a client's subscriptions) and hears the new one
        assert mqtt.set_mqtt_source(db, "lora", topics=["site/#"], commit=True).ok
        step()
        _until(lambda: _one(db).status == "connected", step)
        _publish(
            broker,
            (UP, _up(water=1400)),
            ("site/a/b/a1b2c3d400000001/up", _up(water=1500, time_=None)),
        )
        _until(lambda: len(_samples_of(db, point)) == 2, step)
        assert [v for _, v in _samples_of(db, point)] == [1300.0, 1500.0]

        # a login the broker refuses: the source says so
        assert creds.set_credential(db, "broker", "wrong", source_kind="mqtt").ok
        step()
        s = _until(
            lambda: (_one(db).status == "not connected" and _one(db).last_error) and _one(db), step
        )
        assert "refused" in s.last_error.lower() or "not authori" in s.last_error.lower()
    finally:
        for link in links.values():
            link.stop()


def test_check_tries_a_source_and_writes_nothing(source, broker):
    import threading

    from plenum import mqtt_listener as listener

    db = source["db"]
    assert mqtt.set_mqtt_source(db, "lora", host="127.0.0.1", port=broker, commit=True).ok
    (cfg,) = mqtt.listen_config(db)
    threading.Timer(0.8, _publish, (broker, (UP, _up()), (UP, b"{}"))).start()
    got = listener.check(cfg, seconds=2.5)
    assert got["connected"] and got["error"] is None
    assert (got["messages"], got["unreadable"]) == (2, 1)
    assert got["devices"]["Water meters / Meter 1"]["values"]["water"] == 1204
    assert _one(db).points == 0 and _one(db).status == "no listener"

    cfg.password = cfg.password[::-1]  # not the broker's
    bad = listener.check(cfg, seconds=2.5)
    assert not bad["connected"] and "refused" in bad["error"]


# --- 0.31.1: Plenum listens by itself, and one listener at a time --------------------------


def _listening(db):
    """Does anyone hold the listener's lock?"""
    from plenum import mqtt_listener as listener

    with db.cursor() as cur:
        cur.execute(
            "select count(*) from pg_locks where locktype = 'advisory' and granted"
            " and classid = 0 and objid = %s",
            (listener.LOCK,),
        )
        n = cur.fetchone()[0]
    db.rollback()
    return n


def test_only_one_listener_listens_and_another_takes_over(source, broker, monkeypatch):
    import threading

    from plenum import mqtt_listener as listener
    from plenum.db import connect
    from tests.conftest import TEST_URL

    db = source["db"]
    monkeypatch.setattr(listener, "WAIT", 0.2)
    assert mqtt.set_mqtt_source(db, "lora", host="127.0.0.1", port=broker, commit=True).ok
    first = connect(TEST_URL)  # stands for a listener that is already there
    assert listener._take(first)
    stop = threading.Event()
    second = threading.Thread(target=listener.run, args=(TEST_URL, 0.1, stop), daemon=True)
    second.start()
    try:
        time.sleep(1.0)
        assert _one(db).status == "no listener"  # it waits: it has not said a word
        first.close()  # the first is gone, and its lock with it
        _until(lambda: _one(db).status == "connected", lambda: None)
        assert _listening(db) == 1
    finally:
        stop.set()
        second.join(timeout=10)
        if not first.closed:
            first.close()
    assert not second.is_alive()
    s = _one(db)
    assert (s.status, s.last_error) == ("not connected", "stopped")
    assert _listening(db) == 0


def test_a_link_let_go_of_is_connected_again_with_what_it_held(source, broker):
    from plenum import mqtt_listener as listener

    db = source["db"]
    assert mqtt.set_mqtt_source(db, "lora", host="127.0.0.1", port=broker, commit=True).ok
    links: dict = {}

    def step():
        listener._step(db, links)

    try:
        _until(lambda: _one(db).status == "connected", step)
        (link,) = links.values()
        link.collector.on_message(UP, _up(), dt.datetime.now(dt.UTC))  # heard, not yet written
        link.stop()  # as when Postgres went away
        assert link.stopped and link.client is None
        _until(lambda: _one(db).status == "connected", step)
        assert links and next(iter(links.values())) is link and not link.stopped
        assert _one(db).points == 4  # what it held was written
    finally:
        for link in links.values():
            link.stop()


def test_a_broker_that_hangs_up_before_answering_is_said_as_that(source):
    import threading

    from plenum import mqtt_listener as listener

    db = source["db"]
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen()
    server.settimeout(0.2)
    done = threading.Event()

    def hang_up():  # what an access list in front of a broker does
        while not done.is_set():
            try:
                conn, _ = server.accept()
                conn.close()
            except OSError:
                pass

    threading.Thread(target=hang_up, daemon=True).start()
    port = server.getsockname()[1]
    assert mqtt.set_mqtt_source(db, "lora", host="127.0.0.1", port=port, commit=True).ok
    links: dict = {}
    try:
        s = _until(
            lambda: (_one(db).last_error or "").startswith("the broker closed") and _one(db),
            lambda: listener._step(db, links),
        )
        assert s.status == "not connected"
        assert "before answering" in s.last_error and "access list" in s.last_error
        assert "Unspecified" not in s.last_error
    finally:
        done.set()
        for link in links.values():
            link.stop()
        server.close()


def test_the_web_app_starts_the_listener_and_stops_it(source, monkeypatch):
    import threading

    from fastapi.testclient import TestClient

    from plenum.web import build_app
    from tests.conftest import TEST_URL

    def named():
        return [t for t in threading.enumerate() if t.name == "plenum-mqtt"]

    db = source["db"]
    monkeypatch.setenv("PLENUM_DIAGNOSTICS", "off")
    with TestClient(build_app(TEST_URL)):
        assert named() == []  # switched off (tests/conftest.py)
    monkeypatch.setenv("PLENUM_MQTT", "on")
    with TestClient(build_app(TEST_URL)):
        (thread,) = named()
        # it listens: the source's broker is a name that is nowhere, and it says so
        _until(lambda: _one(db).status == "not connected", lambda: None, tries=100)
    thread.join(timeout=10)
    assert not thread.is_alive()
