"""The MQTT listener (0.31.0). The web app runs it in a thread of its own
(0.31.1); `plenum mqtt run` runs it as a process. One listens at a time.

On the Plenum host. For each MQTT source that is switched on it
keeps one connection to the source's broker, subscribed to the source's
topics. Every few seconds it reads the sources again (so a change a person
makes is taken up without a restart), hands what has arrived to `ops.mqtt`
(`store`), and says how each connection stands.

It only ever subscribes. Reading a message is `ops.mqtt.read_message`; this
file is the connection and the loop around it, and nothing here decides what
a message means.

A broker keeps what a client subscribed to under the client's name, and
holds messages for it while it is away (a session that is kept, QoS 1): so a
restart of this service loses nothing the broker was willing to hold.
"""

from __future__ import annotations

import datetime as dt
import logging
import signal
import ssl
import threading
from typing import Any

import psycopg

from plenum.db import connect
from plenum.ops import mqtt

log = logging.getLogger("plenum.mqtt")

EVERY = 5.0  # seconds between two writes
KEEPALIVE = 60
# One listener for a database, whoever starts it: the web app starts one by
# itself (0.31.1) and `plenum mqtt run` is another way to. Two would hold the
# same client names and throw each other off the broker. The one that holds
# this Postgres advisory lock listens; the others wait for it to go.
LOCK = 0x706C6D71  # "plmq"
WAIT = 30.0  # seconds a listener that is not the one waits before it asks again


def _client(cfg: mqtt.ListenConfig, client_id: str | None = None, keep_session: bool = True):
    """A broker client for one source, not yet connected."""
    import paho.mqtt.client as paho

    client = paho.Client(
        paho.CallbackAPIVersion.VERSION2,
        client_id=client_id or cfg.client_id,
        clean_session=not keep_session,
        protocol=paho.MQTTv311,
    )
    if cfg.username:
        client.username_pw_set(cfg.username, cfg.password)
    if cfg.tls:
        client.tls_set(ca_certs=cfg.ca_file or None, cert_reqs=ssl.CERT_REQUIRED)
    client.reconnect_delay_set(min_delay=1, max_delay=120)
    return client


class Link:
    """One source's connection to its broker."""

    def __init__(self, cfg: mqtt.ListenConfig) -> None:
        self.cfg = cfg
        self.collector = mqtt.Collector(cfg.layout, cfg.discover)
        self.connected = False
        self.error: str | None = cfg.problem
        self.subscribed: list[str] | None = None  # set once, when a subscribe has gone out
        self.client: Any = None
        self.stopped = False  # let go of the broker, to be connected again (`_step`)

    def start(self) -> None:
        self.stopped = False
        if self.cfg.problem:
            return
        try:
            self.client = _client(self.cfg)
            self.client.on_connect = self._on_connect
            self.client.on_disconnect = self._on_disconnect
            self.client.on_connect_fail = self._on_connect_fail
            self.client.on_message = self._on_message
            self.client.connect_async(self.cfg.host, self.cfg.port, keepalive=KEEPALIVE)
            self.client.loop_start()
        except Exception as exc:  # noqa: BLE001 - a certificate file that is not there, a bad host
            self.client = None
            self.error = f"{type(exc).__name__}: {exc}"
            log.warning("%s: cannot start: %s", self.cfg.code, self.error)

    def stop(self) -> None:
        self.stopped = True
        if self.client is None:
            return
        try:
            self.client.on_disconnect = None  # meant: nothing to say about it
            self.client.disconnect()
            self.client.loop_stop()
        except Exception:  # noqa: BLE001, S110 - it is going away either way
            pass
        self.client, self.connected = None, False

    # called from the client's own thread
    def _on_connect(self, client, _userdata, _flags, reason_code, _properties=None) -> None:
        if reason_code.is_failure:
            self.connected, self.error = False, f"the broker refused: {reason_code}"
            log.warning("%s: %s", self.cfg.code, self.error)
            return
        gone = [t for t in self.cfg.subscribed if t not in self.cfg.topics]
        if gone:
            client.unsubscribe(gone)
        client.subscribe([(t, 1) for t in self.cfg.topics])
        self.subscribed = list(self.cfg.topics)
        self.connected, self.error = True, None
        log.info("%s: connected to %s:%s", self.cfg.code, self.cfg.host, self.cfg.port)

    def _on_disconnect(self, _client, _userdata, _flags, reason_code, _properties=None) -> None:
        was = self.connected
        self.connected = False
        if was:
            self.error = f"disconnected: {reason_code}"
        elif not self.error:
            # reached, and hung up on before any answer: not a login problem,
            # which a broker answers. An access list in front of it does this.
            self.error = (
                "the broker closed the connection before answering. If the address and "
                "port are right, the broker's host may not allow connections from this "
                "address (an access list or a firewall in front of it)"
            )
        else:
            return  # a refusal is followed by a disconnect that says less: keep the refusal
        log.warning("%s: %s", self.cfg.code, self.error)

    def _on_connect_fail(self, _client, _userdata) -> None:
        self.connected = False
        self.error = f"{self.cfg.host}:{self.cfg.port} cannot be reached"

    def _on_message(self, _client, _userdata, message) -> None:
        self.collector.on_message(message.topic, message.payload, dt.datetime.now(dt.UTC))


def _step(conn: psycopg.Connection, links: dict[str, Link]) -> None:
    """One turn: take up what changed, write what arrived, say how it stands."""
    wanted = {c.node_id: c for c in mqtt.listen_config(conn)}
    for nid in list(links):
        cfg = wanted.get(nid)
        if cfg is None or cfg.fingerprint() != links[nid].cfg.fingerprint():
            links.pop(nid).stop()  # switched off, removed, or to be connected to anew
    for nid, cfg in wanted.items():
        link = links.get(nid)
        if link is None:
            link = links[nid] = Link(cfg)
            link.collector.known, link.collector.bound = mqtt.listed(conn, nid)
            link.start()
        else:
            # how messages are read may change with the connection kept
            link.collector.layout, link.collector.discover = cfg.layout, cfg.discover
            if link.stopped:  # let go of while Postgres was away: what it holds is kept
                link.start()
        drained = link.collector.drain()
        try:
            got = mqtt.store(
                conn, nid, cfg.code, drained, link.connected, link.error, link.subscribed
            )
        except psycopg.Error:
            conn.rollback()
            link.collector.restore(drained)
            raise
        except Exception as exc:  # noqa: BLE001 - one source's batch must not stop the others
            conn.rollback()
            log.error("%s: a batch could not be written and is dropped: %s", cfg.code, exc)
            continue
        if got["listed"] or got["accepted"]:
            log.info("%s: %s values listed, %s samples", cfg.code, got["listed"], got["accepted"])
        if link.collector.dropped:
            log.warning("%s: %s samples dropped: too many held", cfg.code, link.collector.dropped)
            link.collector.dropped = 0
        known, bound = mqtt.listed(conn, nid)
        link.collector.known, link.collector.bound = known, bound
        link.collector.room = max(mqtt.MAX_DISCOVERED - len(known), 0)


def run(
    database_url: str | None = None,
    every: float = EVERY,
    stop: threading.Event | None = None,
) -> int:
    """Listen until stopped (SIGTERM, Ctrl-C, or `stop` set). Only one
    listener listens for a database (`LOCK`): another waits, and takes over
    when the first is gone."""
    import paho.mqtt.client  # noqa: F401 - say now, not at the first source, that it is missing

    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
    links: dict[str, Link] = {}
    conn: psycopg.Connection | None = None
    mine = False  # this is the listener that listens
    try:
        while not stop.is_set():
            try:
                if conn is None or conn.closed:
                    conn, mine = connect(database_url), False
                if not mine:
                    mine = _take(conn)
                    if not mine:
                        stop.wait(WAIT)
                        continue
                    log.info("listening; sources are read every %s s", every)
                _step(conn, links)
            except psycopg.Error as exc:
                # the lock went with the connection: let go of the brokers, so a
                # listener that takes it meanwhile is not thrown off by this one
                for link in links.values():
                    link.stop()
                log.warning("Postgres: %s; samples are held and tried again", exc)
                try:
                    if conn is not None:
                        conn.close()
                except psycopg.Error:
                    pass
                conn, mine = None, False
            stop.wait(every)
    finally:
        for link in links.values():
            link.stop()
        if conn is not None and not conn.closed:
            try:
                for nid, link in links.items():
                    mqtt.store(conn, nid, link.cfg.code, link.collector.drain(), False, "stopped")
            except psycopg.Error:
                pass
            conn.close()
    return 0


def _take(conn: psycopg.Connection) -> bool:
    """Is this the listener that listens? Held until the connection closes."""
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (LOCK,))
        got = cur.fetchone()[0]
    conn.commit()
    return bool(got)


def start_in_background(database_url: str | None = None) -> threading.Event | None:
    """Start the listener in a thread of this process, as the web app does.
    -> the event that stops it, or None when the MQTT library is not
    installed (an install from before it was part of Plenum)."""
    try:
        import paho.mqtt.client  # noqa: F401
    except ModuleNotFoundError:
        log.warning("paho-mqtt is not installed: MQTT sources are not listened to")
        return None
    stop = threading.Event()
    threading.Thread(
        target=run, args=(database_url, EVERY, stop), name="plenum-mqtt", daemon=True
    ).start()
    return stop


def check(cfg: mqtt.ListenConfig, seconds: float = 20.0) -> dict[str, Any]:
    """Try a source's broker, login, topics and layout, and write nothing:
    connect under a name of its own (so the source's connection and what the
    broker holds for it are left alone), listen for `seconds`, and say what
    came and how it was read."""
    out: dict[str, Any] = {
        "connected": False,
        "error": cfg.problem,
        "messages": 0,
        "unreadable": 0,
        "last_unreadable": None,
        "devices": {},
    }
    if cfg.problem:
        return out
    collector = mqtt.Collector(cfg.layout, True)
    done = threading.Event()

    def on_connect(client, _userdata, _flags, reason_code, _properties=None) -> None:
        if reason_code.is_failure:
            out["error"] = f"the broker refused: {reason_code}"
            done.set()
            return
        out["connected"] = True
        client.subscribe([(t, 0) for t in cfg.topics])

    def on_connect_fail(_client, _userdata) -> None:
        out["error"] = f"{cfg.host}:{cfg.port} cannot be reached"
        done.set()

    values: dict[tuple[str, str], Any] = {}

    def on_message(_client, _userdata, message) -> None:
        collector.on_message(message.topic, message.payload, dt.datetime.now(dt.UTC))
        try:
            for r in mqtt.read_message(cfg.layout, message.topic, message.payload):
                values[(r.group, r.external_id)] = (r.device_name, r.name, r.value, r.ts)
        except mqtt.Unreadable:
            pass

    try:
        client = _client(cfg, client_id=f"{cfg.client_id[:50]}-check", keep_session=False)
        client.on_connect, client.on_message = on_connect, on_message
        client.on_connect_fail = on_connect_fail
        client.connect_async(cfg.host, cfg.port, keepalive=KEEPALIVE)
        client.loop_start()
    except Exception as exc:  # noqa: BLE001 - a certificate file that is not there, a bad host
        out["error"] = f"{type(exc).__name__}: {exc}"
        return out
    done.wait(seconds)
    client.disconnect()
    client.loop_stop()
    drained = collector.drain()
    out["messages"] = drained["counts"]["messages"]
    out["unreadable"] = drained["counts"]["unreadable"]
    out["last_unreadable"] = drained["last_unreadable"]
    for (group, _ext), (device, name, value, ts) in sorted(values.items()):
        entry = out["devices"].setdefault(
            f"{group} / {device}" if group else device, {"values": {}, "time": None}
        )
        entry["values"][name] = value
        entry["time"] = ts or "stamped on arrival"
    if not out["connected"] and not out["error"]:
        out["error"] = f"no answer from {cfg.host}:{cfg.port} in {seconds:g} s"
    return out
