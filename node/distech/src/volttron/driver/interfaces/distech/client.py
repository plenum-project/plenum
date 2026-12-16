"""HTTP client for one Distech ECLYPSE controller, REST API v1 or v2.

Which API a controller serves is decided once, at the first call (`detect`), by the
rule two existing integrations in production use at one owner follow — verified live on
both generations:

1. **v2 probe.** ``GET /api/rest`` (absolute, not under a version root). A 2xx **JSON** reply
   that names version 2 -> v2. Only JSON counts: an ECLYPSE serves an HTML page, from a
   product whose own name contains "eclypse", on paths it does not recognize.
2. **v1 verify.** Otherwise ``GET /api/rest/v1/info/device``; 200 JSON -> v1.
3. Neither -> `EclypseError` naming what each step saw.

Detection is by API, never by model: a v1 unit reports ``hostType: "eclypse"`` too.

What differs (seen on live controllers of both generations):

=========================  ===============================  ==========================================
                           v1                               v2
=========================  ===============================  ==========================================
BACnet tree                /protocols/bacnet/local/objects  /services/bacnet/local/objects
bulk-read body key         propertyReferences               property-references (camelCase -> 400)
reply envelope             bare list                        {"results": [...]}
``instance: -1``           fans out to every instance       NOT a fan-out (N copies of one object)
learn a type               list instances, then bulk-read   GET the plural collection (one request)
collection URL segment     —                                dashed plural: analog-values
units                      display label (" cfm")           BACnet enum name (DegreesFahrenheit)
=========================  ===============================  ==========================================

Present values are text-encoded in bulk reads on both: analog a numeric string ("NaN" = no
value), binary "Active"/"Inactive", multi-state a number. An error comes back *as the value*
("errorClass=..., errorCode=..."), as an error object, or as error keys on the entry; all three
mean "no value", never a value.

Transport is a ``requests.Session`` (injectable, so tests run without a controller). HTTP Basic
auth on every request (both APIs accept it). Retries on connection errors and 5xx; 4xx raise.
"""

from __future__ import annotations

import json
import logging
import math
import time
from dataclasses import dataclass
from typing import Any

import requests

_log = logging.getLogger(__name__)

V1_BASE = "/api/rest/v1"
V2_BASE = "/api/rest/v2"
V1_OBJECTS = "/protocols/bacnet/local/objects"
V2_OBJECTS = "/services/bacnet/local/objects"
RPM = "/read-property-multiple"

# Object types that carry a present-value a poller cares about: camelCase (bulk-read references)
# -> dashed singular (v1 URL paths).
POINT_OBJECT_TYPES: dict[str, str] = {
    "analogInput": "analog-input",
    "analogOutput": "analog-output",
    "analogValue": "analog-value",
    "binaryInput": "binary-input",
    "binaryOutput": "binary-output",
    "binaryValue": "binary-value",
    "multiStateInput": "multi-state-input",
    "multiStateOutput": "multi-state-output",
    "multiStateValue": "multi-state-value",
}
# Writable by protocol: Output and Value objects have a priority array; Inputs do not.
WRITABLE_TYPES = frozenset(
    {"analogOutput", "analogValue", "binaryOutput", "binaryValue", "multiStateOutput", "multiStateValue"}
)

# v2 reports units as BACnet enum names. Mapped exactly; an enum not here gets no unit (and a
# warning), never a guess. Every entry was seen on a live v2 ECLYPSE.
V2_UNITS: dict[str, str] = {
    "DegreesFahrenheit": "°F",
    "DeltaDegreesFahrenheit": "Δ°F",
    "Percent": "%",
    "CubicFeetPerMinute": "cfm",
    "InchesOfWater": "inH₂O",
    "PartsPerMillion": "ppm",
    "Seconds": "s",
    "Minutes": "min",
    "Hours": "h",
    "NoUnits": "",
}

ERROR_VALUE_PREFIXES = ("errorclass=", "errorcode=")
_ERROR_KEYS = ("errorClass", "errorCode", "error", "error-class", "error-code", "$error")
_ENVELOPE_KEYS = (
    "results",
    "result",
    "objects",
    "values",
    "items",
    "propertyReferences",
    "property-references",
)


def is_error_value(value: object) -> bool:
    """The text an unreadable property comes back as (observed on ECY-VAV 1.19), or an error
    object in the value slot. A prefix test, so 'AirFlowStdErr' is still a value."""
    if isinstance(value, str):
        return value.lstrip().lower().startswith(ERROR_VALUE_PREFIXES)
    if isinstance(value, dict):
        return any(k in value for k in _ERROR_KEYS)
    return False


def to_camel(name: str) -> str:
    """'analog-input' -> 'analogInput'; 'present-value' -> 'presentValue'. CamelCase passes through."""
    if "-" not in name:
        return name
    head, *rest = name.split("-")
    return head + "".join(p.capitalize() for p in rest)


def to_dashed(name: str) -> str:
    """'analogInput' -> 'analog-input'. Dashed passes through."""
    if "-" in name:
        return name
    return "".join("-" + c.lower() if c.isupper() else c for c in name)


def _norm(name: str) -> str:
    """For comparing type/property spellings: the controller does not echo back the spelling it
    was sent ('multistateValue' comes back 'multiStateValue')."""
    return name.replace("-", "").lower()


def v2_segment(object_type: str) -> str:
    """The v2 collection segment: dashed and PLURAL ('analog-values'; the singular 404s).
    Pluralize the last dashed word, '-es' after a sibilant."""
    dashed = to_dashed(object_type)
    head, _, last = dashed.rpartition("-")
    plural = last + ("es" if last.endswith(("s", "x", "z", "ch", "sh")) else "s")
    return f"{head}-{plural}" if head else plural


def decode_present_value(object_type: str, value: Any) -> Any:
    """Analog -> float (NaN/'NaN' -> None: a gap, not a number); binary -> bool; multi-state ->
    int when numeric, else the state text. None when it does not decode."""
    if value is None or is_error_value(value):
        return None
    t = to_camel(object_type)
    if t.startswith("analog"):
        try:
            v = float(value)
        except (TypeError, ValueError):
            return None
        return None if math.isnan(v) else v
    if t.startswith("binary"):
        if isinstance(value, bool):
            return value
        low = str(value).strip().lower()
        if low in ("active", "true", "on", "1"):
            return True
        if low in ("inactive", "false", "off", "0"):
            return False
        return None
    if t.startswith("multiState"):
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
        s = str(value).strip()
        return int(s) if s.isdigit() else s
    return value


def _state_name(item: Any) -> str:
    if isinstance(item, dict):
        item = next((item[k] for k in ("value", "text", "name") if k in item), "")
    if item is None or isinstance(item, (dict, list, tuple)):
        return ""
    return str(item).strip().strip("\"'").strip()


def decode_state_text(value: Any) -> tuple[str, ...]:
    """The names of a multi-state object's states, in order (the first is state 1), from its
    state-text property however the controller wrote it: a list, an object keyed by state
    number, JSON in a string, or one string of names set apart by commas or semicolons, with
    or without brackets around it. () when there is nothing to read, when it is an error, or
    when it does not come apart into at least two names: a wrong name is worse than none."""
    if value is None or is_error_value(value):
        return ()
    if isinstance(value, str):
        text = value.strip()
        if text[:1] in "[{":
            try:
                return decode_state_text(json.loads(text))
            except ValueError:
                pass
        if len(text) >= 2 and text[0] + text[-1] in ("[]", "{}", "()"):
            text = text[1:-1]
        sep = ";" if ";" in text else ","
        names = tuple(_state_name(part) for part in text.split(sep))
        return names if len(names) >= 2 and any(names) else ()
    if isinstance(value, dict):
        numbered = sorted((int(k), v) for k, v in value.items() if str(k).isdigit())
        if not numbered:
            return ()
        names = [""] * numbered[-1][0]
        for n, v in numbered:
            if n >= 1:
                names[n - 1] = _state_name(v)
        return tuple(names) if any(names) else ()
    if isinstance(value, (list, tuple)):
        names = tuple(_state_name(v) for v in value)
        return names if any(names) else ()
    return ()


def _binary_names(inactive: Any, active: Any) -> tuple[str, ...]:
    """(inactive text, active text) of a binary object, or () when the controller gave neither."""
    off = "" if inactive is None or is_error_value(inactive) else _state_name(inactive)
    on = "" if active is None or is_error_value(active) else _state_name(active)
    return (off or "inactive", on or "active") if off or on else ()


def _states(object_type: str, props: dict[str, Any]) -> tuple[str, ...]:
    """An object's state names from its properties, whichever spelling they came back in."""
    by = {_norm(str(k)): v for k, v in props.items()}
    if object_type.startswith("multiState"):
        return decode_state_text(by.get("statetext"))
    if object_type.startswith("binary"):
        return _binary_names(by.get("inactivetext"), by.get("activetext"))
    return ()


def state_properties(object_type: str) -> list[str]:
    """The properties that name an object's states: none for an analog object."""
    if object_type.startswith("multiState"):
        return ["stateText"]
    if object_type.startswith("binary"):
        return ["inactiveText", "activeText"]
    return []


class EclypseError(Exception):
    def __init__(self, message: str, *, status: int | None = None, path: str | None = None):
        super().__init__(message)
        self.status = status
        self.path = path


@dataclass
class ObjectInfo:
    """One point object, as learned: what a registry row or a Plenum learned point needs."""

    object_type: str  # camelCase
    instance: int
    name: str
    description: str
    units: str  # display unit ('' when none)
    present_value: Any
    writable: bool
    # the names of its states (0.41.1): a multi-state object's in order, the first being state 1;
    # a binary object's as (inactive, active). () for an analog object, or when not given
    states: tuple[str, ...] = ()


class EclypseClient:
    def __init__(
        self,
        host: str,
        username: str,
        password: str,
        *,
        scheme: str = "https",
        verify_tls: bool = False,
        timeout: float = 10.0,
        retries: int = 2,
        api: int | None = None,
        session: requests.Session | None = None,
    ):
        self.host = host
        self.root = f"{scheme}://{host}"
        self.timeout = timeout
        self.retries = retries
        self.api = api  # 1 or 2; None until detect()
        self._s = session or requests.Session()
        self._s.auth = (username, password)
        self._s.verify = verify_tls
        if not verify_tls:
            # Controllers ship self-signed certificates; the operator opts in to verification.
            import urllib3

            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

    def set_login(self, username: str, password: str) -> None:
        """A replaced password (fetched again after a 401)."""
        self._s.auth = (username, password)

    # -- transport ---------------------------------------------------------------------------

    def _request(self, method: str, url: str, *, raw: bool = False, **kw: Any) -> Any:
        last: Exception | None = None
        for attempt in range(self.retries + 1):
            try:
                resp = self._s.request(method, url, timeout=self.timeout, allow_redirects=True, **kw)
            except (requests.ConnectionError, requests.Timeout) as e:
                last = e
                time.sleep(0.3 * (2**attempt))
                continue
            if raw:
                return resp
            if 500 <= resp.status_code < 600:
                last = EclypseError(
                    f"{resp.status_code} from controller: {resp.text[:200]}",
                    status=resp.status_code,
                    path=url,
                )
                time.sleep(0.3 * (2**attempt))
                continue
            if resp.status_code == 401:
                raise EclypseError("authentication failed (401)", status=401, path=url)
            if resp.status_code >= 400:
                raise EclypseError(
                    f"controller rejected request ({resp.status_code}): {resp.text[:200]}",
                    status=resp.status_code,
                    path=url,
                )
            try:
                return resp.json()
            except ValueError:
                return resp.text
        if isinstance(last, EclypseError):
            raise last
        raise EclypseError(f"network error after retries: {last}", path=url)

    @property
    def base(self) -> str:
        return self.root + (V2_BASE if self.detect() == 2 else V1_BASE)

    @property
    def objects_path(self) -> str:
        return V2_OBJECTS if self.detect() == 2 else V1_OBJECTS

    def get(self, path: str, params: dict | None = None) -> Any:
        return self._request("GET", self.base + path, params=params)

    def post(self, path: str, json: Any, params: dict | None = None) -> Any:
        return self._request("POST", self.base + path, json=json, params=params)

    # -- version detection -------------------------------------------------------------------

    def detect(self) -> int:
        """1 or 2, decided once (see module docstring)."""
        if self.api is not None:
            return self.api
        probe_seen = "no answer"
        try:
            r = self._request("GET", self.root + "/api/rest", raw=True)
            ctype = (getattr(r, "headers", None) or {}).get("content-type", "")
            probe_seen = f"HTTP {r.status_code} {ctype or 'no content type'}".strip()
            if 200 <= r.status_code < 300:
                try:
                    body = r.json()
                except ValueError:
                    body = None
                if body is not None and _looks_like_v2(body):
                    self.api = 2
                    _log.info("distech %s: ECLYPSE REST API v2", self.host)
                    return 2
        except EclypseError as e:
            probe_seen = str(e)
        try:
            info = self._request("GET", self.root + V1_BASE + "/info/device")
        except EclypseError as e:
            if e.status == 401:
                raise
            raise EclypseError(
                f"could not identify a supported ECLYPSE REST API at {self.root} — "
                f"v2 probe (GET /api/rest): {probe_seen}; v1 verify (GET {V1_BASE}/info/device): {e}",
                status=e.status,
            ) from None
        if not isinstance(info, dict):
            raise EclypseError(
                f"could not identify a supported ECLYPSE REST API at {self.root} — "
                f"v2 probe: {probe_seen}; v1 verify answered without JSON"
            )
        self.api = 1
        self._info = info
        _log.info("distech %s: ECLYPSE REST API v1", self.host)
        return 1

    def device_info(self) -> dict:
        """v1: /info/device. v2 documents no equivalent; the version is all there is."""
        if self.detect() == 1:
            info = getattr(self, "_info", None)
            return info if isinstance(info, dict) else self.get("/info/device")
        return {"apiVersion": 2}

    # -- reading -----------------------------------------------------------------------------

    def read_property_multiple(self, refs: list[dict], encode: str = "text") -> list[dict]:
        """refs: [{type: camelCase, instance: int (concrete), property: camelCase}]. Returns
        normalized entries {type, instance, property, value} with value None where the
        controller answered an error (the error text kept under 'error')."""
        if not refs:
            return []
        if self.detect() == 2:
            if any(int(r["instance"]) < 0 for r in refs):
                # On v2 instance -1 answers N copies of one object; never send it.
                raise EclypseError("instance -1 is not a fan-out on REST API v2")
            body = {
                "encode": encode,
                "property-references": [
                    {"type": r["type"], "instance": int(r["instance"]), "property": r["property"]}
                    for r in refs
                ],
            }
        else:
            body = {"encode": encode, "propertyReferences": refs}
        reply = self.post(self.objects_path + RPM, body)
        return [e for e in (_normalize_entry(x) for x in _unwrap(reply)) if e is not None]

    def object_types(self) -> list[str]:
        """camelCase point object types present (v1 lists them; v2 does not, so all are tried)."""
        if self.detect() == 2:
            return list(POINT_OBJECT_TYPES)
        body = self.get(self.objects_path)
        return [t["name"] for t in body.get("bacnetObjectTypes", [])] if isinstance(body, dict) else []

    def list_instances(self, object_type: str) -> list[int]:
        """v1: instance numbers of one object type (one href per object)."""
        body = self.get(f"{self.objects_path}/{to_dashed(object_type)}")
        items = (
            body
            if isinstance(body, list)
            else next((v for v in body.values() if isinstance(v, list)), [])
            if isinstance(body, dict)
            else []
        )
        out = []
        for it in items:
            if not isinstance(it, dict):
                continue
            inst = it.get("instance")
            if inst is None and "href" in it:
                inst = str(it["href"]).rstrip("/").rsplit("/", 1)[-1]
            if inst is not None and str(inst).isdigit():
                out.append(int(inst))
        return out

    def learn(self, types: list[str] | None = None, chunk: int = 150) -> list[ObjectInfo]:
        """Every point object on the controller, with name, description, unit and value."""
        wanted = [to_camel(t) for t in (types or list(POINT_OBJECT_TYPES))]
        present = {_norm(t) for t in self.object_types()}
        out: list[ObjectInfo] = []
        unmapped: set[str] = set()
        for t in wanted:
            if _norm(t) not in present:
                continue
            if self.detect() == 2:
                out += self._learn_v2(t, unmapped)
            else:
                out += self._learn_v1(t, chunk)
        for enum in sorted(unmapped):
            _log.warning(
                "distech %s: unmapped units enum %r — no unit given; add it to V2_UNITS", self.host, enum
            )
        return out

    def _learn_v1(self, t: str, chunk: int) -> list[ObjectInfo]:
        instances = self.list_instances(t)
        props = ["objectName", "description", "presentValue"] + (["units"] if t.startswith("analog") else [])
        got: dict[int, dict[str, Any]] = {i: {} for i in instances}
        for i in range(0, len(instances), chunk):
            refs = [
                {"type": t, "instance": n, "property": p} for n in instances[i : i + chunk] for p in props
            ]
            for e in self.read_property_multiple(refs):
                if _norm(e["type"]) == _norm(t) and e["instance"] in got and e["value"] is not None:
                    got[e["instance"]][to_camel(e["property"])] = e["value"]
        names = self._state_names_v1(t, instances, chunk)
        return [
            ObjectInfo(
                object_type=t,
                instance=n,
                name=_text(d.get("objectName")) or f"{t} {n}",
                description=_text(d.get("description")),
                units=_text(d.get("units")) if t.startswith("analog") else "",
                present_value=decode_present_value(t, d.get("presentValue")),
                writable=t in WRITABLE_TYPES,
                states=names.get(n, ()),
            )
            for n, d in got.items()
        ]

    def _state_names_v1(self, t: str, instances: list[int], chunk: int) -> dict[int, tuple[str, ...]]:
        """The state names of every object of one type, by instance. Asked for apart from the
        rest of Learn, so a controller that refuses the question still gets learned: the
        points then simply have no names."""
        props = state_properties(t)
        if not props or not instances:
            return {}
        seen: dict[int, dict[str, Any]] = {}
        try:
            for i in range(0, len(instances), chunk):
                refs = [
                    {"type": t, "instance": n, "property": p} for n in instances[i : i + chunk] for p in props
                ]
                for e in self.read_property_multiple(refs):
                    if _norm(e["type"]) == _norm(t) and e["value"] is not None:
                        seen.setdefault(e["instance"], {})[e["property"]] = e["value"]
        except EclypseError as e:
            _log.warning("distech %s: no state names for %s (%s)", self.host, t, e)
            return {}
        return {n: s for n, d in seen.items() if (s := _states(t, d))}

    def _learn_v2(self, t: str, unmapped: set[str]) -> list[ObjectInfo]:
        try:
            body = self.get(f"{self.objects_path}/{v2_segment(t)}")
        except EclypseError as e:
            if e.status == 404:  # the controller has no objects of this type
                return []
            raise
        if isinstance(body, dict) and any(k in body for k in _ENVELOPE_KEYS) and not _instance_keyed(body):
            body = next((body[k] for k in _ENVELOPE_KEYS if k in body), body)
        items: list[tuple[int, dict]] = []
        if isinstance(body, dict):
            for k, obj in body.items():
                if not isinstance(obj, dict):
                    continue
                key = str(obj.get("key", k))
                if not str(k).isdigit() and not key.isdigit():
                    continue
                kind = obj.get("object-type")
                if kind and _norm(str(kind)) != _norm(t):
                    continue
                items.append((int(k) if str(k).isdigit() else int(key), obj))
        out = []
        for n, obj in sorted(items):
            units = ""
            if t.startswith("analog"):
                enum = _text(obj.get("units"))
                if enum in V2_UNITS:
                    units = V2_UNITS[enum]
                elif enum:
                    unmapped.add(enum)
            out.append(
                ObjectInfo(
                    object_type=t,
                    instance=n,
                    name=_text(obj.get("object-name")) or f"{t} {n}",
                    description=_text(obj.get("description")),
                    units=units,
                    present_value=decode_present_value(t, obj.get("present-value")),
                    writable=t in WRITABLE_TYPES,
                    states=_states(t, obj),
                )
            )
        return out

    # -- writing (v1 only; writes are off unless a device enables them) -----------------------

    def write_present_value(self, object_type: str, instance: int, value: Any, priority: int) -> None:
        """Write (or release, when value is None) present-value at the given priority."""
        if self.detect() == 2:
            raise EclypseError("writes over REST API v2 are not implemented in this driver yet")
        path = f"{self.objects_path}/{to_dashed(object_type)}/{instance}/properties/present-value"
        payload = {"value": "null" if value is None else str(value)}
        self.post(path, payload, params={"priority": priority})


# --- reply parsing ------------------------------------------------------------------------


def _text(v: Any) -> str:
    return v.strip() if isinstance(v, str) else ""


def _instance_keyed(body: dict) -> bool:
    return any(str(k).isdigit() for k in body)


def _looks_like_v2(body: Any) -> bool:
    """A JSON probe reply that names version 2 (``{"versions": [2]}`` on a live v2 unit)."""
    if isinstance(body, dict):
        for k in ("versions", "supportedVersions", "apiVersions"):
            v = body.get(k)
            if isinstance(v, list) and any(str(x).strip().lower().lstrip("v") == "2" for x in v):
                return True
        for k in ("apiVersion", "version"):
            if str(body.get(k, "")).strip().lower().lstrip("v") == "2":
                return True
        return any(_looks_like_v2(v) for v in body.values() if isinstance(v, (dict, list)))
    if isinstance(body, list):
        return any(_looks_like_v2(v) for v in body)
    return False


def _unwrap(reply: Any) -> list:
    if isinstance(reply, list):
        return reply
    if isinstance(reply, dict):
        for k in _ENVELOPE_KEYS:
            if isinstance(reply.get(k), list):
                return reply[k]
    return []


def _normalize_entry(e: Any) -> dict | None:
    """-> {type, instance, property, value, error?}; v2 may spell keys '$value' and
    'property-identifier'. None when the entry is not addressable."""
    if not isinstance(e, dict):
        return None
    try:
        t = to_camel(str(e["type"]))
        n = int(e["instance"])
    except (KeyError, TypeError, ValueError):
        return None
    prop = e.get("property", e.get("property-identifier"))
    if prop is None:
        return None
    if "value" in e:
        value = e["value"]
    elif "$value" in e:
        value = e["$value"]
    else:
        value = None
    err = next((e[k] for k in _ERROR_KEYS if k in e), None)
    if err is None and is_error_value(value):
        err = value
    out = {"type": t, "instance": n, "property": to_camel(str(prop)), "value": None if err else value}
    if err is not None or ("value" not in e and "$value" not in e):
        out["error"] = str(err if err is not None else "no value returned")
    return out
