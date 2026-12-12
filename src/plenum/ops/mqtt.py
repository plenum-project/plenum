"""MQTT sources (0.31.0; docs/data-integration.md, MQTT sources).

A third way samples arrive. A device is read by a node. A sync source sends,
through a sender written for it. An **MQTT source** publishes to a broker and
Plenum listens: nothing is installed on the source's side, and nothing
connects in to Plenum.

Plain MQTT says nothing about what a message holds: there is no point list,
no unit and no fixed shape. So a person says how the source's messages are
read, once, as a **layout** (`Layout`): which part of the topic is the
device, where in the message the values are, and whether the message carries
its own time and names. `read_message` turns one message into values by it.

An MQTT source is held exactly as a sync source is (`ops.sync`): the same
node kind, its groups as connections, its values as learned points. What
sends is Plenum's own listener (`plenum.mqtt_listener`), which calls the
intake a sender calls, without a token because it is not outside Plenum. So
the tree on Data integration, binding, publishing and the stream work for it
unchanged, and the rules are the same ones:

- only a bound point takes samples. A value nobody bound is counted and
  dropped;
- a sample older than Postgres keeps, or ahead of Plenum's clock, is not
  taken;
- a sample sent twice is kept once.

What is new, and here: the broker and the layout a person sets
(`add_mqtt_source`, `set_mqtt_source`), what the listener needs to connect
(`listen_config`), what it hands over (`store`), and what it last saw
(`mqtt_sources`).

Plenum subscribes. It never publishes.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
import secrets
import threading
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import sync
from plenum.ops.results import Result

CREDENTIAL_KIND = "mqtt"  # the `source_kind` of a broker login in the credential store
SENDER = "plenum mqtt listener"

MAX_TOPICS = 20
MAX_TOPIC = 200
MAX_MESSAGE = 1_000_000  # bytes: a larger message is not read
MAX_VALUES = 200  # different values read from one message
MAX_RECORDS = 5_000  # records read from a list in one message
MAX_DEPTH = 4  # how deep values are looked for in a message
MAX_DISCOVERED = 50_000  # devices' values listed for one source
NEW_GROUP_EVERY = "1 hour"  # the tuning profile a group gets when it is first seen
MAX_HELD = 200_000  # samples held while Postgres cannot be written to; more are dropped
SILENT_AFTER = dt.timedelta(minutes=2)  # the listener reports every few seconds

_CODE = re.compile(r"[a-z0-9][a-z0-9-]*")
_HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.\-:]*[A-Za-z0-9])?")
_CLIENT_ID = re.compile(r"[A-Za-z0-9_.\-]{1,64}")
_PATH = re.compile(r"[A-Za-z0-9_\-]+(\.[A-Za-z0-9_\-]+)*")


# --- the layout: how one message is read ------------------------------------------


@dataclass
class Layout:
    """How a source's messages are read.

    kind         "json": the message is a JSON object holding one or more
                 values, or a list of records (0.32.1; `_records`). "value":
                 the message is one value, and its topic names it.
    device_part  json: which part of the topic names the device, counted
                 from 1 (`a/b/c`: b is 2). None: the whole topic is the device.
    values_at    json: where the values are in the message, as a dotted path
                 (`object`); "" for the top level. An object, or a list of
                 records.
    time_at      json: where the message's own time is (`time`); None: the
                 sample is stamped when the message arrives.
    name_at      json: where a name for the device is, to show in place of
                 the topic part.
    group_at     json: where the name of what the device belongs to is (an
                 application, a site): the level above devices on Bind.
    """

    kind: str = "json"
    device_part: int | None = None
    values_at: str = ""
    time_at: str | None = None
    name_at: str | None = None
    group_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "device_part": self.device_part,
            "values_at": self.values_at,
            "time_at": self.time_at,
            "name_at": self.name_at,
            "group_at": self.group_at,
        }


# What a person picks from. The first is what a LoRaWAN network server sends
# for an uplink it has decoded (ChirpStack's event topic and JSON, v4).
PRESETS: dict[str, dict[str, Any]] = {
    "lorawan-uplink": {
        "label": "LoRaWAN uplink",
        "about": (
            "A LoRaWAN network server's decoded uplinks: one message a report, the "
            "values under `object`, with the device's name, its application and the time."
        ),
        "topics": ["application/+/device/+/event/up"],
        "layout": {
            "kind": "json",
            "device_part": 4,
            "values_at": "object",
            "time_at": "time",
            "name_at": "deviceInfo.deviceName",
            "group_at": "deviceInfo.applicationName",
        },
    },
    "json": {
        "label": "JSON, several values in a message",
        "about": (
            "Each message is a JSON object with one or more values, or a list of "
            "records that each hold a name and a value. Say which part of the topic "
            "is the device and where the values are."
        ),
        "topics": ["#"],
        "layout": {"kind": "json", "device_part": None, "values_at": ""},
    },
    "value": {
        "label": "One value per topic",
        "about": (
            "Each message is one value (21.4, true, a short text). The last part of the "
            "topic names the value and the rest names the device."
        ),
        "topics": ["#"],
        "layout": {"kind": "value"},
    },
}


def check_layout(raw: Any) -> tuple[Layout, list[str]]:
    """A layout as a person gave it (a preset's name, or its fields) ->
    (the layout, what is wrong with it)."""
    problems: list[str] = []
    if isinstance(raw, str):
        preset = PRESETS.get(raw.strip())
        if preset is None:
            return Layout(), [f"no layout named {raw!r}: one of {', '.join(PRESETS)}"]
        raw = preset["layout"]
    if not isinstance(raw, dict):
        return Layout(), ["a layout is a preset's name or its fields"]
    kind = raw.get("kind", "json")
    if kind not in ("json", "value"):
        problems.append('a layout\'s kind is "json" or "value"')
        kind = "json"
    out = Layout(kind=kind)
    if kind == "value":
        return out, problems
    part = raw.get("device_part")
    if part is not None:
        if isinstance(part, bool) or not isinstance(part, int) or not 1 <= part <= 20:
            problems.append("device_part is the number of a part of the topic, from 1")
        else:
            out.device_part = part
    for name in ("values_at", "time_at", "name_at", "group_at"):
        value = raw.get(name)
        if value is None or value == "":
            continue
        if not isinstance(value, str) or not _PATH.fullmatch(value.strip()):
            problems.append(f"{name} is a dotted path of names, such as deviceInfo.deviceName")
            continue
        setattr(out, name, value.strip())
    return out, problems


def check_topic(topic: Any) -> str | None:
    """What is wrong with a topic filter, or None."""
    if not isinstance(topic, str) or not topic.strip():
        return "a topic is text, such as application/# or site/+/meter"
    topic = topic.strip()
    if len(topic) > MAX_TOPIC:
        return f"a topic is at most {MAX_TOPIC} characters"
    parts = topic.split("/")
    for i, part in enumerate(parts):
        if "#" in part and (part != "#" or i != len(parts) - 1):
            return f"in {topic!r}, # stands alone and comes last"
        if "+" in part and part != "+":
            return f"in {topic!r}, + stands alone between slashes"
    if topic.startswith("$"):
        return "a topic that starts with $ is the broker's own, not a device's"
    return None


class Unreadable(ValueError):
    """A message the layout cannot read; the text says why."""


@dataclass
class Reading:
    """One value read from a message."""

    group: str  # what its device belongs to; "" when the message does not say
    device: str  # the device, as the topic names it
    device_name: str  # what to call the device
    name: str  # the value's name in the message
    value: Any  # a number, true or false, or a short text
    kind: str  # number | bool | string
    ts: str | None  # the message's own time, as text; None: when it arrived

    @property
    def external_id(self) -> str:
        return f"{self.device}/{self.name}"


def _dig(doc: Any, path: str | None) -> Any:
    if not path:
        return doc
    for part in path.split("."):
        if not isinstance(doc, dict) or part not in doc:
            return None
        doc = doc[part]
    return doc


def _scalar(value: Any) -> tuple[Any, str] | None:
    if isinstance(value, bool):
        return value, "bool"
    if isinstance(value, (int, float)):
        return (value, "number") if math.isfinite(value) else None
    if isinstance(value, str) and value and len(value) <= sync.MAX_TEXT:
        return value, "string"
    return None


# The names a record in a list is read by, tried in this order. A record is one
# value when it has one of `_RECORD_VALUE`; then one of `_RECORD_NAME` names it
# and one of `_RECORD_TIME` is when it was measured.
_RECORD_NAME = ("id", "name", "point", "tag", "key")
_RECORD_VALUE = ("value", "val", "v")
_RECORD_TIME = ("time", "ts", "timestamp", "t")


def _record_time(record: dict) -> Any:
    """A record's own time, where it has one Plenum can read."""
    for key in _RECORD_TIME:
        when = record.get(key)
        if isinstance(when, (str, int, float)) and not isinstance(when, bool):
            if sync._when(when) is not None:
                return when
    return None


def _records(items: list, name: str, depth: int, out: list[tuple[str, Any, str, Any]]) -> None:
    """A list of records, read. A record with a value (`{"id": "sat", "value":
    21.4}`) is that value, named by the record, or by the list where the
    record names nothing (one point's readings over time). A record without
    one is a thing with values of its own (`{"name": "ahu1", "sat": 21.4}`),
    each named `<record>.<value>`. Either may carry the time it was measured."""
    prefix = f"{name}." if name else ""
    for i, record in enumerate(items[:MAX_RECORDS]):
        if len(out) >= MAX_RECORDS:
            return
        if not isinstance(record, dict):
            continue
        ts = _record_time(record)
        label = next(
            (
                str(record[k]).strip()
                for k in _RECORD_NAME
                if isinstance(record.get(k), (str, int))
                and not isinstance(record.get(k), bool)
                and str(record[k]).strip()
            ),
            None,
        )
        value_key = next((k for k in _RECORD_VALUE if k in record), None)
        if value_key is not None:
            got = _scalar(record[value_key])
            if got is not None:
                out.append((f"{prefix}{label}" if label else (name or "value"), *got, ts))
            continue
        # no value of its own: its fields are the values
        if label is None and i >= 16:
            continue  # as a list of plain values: a place in a long list names nothing
        inner: list[tuple[str, Any, str, Any]] = []
        used = {k for k in (*_RECORD_NAME, *_RECORD_TIME) if k in record}
        fields = {k: v for k, v in record.items() if k not in used}
        if depth < MAX_DEPTH:
            _flatten(fields, f"{prefix}{label or i}.", depth + 1, inner)
        out.extend((n, v, k, t if t is not None else ts) for n, v, k, t in inner)


def _flatten(doc: dict, prefix: str, depth: int, out: list[tuple[str, Any, str, Any]]) -> None:
    """The values in a JSON object as (name, value, kind, own time or None)."""
    for key, value in doc.items():
        if len(out) >= MAX_RECORDS:
            return
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            if depth < MAX_DEPTH:
                _flatten(value, name + ".", depth + 1, out)
            continue
        if isinstance(value, list):
            if any(isinstance(item, dict) for item in value):
                _records(value, name, depth, out)
                continue
            # a short list of plain values is values
            for i, item in enumerate(value[:16]):
                got = _scalar(item)
                if got is not None and len(out) < MAX_RECORDS:
                    out.append((f"{name}.{i}", *got, None))
            continue
        got = _scalar(value)
        if got is not None:
            out.append((name, *got, None))


def _label(value: Any) -> str | None:
    return sync._text(value, sync.MAX_NAME)


def read_message(layout: Layout, topic: str, payload: bytes) -> list[Reading]:
    """One message as the values it holds. Raises `Unreadable`, with the
    reason, for a message the layout does not fit. A reading's `ts` is the
    message's own time when the layout names one and the message has it;
    otherwise None, and the caller stamps it."""
    if len(payload) > MAX_MESSAGE:
        raise Unreadable(f"larger than {MAX_MESSAGE:,} bytes")
    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Unreadable("not text") from exc
    if layout.kind == "value":
        device, _, name = topic.rpartition("/")
        try:
            value = json.loads(text)
        except ValueError:
            value = text.strip()
        got = _scalar(value)
        if got is None or not name:
            raise Unreadable("not one value")
        device = device or name
        if len(device) + len(name) + 1 > sync.MAX_ID:
            raise Unreadable("its topic is too long")
        return [Reading("", device, device, name, got[0], got[1], None)]
    try:
        doc = json.loads(text)
    except ValueError as exc:
        raise Unreadable("not JSON") from exc
    if not isinstance(doc, (dict, list)):
        raise Unreadable("not a JSON object or a list of records")
    if layout.device_part:
        parts = topic.split("/")
        if len(parts) < layout.device_part or not parts[layout.device_part - 1]:
            raise Unreadable(f"its topic has no part {layout.device_part}")
        device = parts[layout.device_part - 1]
    else:
        device = topic
    values = _dig(doc, layout.values_at)
    found: list[tuple[str, Any, str, Any]] = []
    if isinstance(values, dict):
        _flatten(values, "", 1, found)
    elif isinstance(values, list):
        # the values are a list of records, with no name of its own
        _records(values, "", 1, found)
    else:
        at = repr(layout.values_at) if layout.values_at else "the top level"
        raise Unreadable(f"no values at {at}")
    if not layout.values_at:
        # at the top level, what the layout reads as time and names is not a value
        skip = {p for p in (layout.time_at, layout.name_at, layout.group_at) if p}
        found = [f for f in found if f[0] not in skip]
    if not found:
        raise Unreadable("no values in it")
    when = _dig(doc, layout.time_at) if layout.time_at else None
    ts = when if isinstance(when, (str, int, float)) and not isinstance(when, bool) else None
    if ts is not None and sync._when(ts) is None:
        ts = None  # a time Plenum cannot read: the arrival stands in
    name = (_label(_dig(doc, layout.name_at)) if layout.name_at else None) or device
    group = (_label(_dig(doc, layout.group_at)) if layout.group_at else None) or ""
    out = []
    names: set[str] = set()
    for field_name, value, kind, own in found:
        if len(device) + len(field_name) + 1 > sync.MAX_ID:
            continue
        if field_name not in names:
            if len(names) >= MAX_VALUES:
                continue
            names.add(field_name)
        # a record's own time comes before the message's
        out.append(
            Reading(group, device, name, field_name, value, kind, own if own is not None else ts)
        )
    if not out:
        raise Unreadable("its topic is too long")
    return out


# --- what the listener collects between two writes ---------------------------------


class Collector:
    """What one source's messages amount to since the last `drain`: the
    values not seen before (to be listed), the samples of bound points, and
    the counts. `on_message` is called from the broker client's thread and
    `drain` from the listener's, so both hold the lock."""

    def __init__(self, layout: Layout, discover: bool = True) -> None:
        self.layout = layout
        self.discover = discover
        self.known: set[tuple[str, str]] = set()  # (group, external id) already listed
        self.bound: set[tuple[str, str]] = set()  # ... and bound to a point
        self.room = MAX_DISCOVERED  # how many more values may be listed
        self._lock = threading.Lock()
        self._new: dict[tuple[str, str], dict[str, Any]] = {}
        self._samples: dict[tuple[str, str], list[list[Any]]] = {}
        self._counts = {"messages": 0, "unreadable": 0, "unbound": 0}
        self._last_unreadable: str | None = None
        self._last_message: dt.datetime | None = None
        self._held = 0  # samples waiting to be written
        self.dropped = 0  # samples let go because too many were waiting

    def on_message(self, topic: str, payload: bytes, arrived: dt.datetime) -> None:
        """Take one message. `arrived` is UTC."""
        try:
            readings = read_message(self.layout, topic, payload)
        except Unreadable as exc:
            with self._lock:
                self._counts["messages"] += 1
                self._counts["unreadable"] += 1
                self._last_unreadable = f"{topic[:120]}: {exc}"
                self._last_message = arrived
            return
        stamp = arrived.astimezone(dt.UTC).isoformat()
        with self._lock:
            self._counts["messages"] += 1
            self._last_message = arrived
            for r in readings:
                key = (r.group, r.external_id)
                if key not in self.known and self.discover and len(self._new) < self.room:
                    self._new.setdefault(
                        key,
                        {
                            "id": r.external_id,
                            "name": r.name,
                            "group": r.group,
                            "kind": r.kind,
                            "attributes": {
                                "equip": r.device_name,
                                "device": r.device,
                                "topic": topic[:MAX_TOPIC],
                            },
                        },
                    )
                if key in self.bound:
                    if self._held >= MAX_HELD:
                        self.dropped += 1
                        continue
                    self._samples.setdefault(key, []).append([r.ts or stamp, r.value])
                    self._held += 1
                else:
                    self._counts["unbound"] += 1

    def drain(self) -> dict[str, Any]:
        """What has gathered, handed over once."""
        with self._lock:
            out = {
                "points": list(self._new.values()),
                "samples": [
                    {"group": g, "id": ext, "samples": rows}
                    for (g, ext), rows in self._samples.items()
                ],
                "counts": dict(self._counts),
                "last_unreadable": self._last_unreadable,
                "last_message": self._last_message,
            }
            self.known.update(self._new)
            self._new, self._samples, self._held = {}, {}, 0
            self._counts = {"messages": 0, "unreadable": 0, "unbound": 0}
            self._last_unreadable = None
            return out

    def restore(self, drained: dict[str, Any]) -> None:
        """Take back what `drain` handed over and could not be written, so
        it is handed over again."""
        with self._lock:
            for p in drained["points"]:
                key = (p["group"], p["id"])
                self.known.discard(key)
                self._new.setdefault(key, p)
            for s in drained["samples"]:
                key = (s["group"], s["id"])
                self._samples[key] = s["samples"] + self._samples.get(key, [])
                self._held += len(s["samples"])
            for name, n in drained["counts"].items():
                self._counts[name] += n
            self._last_unreadable = self._last_unreadable or drained["last_unreadable"]
            self._last_message = self._last_message or drained["last_message"]


# --- results ------------------------------------------------------------------------


@dataclass
class MqttSource:
    code: str
    label: str
    host: str
    port: int
    tls: bool
    ca_file: str | None
    credential: str | None  # the name of the broker login in the credential store
    client_id: str
    topics: list[str]
    layout: dict[str, Any]
    discover: bool
    enabled: bool
    groups: int = 0  # what its devices belong to: one entry each on Data sources
    points: int = 0  # the values it has listed
    bound_points: int = 0
    samples: int = 0  # taken, in all
    refused: int = 0  # of bound points and still not taken (too old, a wrong clock)
    last_refusal: str | None = None
    # off | no listener (nothing is listening: the web app is not running or
    # was started with PLENUM_MQTT=off, and no `plenum mqtt run` is either)
    # | connected | not connected
    status: str = "no listener"
    since: dt.datetime | None = None  # connected, or not, since
    last_error: str | None = None
    last_message_at: dt.datetime | None = None
    messages: int = 0
    unreadable: int = 0
    unbound: int = 0
    last_unreadable: str | None = None


@dataclass
class MqttSourcesResult(Result):
    sources: list[MqttSource] = field(default_factory=list)
    presets: dict[str, Any] = field(default_factory=dict)


@dataclass
class MqttSourceWrite(Result):
    action: str = "add-mqtt-source"
    code: str = ""
    label: str = ""
    client_id: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- a person's side ------------------------------------------------------------------


def _source_row(cur: psycopg.Cursor, ref: str) -> tuple[str, str, str]:
    cur.execute(
        "select n.id::text, n.code, n.label, m.node_id is not null from acquisition_node n "
        "left join mqtt_source m on m.node_id = n.id where n.code = %s or n.id::text = %s",
        (ref.strip().lower(), ref.strip()),
    )
    row = cur.fetchone()
    if row is None:
        raise LookupError(f"no MQTT source {ref!r}")
    if not row[3]:
        raise LookupError(f"{row[1]} is not an MQTT source")
    return row[0], row[1], row[2]


def _checked(
    cur: psycopg.Cursor,
    out: MqttSourceWrite,
    host: str | None,
    port: int | None,
    topics: list[str] | None,
    layout: Any,
    credential: str | None,
    ca_file: str | None,
    client_id: str | None,
    own: str | None = None,
) -> dict[str, Any]:
    """Check what a person gave; only what was given is in the answer."""
    got: dict[str, Any] = {}
    if host is not None:
        host = host.strip()
        if "://" in host or "/" in host or not _HOST.fullmatch(host) or len(host) > 253:
            out.problems.append("host is the broker's name or address alone, such as 10.0.0.5")
        got["host"] = host
    if port is not None:
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            out.problems.append("port is a number from 1 to 65535")
        got["port"] = port
    if topics is not None:
        clean = [t.strip() for t in topics if isinstance(t, str) and t.strip()]
        if not clean or len(clean) > MAX_TOPICS:
            out.problems.append(f"give 1 to {MAX_TOPICS} topics to listen to")
        for t in topics:
            why = check_topic(t)
            if why:
                out.problems.append(why)
        got["topics"] = list(dict.fromkeys(clean))
    if layout is not None:
        made, why = check_layout(layout)
        out.problems += why
        got["layout"] = json.dumps(made.to_dict())
    if credential is not None:
        name = credential.strip().lower().removeprefix("secret://plenum/")
        if not name:
            got["credential_id"] = None
        else:
            cur.execute("select id::text, source_kind from credential where name = %s", (name,))
            row = cur.fetchone()
            if row is None:
                out.problems.append(
                    f"no login named {name!r}: add it under MQTT, Credentials, first"
                )
            elif row[1] != CREDENTIAL_KIND:
                out.problems.append(f"{name} is a {row[1]} login, not a broker's")
            else:
                got["credential_id"] = row[0]
    if ca_file is not None:
        got["ca_file"] = ca_file.strip() or None
    if client_id is not None:
        client_id = client_id.strip()
        if not _CLIENT_ID.fullmatch(client_id):
            out.problems.append(
                "a client name is 1 to 64 letters, digits, _ . - and may not be empty"
            )
        else:
            cur.execute(
                "select n.code from mqtt_source m join acquisition_node n on n.id = m.node_id "
                "where m.client_id = %s and n.id::text is distinct from %s",
                (client_id, own),
            )
            row = cur.fetchone()
            if row:
                out.problems.append(
                    f"the client name {client_id!r} is {row[0]}'s: a broker keeps one "
                    "connection a name, so two sources may not share one"
                )
        got["client_id"] = client_id
    return got


def add_mqtt_source(
    conn: psycopg.Connection,
    code: str,
    host: str,
    label: str | None = None,
    port: int | None = None,
    tls: bool = True,
    topics: list[str] | None = None,
    layout: Any = "lorawan-uplink",
    credential: str | None = None,
    ca_file: str | None = None,
    client_id: str | None = None,
    by: str | None = None,
    commit: bool = False,
) -> MqttSourceWrite:
    """A broker Plenum listens to. `code` names the source in provenance and
    starts its points' paths. `layout` is a preset's name (`PRESETS`) or a
    layout's fields; with no `topics` the preset's are used. `port` is 8883
    with TLS and 1883 without unless given. `credential` names a broker
    login in the credential store. Plenum makes the client name it connects
    under unless one is given: a broker keeps one connection a name, so it
    must not be one another system uses. The listener (`plenum mqtt run`)
    picks the source up within seconds."""
    code = (code or "").strip().lower()
    label = (label or "").strip() or code
    out = MqttSourceWrite(code=code, label=label)
    if not _CODE.fullmatch(code):
        out.problems.append("code must be lowercase letters, digits and dashes")
        return out
    if topics is None and isinstance(layout, str) and layout.strip() in PRESETS:
        topics = list(PRESETS[layout.strip()]["topics"])
    if port is None:
        port = 8883 if tls else 1883
    if client_id is None:
        client_id = f"plenum-{code[:40]}-{secrets.token_hex(3)}"
    with conn.cursor() as cur:
        cur.execute("select kind from acquisition_node where code = %s", (code,))
        if cur.fetchone():
            out.problems.append(f"a data source with the code {code!r} already exists")
        got = _checked(
            cur, out, host or "", port, topics or [], layout, credential, ca_file, client_id
        )
        out.client_id = got.get("client_id", "")
        if out.problems or not commit:
            conn.rollback()
            return out
        cur.execute(
            "insert into acquisition_node (code, label, kind) values (%s, %s, %s) "
            "returning id::text",
            (code, label, sync.KIND),
        )
        nid = cur.fetchone()[0]
        cur.execute(
            "insert into source_system (code, label, kind) values (%s, %s, 'bms') "
            "on conflict (code) do nothing",
            (sync.SOURCE_PREFIX + code, f"MQTT source {label}"),
        )
        cur.execute(
            "insert into mqtt_source (node_id, host, port, tls, ca_file, credential_id, "
            "client_id, topics, layout) values (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)",
            (
                nid,
                got["host"],
                got["port"],
                bool(tls),
                got.get("ca_file"),
                got.get("credential_id"),
                got["client_id"],
                got["topics"],
                got["layout"],
            ),
        )
    conn.commit()
    out.committed = True
    return out


def set_mqtt_source(
    conn: psycopg.Connection,
    source: str,
    label: str | None = None,
    host: str | None = None,
    port: int | None = None,
    tls: bool | None = None,
    topics: list[str] | None = None,
    layout: Any = None,
    credential: str | None = None,
    ca_file: str | None = None,
    client_id: str | None = None,
    discover: bool | None = None,
    enabled: bool | None = None,
    by: str | None = None,
    commit: bool = False,
) -> MqttSourceWrite:
    """Change an MQTT source; only what is given changes. `credential` ""
    takes the login away, `ca_file` "" the certificate file. `discover`
    false: devices and values not seen before are no longer listed.
    `enabled` false: the listener disconnects from its broker. The listener
    takes a change up within seconds and reconnects when the broker, the
    login or the topics changed."""
    out = MqttSourceWrite(action="set-mqtt-source")
    with conn.cursor() as cur:
        try:
            nid, out.code, out.label = _source_row(cur, source)
        except LookupError as exc:
            out.problems.append(str(exc))
            conn.rollback()
            return out
        got = _checked(
            cur, out, host, port, topics, layout, credential, ca_file, client_id, own=nid
        )
        if tls is not None:
            got["tls"] = bool(tls)
        if discover is not None:
            got["discover"] = bool(discover)
        if enabled is not None:
            got["enabled"] = bool(enabled)
        if label is not None and label.strip():
            out.label = label.strip()
        cur.execute("select client_id from mqtt_source where node_id = %s", (nid,))
        out.client_id = got.get("client_id") or cur.fetchone()[0]
        if out.problems or not commit:
            conn.rollback()
            return out
        if label is not None and label.strip():
            cur.execute("update acquisition_node set label = %s where id = %s", (out.label, nid))
        if got:
            sets = ", ".join(
                f"{name} = %s" + ("::jsonb" if name == "layout" else "") for name in got
            )
            cur.execute(
                f"update mqtt_source set {sets} where node_id = %s",  # noqa: S608 - fixed names
                (*got.values(), nid),
            )
    conn.commit()
    out.committed = True
    return out


def mqtt_sources(conn: psycopg.Connection) -> MqttSourcesResult:
    """The MQTT sources: the broker and layout of each, whether the listener
    is connected to it, and what it has heard and taken."""
    out = MqttSourcesResult(presets=PRESETS)
    with conn.cursor() as cur:
        cur.execute(
            """
            select n.code, n.label, m.host, m.port, m.tls, m.ca_file, cr.name, m.client_id,
                   m.topics, m.layout, m.discover, m.enabled,
                   (select count(*) from connection c where c.node_id = n.id),
                   (select count(*) from connection c
                      join connection_point cp on cp.connection_id = c.id
                     where c.node_id = n.id and cp.missing_since is null),
                   (select count(*) from connection c
                      join connection_point cp on cp.connection_id = c.id
                      join point p on p.connection_point_id = cp.id
                     where c.node_id = n.id),
                   coalesce(k.samples, 0), coalesce(k.refused, 0), k.last_refusal,
                   s.heard_at, s.connected, s.since, s.last_error, s.last_message_at,
                   coalesce(s.messages, 0), coalesce(s.unreadable, 0), coalesce(s.unbound, 0),
                   s.last_unreadable, now()
            from mqtt_source m
            join acquisition_node n on n.id = m.node_id
            left join credential cr on cr.id = m.credential_id
            left join sync_contact k on k.node_id = n.id
            left join mqtt_status s on s.node_id = n.id
            order by n.code
            """
        )
        for row in cur.fetchall():
            (*head, heard_at, connected, since, error, last_message_at) = row[:23]
            messages, unreadable, unbound, last_unreadable, now = row[23:]
            s = MqttSource(*head)
            s.since, s.last_error, s.last_message_at = since, error, last_message_at
            s.messages, s.unreadable, s.unbound = messages, unreadable, unbound
            s.last_unreadable = last_unreadable
            if not s.enabled:
                s.status = "off"
            elif heard_at is None or now - heard_at > SILENT_AFTER:
                s.status = "no listener"
            else:
                s.status = "connected" if connected else "not connected"
            out.sources.append(s)
    conn.rollback()
    return out


# --- the listener's side ----------------------------------------------------------------


@dataclass
class ListenConfig:
    """What the listener needs to connect to one source's broker."""

    node_id: str
    code: str
    host: str
    port: int
    tls: bool
    ca_file: str | None
    username: str | None
    password: str | None
    client_id: str
    topics: list[str]
    layout: Layout
    discover: bool
    subscribed: list[str] = field(default_factory=list)  # what was last subscribed to
    problem: str | None = None  # why it cannot be connected to (a login that cannot be read)

    def fingerprint(self) -> tuple:
        """What a change of means a new connection."""
        return (
            self.host,
            self.port,
            self.tls,
            self.ca_file,
            self.username,
            self.password,
            self.client_id,
            tuple(self.topics),
        )


def listen_config(conn: psycopg.Connection) -> list[ListenConfig]:
    """The sources to listen to, with the broker login decrypted. For the
    listener on the Plenum host only: never return this to a caller."""
    from plenum.ops.credentials import _decrypt

    out: list[ListenConfig] = []
    with conn.cursor() as cur:
        cur.execute(
            """
            select n.id::text, n.code, m.host, m.port, m.tls, m.ca_file, cr.name, m.client_id,
                   m.topics, m.layout, m.discover, coalesce(s.subscribed, '{}')
            from mqtt_source m
            join acquisition_node n on n.id = m.node_id
            left join credential cr on cr.id = m.credential_id
            left join mqtt_status s on s.node_id = n.id
            where m.enabled
            order by n.code
            """
        )
        for (
            nid,
            code,
            host,
            port,
            tls,
            ca_file,
            cred,
            client_id,
            topics,
            layout,
            disc,
            subscribed,
        ) in cur.fetchall():
            made, _ = check_layout(layout)
            cfg = ListenConfig(
                nid, code, host, port, tls, ca_file, None, None, client_id, list(topics), made, disc
            )
            cfg.subscribed = list(subscribed)
            if cred:
                try:
                    secret = _decrypt(cur, cred)
                    cfg.username, cfg.password = secret.username, secret.secret
                except Exception as exc:  # noqa: BLE001 - no key, or one that does not open it
                    cfg.problem = f"its login {cred} cannot be read: {exc}"
            out.append(cfg)
    conn.rollback()
    return out


def listed(conn: psycopg.Connection, node_id: str) -> tuple[set, set]:
    """-> (every value the source has listed, the ones bound to a point in an
    enabled group), each as (group, external id), the way samples are keyed."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select coalesce(c.driver_config ->> 'sync_group', ''), cp.external_id,
                   p.topic is not null and c.enabled
            from connection c
            join connection_point cp on cp.connection_id = c.id
            left join point p on p.connection_point_id = cp.id
            where c.node_id = %s
            """,
            (node_id,),
        )
        rows = cur.fetchall()
    conn.rollback()
    return {(g, e) for g, e, _ in rows}, {(g, e) for g, e, b in rows if b}


def store(
    conn: psycopg.Connection,
    node_id: str,
    code: str,
    drained: dict[str, Any],
    connected: bool,
    error: str | None = None,
    subscribed: list[str] | None = None,
) -> dict[str, int]:
    """Hand over what a source's `Collector` gathered, and say how its
    connection stands: the values not seen before are listed, the samples of
    bound points written, and the counts kept for `mqtt_sources`."""
    out = {"listed": 0, "accepted": 0}
    counts = drained["counts"]
    with conn.cursor() as cur:
        if drained["points"]:
            cur.execute("select id from connection where node_id = %s", (node_id,))
            before = [r[0] for r in cur.fetchall()]
            # in parts: a first hour on a busy broker can list many at once
            for i in range(0, len(drained["points"]), sync.MAX_POINTS):
                got = sync.take_points(
                    cur, node_id, code, drained["points"][i : i + sync.MAX_POINTS], listing=False
                )
                out["listed"] += got["added"]
            # a group seen for the first time: devices report when they choose,
            # so it is expected to be heard from every hour, not every 15 minutes
            cur.execute(
                "update connection set tuning_id = t.id from tuning_profile t "
                "where connection.node_id = %s and not (connection.id = any(%s)) "
                "and t.kind = %s and t.name = %s",
                (node_id, before, sync.KIND, NEW_GROUP_EVERY),
            )
        if drained["samples"] or drained["points"]:
            sync._seen(cur, node_id, SENDER)
        if drained["samples"]:
            taken, _ = sync.take_samples(cur, node_id, drained["samples"])
            out["accepted"] = taken["accepted"]
        cur.execute(
            """
            insert into mqtt_status (node_id, connected, since, last_error, last_message_at,
                messages, unreadable, unbound, last_unreadable, subscribed)
            values (%(n)s, %(c)s, now(), %(e)s, %(m)s, %(msg)s, %(bad)s, %(unb)s, %(why)s,
                coalesce(%(sub)s::text[], '{}'))
            on conflict (node_id) do update set
                heard_at = now(),
                since = case when mqtt_status.connected is distinct from excluded.connected
                             then now() else mqtt_status.since end,
                connected = excluded.connected,
                last_error = case when excluded.connected then null
                                  else coalesce(excluded.last_error, mqtt_status.last_error) end,
                last_message_at = coalesce(excluded.last_message_at, mqtt_status.last_message_at),
                messages = mqtt_status.messages + excluded.messages,
                unreadable = mqtt_status.unreadable + excluded.unreadable,
                unbound = mqtt_status.unbound + excluded.unbound,
                last_unreadable = coalesce(excluded.last_unreadable, mqtt_status.last_unreadable),
                subscribed = coalesce(%(sub)s::text[], mqtt_status.subscribed)
            """,
            {
                "n": node_id,
                "c": connected,
                "e": (error or None) and str(error)[:500],
                "m": drained["last_message"],
                "msg": counts["messages"],
                "bad": counts["unreadable"],
                "unb": counts["unbound"],
                "why": drained["last_unreadable"],
                "sub": subscribed,
            },
        )
    conn.commit()
    return out
