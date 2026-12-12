"""Plenum's own MQTT broker (0.32.0; docs/data-integration.md, Plenum's broker).

A site whose devices can publish over MQTT, and that has no broker for them
to publish to, gets one from Plenum. It is a standard Mosquitto, not code of
Plenum's: Plenum writes its settings, its password file and its topic rules,
starts it, tells it when they changed, and stops it (`plenum.mqtt_broker`).
A person never edits a file.

What a person sets is here:

- the broker is on or off, the port devices connect to, and the certificate
  files when devices are to connect encrypted (`set_broker`);
- a login for each device, gateway or system that publishes, with the topics
  it may publish to (`add_broker_login`, `set_broker_login`,
  `remove_broker_login`). A login's password is made by Plenum, shown once,
  and kept only as the hash the broker checks.

Plenum reads its own broker as it reads any other: through an MQTT source
(`ops.mqtt`). The broker has a second listener on the host's loopback for
that, and a login of Plenum's own (`READER`) that may read everything and
publish nothing. Its password is in the credential store under
`READER_CREDENTIAL`, so an MQTT source names it like any broker login.

A device login may publish to its topics and read nothing. Nobody but
Plenum reads.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import re
import secrets
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import credentials as creds
from plenum.ops import mqtt
from plenum.ops.results import Result

READER = "plenum"  # the login Plenum's own listener connects under
READER_CREDENTIAL = "plenum-broker"  # its name in the credential store
LOCAL_HOST = "127.0.0.1"  # where Plenum's listener reaches the broker
MAX_LOGINS = 500
SILENT_AFTER = dt.timedelta(minutes=2)  # the part that runs the broker reports every few seconds

_NAME = re.compile(r"[a-z0-9][a-z0-9_.-]{0,62}")


def password_hash(password: str, salt: bytes | None = None) -> str:
    """A password as the broker's password file holds it (PBKDF2, SHA-512)."""
    salt = salt or secrets.token_bytes(12)
    made = hashlib.pbkdf2_hmac("sha512", password.encode(), salt, 101, 64)
    return f"$7$101${base64.b64encode(salt).decode()}${base64.b64encode(made).decode()}"


@dataclass
class BrokerLogin:
    name: str
    topics: list[str]
    enabled: bool = True
    note: str | None = None
    created_at: dt.datetime | None = None
    created_by: str | None = None
    connected: bool = False
    clients: int = 0  # connections under this login now
    address: str | None = None  # where the last one connected from
    last_seen: dt.datetime | None = None  # it last connected or left


@dataclass
class BrokerResult(Result):
    enabled: bool = False
    port: int = 1883
    local_port: int = 1884
    tls: bool = False
    cert_file: str | None = None
    key_file: str | None = None
    # off | not running (nothing of Plenum is running it: restart Plenum)
    # | running | stopped (it should run and does not: `error` says why)
    status: str = "off"
    since: dt.datetime | None = None
    error: str | None = None
    version: str | None = None  # the Mosquitto found on the host
    reader_connected: bool = False  # Plenum's own listener is connected to it
    source: str | None = None  # the MQTT source that listens to it, when there is one
    logins: list[BrokerLogin] = field(default_factory=list)


@dataclass
class BrokerWrite(Result):
    action: str = "set-broker"
    name: str = ""
    topics: list[str] = field(default_factory=list)
    # a login's password, when this call made one: shown once, never again
    password: str | None = None
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _topics(out: BrokerWrite, topics: list[str] | None, name: str) -> list[str]:
    if topics is None:
        return [f"devices/{name}/#"]
    clean = [t.strip() for t in topics if isinstance(t, str) and t.strip()]
    if not clean or len(clean) > mqtt.MAX_TOPICS:
        out.problems.append(f"give 1 to {mqtt.MAX_TOPICS} topics the login may publish to")
    for t in topics:
        why = mqtt.check_topic(t)
        if why:
            out.problems.append(why)
        elif any(c in t for c in "\n\r") or t != t.strip() and not t.strip():
            out.problems.append("a topic is one line")
    return list(dict.fromkeys(clean))


def broker(conn: psycopg.Connection) -> BrokerResult:
    """Plenum's broker: its settings, whether it is running, and its logins
    with who is connected."""
    out = BrokerResult()
    with conn.cursor() as cur:
        cur.execute(
            "select b.enabled, b.port, b.local_port, b.cert_file, b.key_file, "
            "s.heard_at, s.running, s.since, s.error, s.version, coalesce(s.clients, '{}'), now() "
            "from mqtt_broker b left join mqtt_broker_status s on true"
        )
        row = cur.fetchone()
        (out.enabled, out.port, out.local_port, out.cert_file, out.key_file) = row[:5]
        heard_at, running, out.since, out.error, out.version, clients, now = row[5:]
        out.tls = bool(out.cert_file)
        if not out.enabled:
            out.status, out.error = "off", None
        elif heard_at is None or now - heard_at > SILENT_AFTER:
            out.status, out.error, clients = "not running", None, {}
        else:
            out.status = "running" if running else "stopped"
        if out.status != "running":
            clients = {}
        out.reader_connected = bool(clients.get(READER, {}).get("connected"))
        cur.execute(
            "select n.code from mqtt_source m join acquisition_node n on n.id = m.node_id "
            "join credential c on c.id = m.credential_id where c.name = %s order by n.code limit 1",
            (READER_CREDENTIAL,),
        )
        row = cur.fetchone()
        out.source = row[0] if row else None
        cur.execute(
            "select name, topics, enabled, note, created_at, created_by "
            "from mqtt_broker_login order by name"
        )
        for r in cur.fetchall():
            login = BrokerLogin(*r)
            seen = clients.get(login.name) or {}
            login.connected = bool(seen.get("connected"))
            login.clients = int(seen.get("clients") or 0)
            login.address = seen.get("address")
            if seen.get("at"):
                login.last_seen = dt.datetime.fromisoformat(seen["at"])
            out.logins.append(login)
    conn.rollback()
    return out


def set_broker(
    conn: psycopg.Connection,
    enabled: bool | None = None,
    port: int | None = None,
    local_port: int | None = None,
    cert_file: str | None = None,
    key_file: str | None = None,
    by: str | None = None,
    commit: bool = False,
) -> BrokerWrite:
    """Switch Plenum's broker on or off and say where devices connect; only
    what is given changes. `cert_file` and `key_file` are the certificate and
    its key, files on the Plenum host: with both, devices connect encrypted
    (give both, or "" for both to go back to plain). `local_port` is the
    loopback port Plenum's own listener reads the broker on. The first time
    the broker is switched on Plenum makes its own login to it
    (`READER_CREDENTIAL` in the credential store)."""
    out = BrokerWrite(action="set-broker", name="broker")
    with conn.cursor() as cur:
        cur.execute("select enabled, port, local_port, cert_file, key_file from mqtt_broker")
        was = dict(
            zip(
                ("enabled", "port", "local_port", "cert_file", "key_file"),
                cur.fetchone(),
                strict=True,
            )
        )
        now = dict(was)
        if enabled is not None:
            now["enabled"] = bool(enabled)
        for name, value in (("port", port), ("local_port", local_port)):
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 65535:
                out.problems.append(f"{name.replace('_', ' ')} is a number from 1 to 65535")
            now[name] = value
        if cert_file is not None:
            now["cert_file"] = cert_file.strip() or None
        if key_file is not None:
            now["key_file"] = key_file.strip() or None
        if (now["cert_file"] is None) != (now["key_file"] is None):
            out.problems.append(
                "an encrypted broker needs both the certificate file and its key file"
            )
        if not out.problems and now["port"] == now["local_port"]:
            out.problems.append(
                f"port {now['port']} is the one Plenum itself reads the broker on: "
                "give devices another"
            )
        make_reader = False
        if now["enabled"] and not out.problems:
            cur.execute("select 1 from credential where name = %s", (READER_CREDENTIAL,))
            make_reader = cur.fetchone() is None
            if make_reader:
                try:
                    creds.master_key(cur)
                except creds.MasterKeyError as exc:
                    out.problems.append(
                        f"Plenum keeps its own login to the broker in the credential store: {exc}"
                    )
        if out.problems or not commit:
            conn.rollback()
            return out
        changed = {k: v for k, v in now.items() if v != was[k]}
        if changed:
            sets = ", ".join(f"{name} = %s" for name in changed)
            cur.execute(f"update mqtt_broker set {sets}", tuple(changed.values()))  # noqa: S608
    if make_reader:
        made = creds.set_credential(
            conn,
            READER_CREDENTIAL,
            secrets.token_urlsafe(24),
            username=READER,
            description="Plenum's own login to its broker. Made by Plenum: leave it as it is.",
            actor=by,
            commit=True,
            source_kind=mqtt.CREDENTIAL_KIND,
        )
        if not made.ok:
            out.problems += made.problems
            return out
    else:
        conn.commit()
    out.committed = True
    return out


def add_broker_login(
    conn: psycopg.Connection,
    name: str,
    topics: list[str] | None = None,
    note: str | None = None,
    by: str | None = None,
    commit: bool = False,
) -> BrokerWrite:
    """A login for one device, gateway or system that publishes to Plenum's
    broker. `topics` are what it may publish to (`+` and `#` as in a
    subscription); left out, `devices/<name>/#`. It may read nothing. Plenum
    makes the password and returns it once, in `password`: it is not kept,
    only its hash, so it cannot be shown again (`set_broker_login` with
    `new_password` makes another)."""
    name = (name or "").strip().lower()
    out = BrokerWrite(action="add-broker-login", name=name)
    if not _NAME.fullmatch(name):
        out.problems.append(
            "a login's name is 1 to 63 lowercase letters, digits, _ . - and starts with a "
            "letter or digit"
        )
        return out
    if name == READER:
        out.problems.append(f"{READER!r} is Plenum's own login to the broker")
    out.topics = _topics(out, topics, name)
    with conn.cursor() as cur:
        cur.execute(
            "select count(*), count(*) filter (where name = %s) from mqtt_broker_login", (name,)
        )
        total, same = cur.fetchone()
        if same:
            out.problems.append(f"a login named {name!r} already exists")
        elif total >= MAX_LOGINS:
            out.problems.append(f"the broker holds at most {MAX_LOGINS} logins")
        if out.problems or not commit:
            conn.rollback()
            return out
        out.password = secrets.token_urlsafe(18)
        cur.execute(
            "insert into mqtt_broker_login (name, password_hash, topics, note, created_by) "
            "values (%s, %s, %s, %s, %s)",
            (name, password_hash(out.password), out.topics, (note or "").strip() or None, by),
        )
    conn.commit()
    out.committed = True
    return out


def set_broker_login(
    conn: psycopg.Connection,
    name: str,
    topics: list[str] | None = None,
    enabled: bool | None = None,
    note: str | None = None,
    new_password: bool = False,
    by: str | None = None,
    commit: bool = False,
) -> BrokerWrite:
    """Change a broker login; only what is given changes. `enabled` false:
    the broker turns it away and its connections are closed. `new_password`
    makes a new password, returned once in `password`: the old one stops
    working."""
    name = (name or "").strip().lower()
    out = BrokerWrite(action="set-broker-login", name=name)
    with conn.cursor() as cur:
        cur.execute("select topics from mqtt_broker_login where name = %s", (name,))
        row = cur.fetchone()
        if row is None:
            out.problems.append(f"no broker login {name!r}")
            conn.rollback()
            return out
        out.topics = row[0]
        got: dict[str, Any] = {}
        if topics is not None:
            got["topics"] = out.topics = _topics(out, topics, name)
        if enabled is not None:
            got["enabled"] = bool(enabled)
        if note is not None:
            got["note"] = note.strip() or None
        if out.problems or not commit:
            conn.rollback()
            return out
        if new_password:
            out.password = secrets.token_urlsafe(18)
            got["password_hash"] = password_hash(out.password)
        if got:
            sets = ", ".join(f"{k} = %s" for k in got)
            cur.execute(
                f"update mqtt_broker_login set {sets} where name = %s",  # noqa: S608 - fixed names
                (*got.values(), name),
            )
    conn.commit()
    out.committed = True
    return out


def remove_broker_login(
    conn: psycopg.Connection, name: str, by: str | None = None, commit: bool = False
) -> BrokerWrite:
    """Take a broker login away: the broker turns it away from then on and
    closes its connections. What it sent stays."""
    name = (name or "").strip().lower()
    out = BrokerWrite(action="remove-broker-login", name=name)
    with conn.cursor() as cur:
        cur.execute("select topics from mqtt_broker_login where name = %s", (name,))
        row = cur.fetchone()
        if row is None:
            out.problems.append(f"no broker login {name!r}")
        else:
            out.topics = row[0]
        if out.problems or not commit:
            conn.rollback()
            return out
        cur.execute("delete from mqtt_broker_login where name = %s", (name,))
    conn.commit()
    out.committed = True
    return out


def add_broker_source(
    conn: psycopg.Connection,
    code: str,
    label: str | None = None,
    topics: list[str] | None = None,
    layout: Any = "json",
    by: str | None = None,
    commit: bool = False,
) -> mqtt.MqttSourceWrite:
    """An MQTT source that listens to Plenum's own broker: `add_mqtt_source`
    with the broker's loopback address and port and Plenum's own login filled
    in. `topics` are what to listen to (left out: everything, `#`); `layout`
    is how the messages are read, as for any MQTT source. The broker must
    have been switched on once, which is when Plenum's login to it is made."""
    with conn.cursor() as cur:
        cur.execute("select local_port from mqtt_broker")
        local_port = cur.fetchone()[0]
        cur.execute("select 1 from credential where name = %s", (READER_CREDENTIAL,))
        ready = cur.fetchone() is not None
    conn.rollback()
    if not ready:
        out = mqtt.MqttSourceWrite(code=(code or "").strip().lower())
        out.problems.append("switch Plenum's broker on first: its own login to it is made then")
        return out
    return mqtt.add_mqtt_source(
        conn,
        code,
        LOCAL_HOST,
        label,
        port=local_port,
        tls=False,
        topics=topics or ["#"],
        layout=layout,
        credential=READER_CREDENTIAL,
        by=by,
        commit=commit,
    )


# --- the side that runs the broker --------------------------------------------------------


@dataclass
class RunConfig:
    """What the part of Plenum that runs the broker needs."""

    enabled: bool
    port: int
    local_port: int
    cert_file: str | None
    key_file: str | None
    passwd: str  # the password file's text
    acl: str  # the topic rules' text
    problem: str | None = None  # why it cannot be run as set

    def listeners(self) -> tuple:
        """What a change of means the broker is started anew."""
        return (self.port, self.local_port, self.cert_file, self.key_file)


def run_config(conn: psycopg.Connection) -> RunConfig:
    """The broker as it should run now: its listeners, and the password file
    and topic rules written from the logins. Plenum's own login is written
    from the credential store, so it is always the one its listener uses."""
    with conn.cursor() as cur:
        cur.execute("select enabled, port, local_port, cert_file, key_file from mqtt_broker")
        cfg = RunConfig(*cur.fetchone(), passwd="", acl="")
        if not cfg.enabled:
            conn.rollback()
            return cfg
        passwd: list[str] = []
        acl: list[str] = []
        try:
            secret = creds._decrypt(cur, READER_CREDENTIAL)
            # the same file text for the same password: a new salt each time
            # would read as a change, and the broker would be told to reload
            salt = hashlib.sha256(secret.secret.encode()).digest()[:12]
            passwd.append(f"{READER}:{password_hash(secret.secret, salt)}")
            acl += [f"user {READER}", "topic read #", ""]
        except Exception as exc:  # noqa: BLE001 - no key, a login taken away
            cfg.problem = f"Plenum's own login to the broker cannot be read: {exc}"
        cur.execute(
            "select name, password_hash, topics from mqtt_broker_login where enabled order by name"
        )
        for name, hashed, topics in cur.fetchall():
            passwd.append(f"{name}:{hashed}")
            acl.append(f"user {name}")
            acl += [f"topic write {t}" for t in topics]
            acl.append("")
        cfg.passwd = "\n".join(passwd) + "\n"
        cfg.acl = "\n".join(acl) + "\n"
    conn.rollback()
    return cfg


def report(
    conn: psycopg.Connection,
    running: bool,
    error: str | None,
    version: str | None,
    clients: dict[str, Any],
) -> None:
    """What the part that runs the broker saw, written every few seconds."""
    with conn.cursor() as cur:
        cur.execute(
            """
            insert into mqtt_broker_status (running, since, error, version, clients)
            values (%s, now(), %s, %s, %s::jsonb)
            on conflict (id) do update set
                heard_at = now(),
                since = case when mqtt_broker_status.running is distinct from excluded.running
                             then now() else mqtt_broker_status.since end,
                running = excluded.running, error = excluded.error,
                version = excluded.version, clients = excluded.clients
            """,
            (running, error, version, json.dumps(clients)),
        )
    conn.commit()
