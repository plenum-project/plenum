"""Distech REST connections (0.6.0): learn with a stored login, export, status flags in sample."""

from __future__ import annotations

import json

import pytest

from plenum import keystore, ops
from plenum.connectors import distech_learn
from plenum.connectors.base import DiscoveredPoint
from plenum.connectors.distech_learn import Target
from plenum.ops import credentials as creds

POINTS = [
    DiscoveredPoint("analogInput,1", "10.0.0.9", "SpaceTemp", "number", "°F", False, "zone"),
    DiscoveredPoint("analogValue,7", "10.0.0.9", "ZoneSp", "number", "°F", True),
    DiscoveredPoint("binaryValue,3", "10.0.0.9", "Occ", "bool", None, True),
    DiscoveredPoint("multiStateValue,2", "10.0.0.9", "Mode", "enum", None, True),
]


@pytest.fixture
def store(db, tmp_path, monkeypatch):
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(tmp_path / "k" / "master.key"))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert creds.init_key(db).ok
    assert ops.register_node(db, "node1", host="10.0.0.5/24", commit=True).ok
    r = ops.add_connection(
        db,
        "node1",
        "distech-rest",
        "BF01-VAV-101",
        "https://10.0.0.9",
        "lakeside/BF01-VAV-101",
        commit=True,
    )
    assert r.ok, r.problems
    return db


@pytest.fixture
def controller(monkeypatch):
    seen = {}

    def fake(target, username, password, timeout_s=10.0, verify_tls=False):
        seen.update(host=target.host, scheme=target.scheme, username=username, password=password)
        return 2, POINTS

    monkeypatch.setattr(distech_learn, "learn_distech", fake)
    return seen


def test_target_parsing():
    assert Target.parse("https://10.0.0.9") == Target("10.0.0.9", "https")
    assert Target.parse("10.0.0.9").url == "https://10.0.0.9"
    assert Target.parse("http://ctl.example.org:8080").host == "ctl.example.org:8080"
    with pytest.raises(ValueError):
        Target.parse("bacnet://10.0.0.9/1")


def test_learn_needs_a_credential(store, controller):
    r = ops.learn_device(store, "BF01-VAV-101", commit=True)
    assert not r.ok and "no credential" in r.problems[0] and controller == {}


def test_learn_uses_the_stored_login_and_records_the_use(store, controller):
    creds.set_credential(store, "lakeside", "s3cret", username="ops")
    ops.set_connection(store, "BF01-VAV-101", credential="lakeside", commit=True)
    r = ops.learn_device(store, "BF01-VAV-101", commit=True)
    assert r.ok and r.created == 4, r.problems
    assert controller == {
        "host": "10.0.0.9",
        "scheme": "https",
        "username": "ops",
        "password": "s3cret",
    }
    pts = {p.name: p for p in ops.learned_points(store, "BF01-VAV-101").points}
    assert pts["SpaceTemp"].unit == "°F" and pts["Occ"].kind == "bool" and pts["ZoneSp"].writable
    events = creds.credential_events(store, credential="lakeside").events
    assert events[0].action == "use" and events[0].detail == "learn BF01-VAV-101"


def _bound(store, controller):
    creds.set_credential(store, "lakeside", "s3cret", username="ops")
    ops.set_connection(store, "BF01-VAV-101", credential="lakeside", commit=True)
    ops.learn_device(store, "BF01-VAV-101", commit=True)
    site = ops.create(store, "Lakeside", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(
        store, "VAV-101", location=site, connection="BF01-VAV-101", commit=True
    )
    assert ops.bind_connection(store, "BF01-VAV-101", eq.target.id, commit=True).ok


def test_export_carries_a_reference_never_the_secret(store, controller, tmp_path):
    _bound(store, controller)
    r = ops.export_volttron_config(store, "node1", tmp_path)
    assert [d.device_path for d in r.devices] == ["lakeside/BF01-VAV-101"]
    text = (tmp_path / "devices" / "lakeside/BF01-VAV-101").read_text()
    assert "s3cret" not in text
    cfg = json.loads(text)
    assert cfg["driver_type"] == "distech"
    dc = cfg["driver_config"]
    assert dc["host"] == "10.0.0.9" and dc["scheme"] == "https"
    assert dc["credential"] == "secret://plenum/lakeside"
    assert dc["read_status_flags"] is True and dc["write_enabled"] is False
    assert cfg["publish_depth_first_all"] is True
    reg = (tmp_path / "registry" / "lakeside/BF01-VAV-101.csv").read_text().splitlines()
    header = "Volttron Point Name,Units,Unit Details,Object Type,Instance,Property,Writable,"
    assert reg[0] == header + "Write Priority,Notes"
    assert "SpaceTemp,°F,,analogInput,1,presentValue,FALSE,,zone" in reg
    # the node may now fetch it: one of its connections uses the credential
    token = creds.issue_token(store, "node1").token
    assert creds.fetch_for_node(store, token, "secret://plenum/lakeside").secret == "s3cret"


def test_export_skips_a_controller_without_a_credential(store, controller, tmp_path):
    _bound(store, controller)
    ops.set_connection(store, "BF01-VAV-101", credential="", commit=True)
    r = ops.export_volttron_config(store, "node1", tmp_path)
    assert r.devices == [] and r.skipped == ["lakeside/BF01-VAV-101 (no credential)"]


def _rows(db, topic, values):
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


def test_sample_carries_status_flags(store, controller):
    _bound(store, controller)
    with store.cursor() as cur:
        cur.execute("delete from volttron.data; delete from volttron.topics")
    store.commit()
    base = "lakeside/BF01-VAV-101"
    _rows(
        store, f"{base}/SpaceTemp", [("2026-01-01 10:00:00", 71.5), ("2026-01-01 10:01:00", 71.6)]
    )
    _rows(store, f"{base}/SpaceTemp.statusFlags", [("2026-01-01 10:01:00", "[,fault,,]")])
    with store.cursor() as cur:
        cur.execute(
            "select s.value_num, s.in_alarm, s.fault, s.overridden, s.out_of_service "
            "from sample s join entity e on e.id = s.point_id "
            "where e.name = 'SpaceTemp' order by s.ts"
        )
        rows = cur.fetchall()
    store.rollback()
    # no companion at 10:00 -> all clear (a Distech point); at 10:01 the fault is set
    assert rows == [(71.5, False, False, False, False), (71.6, False, True, False, False)]


def test_import_controllers_with_credentials_per_group(store, tmp_path):
    creds.set_credential(store, "lakeside", "pw1", username="ops")
    creds.set_credential(store, "plant", "pw2", username="ops")
    f = tmp_path / "ctl.csv"
    f.write_text(
        "name,address,group,vendor,model,notes\n"
        "BF01-VAV-102,10.0.0.10,TerminalUnits,Distech,ECY-VAV,\n"
        "BF01-AHU-1,https://10.0.0.20,AHU,Distech,ECY-S1000,\n"
        "BF01-MISC,10.0.0.30,,Distech,,\n"
        "BAD,bacnet://10.0.0.40/1,,,,\n"
    )
    r = ops.import_devices(
        store,
        "node1",
        f,
        "lakeside",
        kind="distech-rest",
        credentials={"TerminalUnits": "lakeside", "AHU": "secret://plenum/plant"},
        commit=True,
    )
    assert r.ok and r.created == 3 and r.no_credential == 1, (r.problems, r.skipped)
    assert any(s.startswith("BAD:") for s in r.skipped)
    got = {
        c.label: (c.kind, c.address, c.credential)
        for c in ops.connections(store, "node1").connections
    }
    assert got["BF01-VAV-102"] == ("distech-rest", "https://10.0.0.10", "lakeside")
    assert got["BF01-AHU-1"] == ("distech-rest", "https://10.0.0.20", "plant")
    assert got["BF01-MISC"][2] is None  # never assumed
    bad = ops.import_devices(
        store, "node1", f, "lakeside", kind="distech-rest", credentials={"*": "nope"}
    )
    assert not bad.ok and "no credential 'nope'" in bad.problems[0]


def test_ping_uses_the_login_and_records_the_use(store, monkeypatch):
    from plenum.connectors.base import Health

    seen = []

    def fake(target, username, password, timeout_s=5.0, verify_tls=False):
        seen.append((target.host, username, password))
        return Health(True, "REST API v2, login accepted", latency_ms=41.5)

    monkeypatch.setattr(distech_learn, "ping_distech", fake)
    assert ops.connections(store, "node1").connections[0].status == "unknown"
    r = ops.ping_devices(store, ["BF01-VAV-101"])
    assert r.failed == 1 and "no credential" in r.results[0]["detail"] and not seen
    assert ops.connections(store, "node1").connections[0].status == "fail"
    creds.set_credential(store, "lakeside", "s3cret", username="ops")
    ops.set_connection(store, "BF01-VAV-101", credential="lakeside", commit=True)
    r = ops.ping_devices(store, ["BF01-VAV-101"])
    assert r.answered == 1 and r.results[0]["ms"] == 41.5
    assert r.results[0]["detail"] == "REST API v2, login accepted (42 ms)"
    c = ops.connections(store, "node1").connections[0]
    assert c.status == "ok" and "login accepted" in c.status_detail and c.status_at
    assert seen == [("10.0.0.9", "ops", "s3cret")]
    events = creds.credential_events(store, credential="lakeside").events
    assert events[0].action == "use" and events[0].detail == "ping BF01-VAV-101"


def test_ping_distech_reads_the_controller(monkeypatch):
    """Against the driver's own client with a fake session: v1 answers its
    authenticated info request; a refused login is said plainly."""
    pytest.importorskip("volttron.driver.interfaces.distech.client")
    import requests
    from volttron.driver.interfaces.distech import client as dc

    class Resp:
        def __init__(self, status, body=None, ctype="application/json"):
            self.status_code, self._body, self.headers = status, body, {"content-type": ctype}
            self.text = "" if body is None else json.dumps(body)

        def json(self):
            if self._body is None:
                raise ValueError("not json")
            return self._body

    def session(status):
        class S(requests.Session):
            def request(self, method, url, **kw):
                if url.endswith("/api/rest"):
                    return Resp(200, None, "text/html")
                return Resp(status, {"hostType": "eclypse"} if status == 200 else None)

        return S()

    real = dc.EclypseClient
    for status, ok, word in ((200, True, "v1"), (401, False, "refused the login")):
        monkeypatch.setattr(
            dc, "EclypseClient", lambda *a, _s=status, **kw: real(*a, session=session(_s), **kw)
        )
        h = distech_learn.ping_distech(Target("10.0.0.9"), "ops", "pw")
        assert h.ok is ok and word in h.detail


def test_a_credential_belongs_to_one_kind_of_data_source(store):
    """0.6.2: credentials are managed with their data source and attach only
    to devices of that kind; their activity is listed per source too."""
    creds.set_credential(store, "lakeside", "pw", username="ops")  # distech-rest by default
    creds.set_credential(store, "station", "pw", username="svc", source_kind="modbus")
    assert [c.name for c in creds.credentials(store, "distech-rest").credentials] == ["lakeside"]
    assert [c.name for c in creds.credentials(store, "modbus").credentials] == ["station"]
    assert len(creds.credentials(store).credentials) == 2
    r = ops.set_connection(store, "BF01-VAV-101", credential="station", commit=True)
    assert not r.ok and "modbus credential" in r.problems[0]
    assert ops.set_connection(store, "BF01-VAV-101", credential="lakeside", commit=True).ok
    # a replaced secret keeps the source it was made for
    creds.set_credential(store, "station", "pw2", source_kind="distech-rest")
    assert [c.name for c in creds.credentials(store, "modbus").credentials] == ["station"]
    assert creds.remove_credential(store, "station").ok
    ev = creds.credential_events(store, source_kind="modbus").events
    assert [e.action for e in ev] == ["remove", "replace", "set"]  # kept after the removal
    assert all(
        e.credential == "lakeside"
        for e in creds.credential_events(store, source_kind="distech-rest").events
    )


def test_learn_carries_the_state_names_the_controller_gave(monkeypatch):
    """0.41.1: what the controller client read as an object's states becomes the learned
    point's enum labels, as the BACnet learner's does."""
    import sys
    import types
    from dataclasses import dataclass

    @dataclass
    class Obj:
        object_type: str
        instance: int
        name: str
        description: str = ""
        units: str = ""
        writable: bool = False
        states: tuple = ()

    class Client:
        def __init__(self, *a, **k):
            pass

        def detect(self):
            return 1

        def learn(self):
            return [
                Obj("multiStateValue", 1, "OccCmd", states=("Occupied", "Unoccupied", "Standby")),
                Obj("binaryValue", 3, "Fan", states=("Off", "On")),
                Obj("analogInput", 1, "SpaceTemp", units="°F"),
                Obj("multiStateValue", 9, "NoNames"),
            ]

    mod = types.ModuleType("volttron.driver.interfaces.distech.client")
    mod.EclypseClient, mod.EclypseError = Client, type("EclypseError", (Exception,), {})
    monkeypatch.setitem(sys.modules, "volttron.driver.interfaces.distech.client", mod)
    api, points = distech_learn.learn_distech(Target.parse("10.0.0.9"), "u", "p")
    by = {p.name: p.attributes for p in points}
    assert api == 1
    assert by["OccCmd"]["enum_labels"] == ["Occupied", "Unoccupied", "Standby"]
    assert by["Fan"]["enum_labels"] == ["Off", "On"]
    assert "enum_labels" not in by["SpaceTemp"] and "enum_labels" not in by["NoNames"]
