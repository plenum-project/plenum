"""0.32.0: Plenum's own MQTT broker. Plenum runs a standard Mosquitto,
writes its logins and topic rules, and listens to it through an MQTT source
(docs/data-integration.md, Plenum's broker)."""

import socket
import threading
import time

import pytest

from plenum import mqtt_broker as runner_mod
from plenum.ops import broker, mqtt
from plenum.ops import credentials as creds
from tests.test_mqtt import _bind, _one, _samples_of, _until, key  # noqa: F401  (fixture)
from tests.test_point_data import _clear
from tests.test_points import world  # noqa: F401  (fixture)

MOSQUITTO = runner_mod.find_binary()


def _free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def b(key):  # noqa: F811
    """The world with a master key, and two free ports for a broker."""
    db = key["db"]
    _clear(db)
    key["port"], key["local"] = _free(), _free()
    yield key
    db.rollback()
    _clear(db)


def _on(w, **more):
    r = broker.set_broker(
        w["db"], enabled=True, port=w["port"], local_port=w["local"], by="sam", commit=True, **more
    )
    assert r.ok and r.committed, r.problems
    return r


def test_the_broker_is_off_until_it_is_switched_on(b):
    db = b["db"]
    got = broker.broker(db)
    assert (got.enabled, got.status, got.port, got.local_port) == (False, "off", 1883, 1884)
    assert got.logins == [] and not got.tls
    r = broker.set_broker(db, enabled=True)  # a dry run
    assert r.ok and not r.committed and not broker.broker(db).enabled
    _on(b)
    got = broker.broker(db)
    # nothing of Plenum has reported on it yet
    assert (got.enabled, got.status, got.port) == (True, "not running", b["port"])
    # Plenum's own login to it is in the credential store, as a broker login
    (c,) = [c for c in creds.credentials(db).credentials if c.name == broker.READER_CREDENTIAL]
    assert (c.username, c.source_kind) == (broker.READER, mqtt.CREDENTIAL_KIND)
    # switching it on again makes no second login and keeps the first
    before = creds._decrypt(db.cursor(), broker.READER_CREDENTIAL).secret
    db.rollback()
    _on(b)
    assert creds._decrypt(db.cursor(), broker.READER_CREDENTIAL).secret == before
    db.rollback()


def test_what_a_person_sets_is_checked(b):
    db = b["db"]
    assert "1 to 65535" in broker.set_broker(db, port=0).problems[0]
    assert "another" in broker.set_broker(db, port=1884).problems[0]
    assert "both" in broker.set_broker(db, cert_file="/etc/x.crt").problems[0]
    r = broker.set_broker(db, cert_file="/etc/x.crt", key_file="/etc/x.key", commit=True)
    assert r.ok and broker.broker(db).tls
    assert broker.set_broker(db, cert_file="", key_file="", commit=True).ok
    assert not broker.broker(db).tls

    assert "name" in broker.add_broker_login(db, "Bad Name").problems[0]
    assert "Plenum's own" in broker.add_broker_login(db, "plenum").problems[0]
    assert "comes last" in broker.add_broker_login(db, "gw", topics=["a/#/b"]).problems[0]
    assert "broker's own" in broker.add_broker_login(db, "gw", topics=["$SYS/#"]).problems[0]
    assert broker.add_broker_login(db, "gw", topics=[]).problems
    assert broker.set_broker_login(db, "nobody", enabled=False).problems
    assert broker.remove_broker_login(db, "nobody").problems


def test_a_login_gets_a_password_once_and_only_its_hash_is_kept(b):
    db = b["db"]
    dry = broker.add_broker_login(db, "gateway-1")
    assert dry.ok and not dry.committed and dry.password is None
    assert dry.topics == ["devices/gateway-1/#"]
    r = broker.add_broker_login(db, "gateway-1", note="roof", by="sam", commit=True)
    assert r.committed and len(r.password) >= 20
    assert broker.add_broker_login(db, "gateway-1").problems == [
        "a login named 'gateway-1' already exists"
    ]
    with db.cursor() as cur:
        cur.execute("select password_hash, created_by from mqtt_broker_login")
        hashed, by = cur.fetchone()
    db.rollback()
    assert hashed.startswith("$7$101$") and r.password not in hashed and by == "sam"
    (login,) = broker.broker(db).logins
    assert (login.name, login.topics, login.note, login.connected) == (
        "gateway-1",
        ["devices/gateway-1/#"],
        "roof",
        False,
    )
    assert "password" not in str(broker.broker(db).to_dict()).replace("password_hash", "")

    again = broker.set_broker_login(db, "gateway-1", new_password=True, commit=True)
    assert again.password and again.password != r.password
    r2 = broker.set_broker_login(db, "gateway-1", topics=["site/a/#", "site/b/+"], commit=True)
    assert r2.committed and r2.password is None
    assert broker.broker(db).logins[0].topics == ["site/a/#", "site/b/+"]
    assert broker.remove_broker_login(db, "gateway-1", commit=True).committed
    assert broker.broker(db).logins == []


def test_the_files_are_written_from_the_logins(b):
    db = b["db"]
    assert not broker.run_config(db).enabled
    _on(b)
    broker.add_broker_login(db, "gw", topics=["site/#"], commit=True)
    broker.add_broker_login(db, "off", commit=True)
    broker.set_broker_login(db, "off", enabled=False, commit=True)
    cfg = broker.run_config(db)
    assert cfg.enabled and cfg.problem is None
    users = [line.split(":")[0] for line in cfg.passwd.splitlines()]
    assert users == ["plenum", "gw"]  # a login switched off is not in the file
    assert cfg.acl == "user plenum\ntopic read #\n\nuser gw\ntopic write site/#\n\n"
    assert broker.run_config(db).passwd == cfg.passwd  # the same text: nothing to reload
    text = runner_mod.conf_text(cfg, runner_mod.broker_dir())
    assert "allow_anonymous false" in text
    assert f"listener {b['local']} 127.0.0.1" in text and f"listener {b['port']}\n" in text
    assert "certfile" not in text
    cfg.cert_file, cfg.key_file = "/etc/x.crt", "/etc/x.key"
    assert "certfile /etc/x.crt\nkeyfile /etc/x.key" in runner_mod.conf_text(
        cfg, runner_mod.broker_dir()
    )
    # Plenum's own login taken away: the broker is not run half set up
    assert creds.remove_credential(db, broker.READER_CREDENTIAL).ok
    assert "own login" in broker.run_config(db).problem


def test_the_brokers_log_says_who_is_connected():
    r = runner_mod.Runner()
    r.heard("1: New client connected from 10.0.0.7:51234 as gw-1 (p2, c1, k60, u'gateway-1').")
    r.heard("New client connected from 10.0.0.7:51235 as gw-1b (p2, c1, k60, u'gateway-1').")
    r.heard("New client connected from 127.0.0.1:40000 as plenum-x (p2, c0, k60, u'plenum').")
    got = r.clients()
    assert (got["gateway-1"]["connected"], got["gateway-1"]["clients"]) == (True, 2)
    assert got["gateway-1"]["address"] == "10.0.0.7" and got["plenum"]["connected"]
    r.heard("Client gw-1 closed its connection.")
    r.heard("Client gw-1b has exceeded timeout, disconnecting.")
    r.heard("Client <unknown> disconnected, not authorised.")
    got = r.clients()
    assert (got["gateway-1"]["connected"], got["gateway-1"]["clients"]) == (False, 0)
    assert got["gateway-1"]["at"] and got["plenum"]["connected"]


def test_with_no_mosquitto_on_the_host_it_says_so(b, tmp_path, monkeypatch):
    monkeypatch.setenv(runner_mod.BINARY_VAR, str(tmp_path / "nowhere"))
    _on(b)
    r = runner_mod.Runner(tmp_path / "broker")
    r.step(broker.run_config(b["db"]))
    assert not r.running() and "not installed" in r.error
    broker.report(b["db"], r.running(), r.error, r.version, r.clients())
    got = broker.broker(b["db"])
    assert got.status == "stopped" and "not installed" in got.error


# --- against a real Mosquitto ---------------------------------------------------------------

needs_broker = pytest.mark.skipif(not MOSQUITTO, reason="mosquitto is not installed")


def _client(port, user, password, client_id):
    import paho.mqtt.client as paho

    c = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id=client_id)
    c.username_pw_set(user, password)
    return c


def _connects(port, user, password, client_id="t"):
    """The broker's answer to a login: 'ok' or why not."""
    answer: list[str] = []
    c = _client(port, user, password, client_id)
    c.on_connect = lambda _c, _u, _f, rc, _p=None: answer.append(
        "ok" if not rc.is_failure else str(rc)
    )
    c.connect("127.0.0.1", port)
    c.loop_start()
    for _ in range(50):
        if answer:
            break
        time.sleep(0.1)
    c.disconnect()
    c.loop_stop()
    return answer[0] if answer else "no answer"


def _open(port):
    """Wait until something listens on the port."""
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
            return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"nothing listens on {port}")


@pytest.fixture
def running(b, tmp_path):
    """Plenum's broker switched on and run, as the web app runs it."""
    pytest.importorskip("paho.mqtt.client")
    if not MOSQUITTO:
        pytest.skip("mosquitto is not installed")
    _on(b)
    b["runner"] = runner_mod.Runner(tmp_path / "broker")

    def step():
        b["runner"].step(broker.run_config(b["db"]))
        broker.report(
            b["db"],
            b["runner"].running(),
            b["runner"].error,
            b["runner"].version,
            b["runner"].clients(),
        )

    b["step"] = step
    step()
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", b["port"]), timeout=0.2).close()
            break
        except OSError:
            time.sleep(0.1)
    yield b
    b["runner"].stop()


@needs_broker
def test_plenum_runs_the_broker_and_a_login_does_only_what_it_may(running):
    db, port, step = running["db"], running["port"], running["step"]
    got = broker.broker(db)
    assert got.status == "running" and got.error is None and got.version
    assert _connects(port, "nobody", "nothing") != "ok"  # nobody gets in without a login

    made = broker.add_broker_login(db, "gw", topics=["site/+/up"], commit=True)
    assert _connects(port, "gw", made.password) != "ok"  # not until the broker is told
    step()
    time.sleep(0.5)
    assert _connects(port, "gw", made.password) == "ok"
    assert _connects(port, "gw", "wrong") != "ok"

    # Plenum reads everything, on the loopback port; the device reads nothing
    reader = creds._decrypt(db.cursor(), broker.READER_CREDENTIAL)
    db.rollback()
    heard: list[tuple[str, bytes]] = []
    r = _client(running["local"], broker.READER, reader.secret, "reader")
    r.on_message = lambda _c, _u, m: heard.append((m.topic, m.payload))
    r.connect("127.0.0.1", running["local"])
    r.subscribe("#", 1)
    r.loop_start()
    spy: list[str] = []
    d = _client(port, "gw", made.password, "gw-client")
    d.on_message = lambda _c, _u, m: spy.append(m.topic)
    d.connect("127.0.0.1", port)
    d.subscribe("#", 1)
    d.loop_start()
    time.sleep(0.5)
    d.publish("site/a/up", b"1", qos=1).wait_for_publish(5)
    d.publish("elsewhere/a/up", b"2", qos=1).wait_for_publish(5)  # not its topic
    r.publish("site/a/up", b"3", qos=1).wait_for_publish(5)  # Plenum never publishes
    time.sleep(1.0)
    assert heard == [("site/a/up", b"1")]
    assert spy == []

    # who is connected is read from the broker's log
    step()
    got = broker.broker(db)
    (login,) = got.logins
    assert login.connected and login.clients == 1 and login.address == "127.0.0.1"
    assert got.reader_connected

    # a login taken away is turned away, and its connection is closed
    dropped = threading.Event()
    d.on_disconnect = lambda *_: dropped.set()
    assert broker.remove_broker_login(db, "gw", commit=True).ok
    step()
    assert dropped.wait(10)
    d.loop_stop()
    assert _connects(port, "gw", made.password, "again") != "ok"
    r.disconnect()
    r.loop_stop()

    # switched off: Plenum stops it
    assert broker.set_broker(db, enabled=False, commit=True).ok
    step()
    assert not running["runner"].running() and broker.broker(db).status == "off"
    with pytest.raises(OSError):
        socket.create_connection(("127.0.0.1", port), timeout=0.5)


@needs_broker
def test_a_port_change_starts_it_anew_and_a_broker_that_ends_is_started_again(running):
    db, step, runner = running["db"], running["step"], running["runner"]
    first = runner.proc.pid
    new = _free()
    assert broker.set_broker(db, port=new, commit=True).ok
    step()
    assert runner.running() and runner.proc.pid != first
    _open(new)
    runner.proc.kill()  # it ends by itself
    runner.proc.wait(5)
    step()
    assert broker.broker(db).status == "stopped" and "stopped" in broker.broker(db).error
    step()
    assert runner.running() and broker.broker(db).status == "running"


@needs_broker
def test_a_broker_left_behind_is_ended_before_a_new_one_starts(running, tmp_path):
    left = running["runner"].proc
    running["runner"].proc = None  # as when the Plenum that started it was killed
    second = runner_mod.Runner(tmp_path / "broker")
    second.step(broker.run_config(running["db"]))
    try:
        time.sleep(1.0)
        assert left.poll() is not None
        assert second.running()
    finally:
        second.stop()
        if left.poll() is None:
            left.kill()


@needs_broker
def test_end_to_end_a_device_publishes_and_plenum_keeps_its_bound_value(running):
    """The whole of it: a device login, an MQTT source that listens to
    Plenum's broker, a value that lists itself, is bound and takes a sample."""
    from plenum import mqtt_listener as listener

    db, step = running["db"], running["step"]
    made = broker.add_broker_login(db, "meter-1", topics=["meters/+"], commit=True)
    step()
    time.sleep(0.5)
    r = mqtt.add_mqtt_source(
        db,
        "own",
        broker.LOCAL_HOST,
        "Plenum's broker",
        port=running["local"],
        tls=False,
        topics=["meters/+"],
        layout={"kind": "json", "device_part": 2, "group_at": None},
        credential=broker.READER_CREDENTIAL,
        commit=True,
    )
    assert r.ok and r.committed, r.problems
    assert broker.broker(db).source == "own"
    links: dict = {}

    def listen():
        listener._step(db, links)

    d = _client(running["port"], "meter-1", made.password, "meter-1")
    d.connect("127.0.0.1", running["port"])
    d.loop_start()
    try:
        _until(lambda: _one(db).status == "connected", listen)
        d.publish("meters/m1", b'{"water": 12.5}', qos=1).wait_for_publish(5)
        _until(lambda: _one(db).points == 1, listen)
        group = db.execute(
            "select c.label from connection c join acquisition_node n on n.id = c.node_id "
            "where n.code = 'own'"
        ).fetchone()[0]
        db.rollback()
        from plenum import ops
        from tests.test_points import ZAT

        got = ops.learned_points(db, group)
        cp = {p.name: p.id for p in got.points}
        assert "water" in cp, (group, got.to_dict())
        bound = ops.bind_points(
            db, running["vav"], [{"point": cp["water"], "brick_class": ZAT}], by="sam", commit=True
        )
        assert bound.committed, bound.problems
        listen()
        d.publish("meters/m1", b'{"water": 13.5}', qos=1).wait_for_publish(5)
        _until(lambda: _samples_of(db, bound.points[0].id), listen)
        assert [v for _, v in _samples_of(db, bound.points[0].id)] == [13.5]
        # the credential that source logs in with cannot be taken away under it
        assert creds.remove_credential(db, broker.READER_CREDENTIAL).problems
    finally:
        d.disconnect()
        d.loop_stop()
        for link in links.values():
            link.stop()


def test_the_screens_the_tools_and_the_shell_do_the_same(b, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import ADMIN_TOOLS, build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db = b["db"]
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        got = viewer.get("/api/mqtt-broker").json()
        assert (got["enabled"], got["status"], got["logins"]) == (False, "off", [])
    # a login lets a device outside Plenum send it data: an admin's to give
    with signed_in(build_app(TEST_URL), "operator") as operator:
        for path, body in (
            ("/api/mqtt-broker", {"enabled": True, "commit": True}),
            ("/api/mqtt-broker/logins", {"name": "gw", "commit": True}),
            ("/api/mqtt-broker/logins/gw", {"remove": True, "commit": True}),
            ("/api/mqtt-broker/source", {"code": "own", "commit": True}),
        ):
            assert operator.post(path, json=body).status_code == 403, path
    with signed_in(build_app(TEST_URL), "admin") as admin:
        early = admin.post("/api/mqtt-broker/source", json={"code": "own", "commit": True}).json()
        assert "switch Plenum's broker on first" in early["problems"][0]
        on = admin.post(
            "/api/mqtt-broker",
            json={"enabled": True, "port": b["port"], "local_port": b["local"], "commit": True},
        ).json()
        assert on["committed"], on
        dry = admin.post("/api/mqtt-broker/logins", json={"name": "gw"}).json()
        assert not dry["committed"] and dry["password"] is None
        made = admin.post(
            "/api/mqtt-broker/logins", json={"name": "gw", "topics": ["site/#"], "commit": True}
        ).json()
        assert made["committed"] and made["password"]
        got = admin.get("/api/mqtt-broker").json()
        assert [x["name"] for x in got["logins"]] == ["gw"] and made["password"] not in repr(got)
        again = admin.post(
            "/api/mqtt-broker/logins/gw", json={"new_password": True, "commit": True}
        ).json()
        assert again["password"] and again["password"] != made["password"]
        src = admin.post(
            "/api/mqtt-broker/source", json={"code": "own", "layout": "json", "commit": True}
        ).json()
        assert src["committed"], src
    (s,) = mqtt.mqtt_sources(db).sources
    assert (s.host, s.port, s.tls, s.credential, s.topics) == (
        "127.0.0.1",
        b["local"],
        False,
        broker.READER_CREDENTIAL,
        ["#"],
    )
    assert broker.broker(db).source == "own"

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["mqtt_broker"].annotations.read_only_hint is True
            for name in (
                "set_mqtt_broker",
                "add_broker_login",
                "set_broker_login",
                "remove_broker_login",
                "add_broker_source",
            ):
                assert listed[name].annotations.read_only_hint is False and name in ADMIN_TOOLS
            # an assistant names no file on the host: encryption is not its to set
            assert "cert_file" not in listed["set_mqtt_broker"].input_schema["properties"]
            got = (await c.call_tool("mqtt_broker", {})).structured_content
            assert got["enabled"] and [x["name"] for x in got["logins"]] == ["gw"]
            dry = (await c.call_tool("add_broker_login", {"name": "m2"})).structured_content
            assert not dry["committed"] and dry["topics"] == ["devices/m2/#"]
            made = (
                await c.call_tool("add_broker_login", {"name": "m2", "commit": True})
            ).structured_content
            assert made["committed"] and made["password"]
            off = (
                await c.call_tool(
                    "set_broker_login", {"name": "m2", "enabled": False, "commit": True}
                )
            ).structured_content
            assert off["committed"] and off["password"] is None
            gone = (
                await c.call_tool("remove_broker_login", {"name": "m2", "commit": True})
            ).structured_content
            assert gone["committed"]

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["broker", "show"]) == 0
    out = capsys.readouterr().out
    assert "Plenum's broker: not running" in out and "gw: not seen yet" in out
    assert "listened to by the MQTT source own" in out
    assert cli.main(["broker", "add-login", "meter-9", "--topic", "meters/9/#"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["broker", "add-login", "meter-9", "--topic", "meters/9/#", "--commit"]) == 0
    out = capsys.readouterr().out
    assert "password: " in out and "shown this once" in out
    assert cli.main(["broker", "set-login", "meter-9", "--enabled", "off", "--commit"]) == 0
    assert cli.main(["broker", "remove-login", "meter-9", "--commit"]) == 0
    assert cli.main(["broker", "remove-login", "meter-9", "--commit"]) == 1
    assert cli.main(["broker", "set", "--port", str(b["local"]), "--commit"]) == 1
    assert cli.main(["broker", "off", "--commit"]) == 0
    capsys.readouterr()
    assert not broker.broker(db).enabled
    assert cli.main(["broker", "listen", "own"]) == 1  # the code is taken


@needs_broker
def test_the_web_app_runs_the_broker_and_stops_it(b, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from plenum.web import build_app
    from tests.conftest import TEST_URL

    db = b["db"]
    monkeypatch.setenv("PLENUM_DIAGNOSTICS", "off")
    monkeypatch.setenv("PLENUM_MQTT", "on")
    monkeypatch.setenv(runner_mod.DIR_VAR, str(tmp_path / "broker"))
    monkeypatch.setattr(runner_mod, "EVERY", 0.2)
    _on(b)
    with TestClient(build_app(TEST_URL)):
        _until(lambda: broker.broker(db).status == "running", lambda: None, tries=100)
        _open(b["port"])
        assert (tmp_path / "broker" / "mosquitto.conf").is_file()
        assert oct((tmp_path / "broker" / "passwd").stat().st_mode & 0o777) == "0o600"
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", b["port"]), timeout=0.2).close()
            time.sleep(0.1)
        except OSError:
            break
    else:
        raise AssertionError("the broker outlived the web app")


def test_a_host_that_keeps_mosquitto_out_of_the_folder_is_named_with_its_fix(tmp_path):
    """Newer Ubuntu confines Mosquitto with an AppArmor profile: it then cannot
    open the settings Plenum wrote. The reason shown names the rule to add."""
    from plenum import mqtt_broker

    line = f"1797036441: Error: Unable to open config file {tmp_path}/mosquitto.conf."
    said = mqtt_broker.kept_out(line, tmp_path)
    assert f"owner {tmp_path}/** rwk," in said
    assert "/etc/apparmor.d/local/mosquitto" in said
    assert mqtt_broker.kept_out("Error: Address already in use", tmp_path) == ""
    assert mqtt_broker.kept_out(None, tmp_path) == ""
