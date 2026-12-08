"""VOLTTRON platform-driver interface for Distech ECLYPSE controllers over REST API v1 or v2.

How it fits the platform driver:

* ``driver_type: distech`` resolves to this module (``volttron.driver.interfaces.distech.distech``).
* The controller's API version (v1 or v2) is detected at the first request and kept (client.py).
* The device config carries the host and a *credential reference*, never a login:
  ``secret://plenum/<name>`` is fetched from Plenum by the node's token (plenum-node-credentials) and
  held in memory only; a bare name reads ``DISTECH_<NAME>_USER`` / ``_PASS`` from the environment
  (for use without Plenum). When the controller refuses the login (401) it is fetched again once,
  so a password replaced in Plenum reaches the node with no re-push.
* The registry is one row per point: object type, instance, property (default present-value).
* One poll reads every point on the device in batched ``read-property-multiple`` requests
  (``max_per_request`` references each, default 100). With ``read_status_flags`` on (default) each
  value point's BACnet status flags ([in-alarm, fault, overridden, out-of-service]) are read in the
  same request and published as a companion point ``<name>.statusFlags`` **only when a flag is
  set** — and once more, as ``[,,,]``, when it clears — so the historian is not doubled by flags
  that are almost always clear. A consumer reads a missing companion as "all clear".
* Writes are off unless the device config says ``write_enabled: true``; then a write goes to
  present-value at the point's priority, which may not be below ``min_priority`` (default 8).
  v1 only for now.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from typing import Annotated, Any, ClassVar

from pydantic import AliasChoices, Field
from volttron.driver.base.config import PointConfig, RemoteConfig, empty_str_is
from volttron.driver.base.interfaces import BaseInterface, BaseRegister, BasicRevert, DriverInterfaceError

from .client import POINT_OBJECT_TYPES, EclypseClient, EclypseError, decode_present_value, to_camel

_log = logging.getLogger(__name__)

STATUS_FLAG_NAMES: tuple[str, ...] = ("in-alarm", "fault", "overridden", "out-of-service")
STATUS_FLAGS_SUFFIX = ".statusFlags"
RELIABILITY_SUFFIX = ".reliability"
PRESENT_VALUE = "presentValue"


PLENUM_REF = "secret://plenum/"
_node_client = None  # one plenum-node-credentials per process, made on first use


def _plenum_credentials():
    global _node_client
    if _node_client is None:
        try:
            from plenum_node_credentials import CredentialClient
        except ImportError as e:
            raise DriverInterfaceError(
                "credential is a secret://plenum/ reference but plenum-node-credentials is not installed"
            ) from e
        _node_client = CredentialClient.from_environment()
    return _node_client


def any_flag_set(text: Any) -> bool:
    return isinstance(text, str) and any(parse_status_flags(text).values())


def parse_status_flags(text: str) -> dict[str, bool]:
    """'[,fault,,]' -> {'in-alarm': False, 'fault': True, 'overridden': False, 'out-of-service': False}."""
    inner = text.strip().strip("[]")
    slots = [s.strip() for s in inner.split(",")]
    return {name: bool(slots[i]) if i < len(slots) else False for i, name in enumerate(STATUS_FLAG_NAMES)}


def parse_value(object_type: str, prop: str, text: Any) -> Any:
    """Turn the controller's text-encoded property value into a Python value.

    Analog present-values become floats (NaN -> None, so a failed input is a gap, not a number);
    binary ones bools; multi-state ones ints when numeric, else the state text. Any other
    property (statusFlags, reliability, units ...) stays a string.
    """
    if text is None:
        return None
    if prop != PRESENT_VALUE:
        return text  # statusFlags, reliability, units ... stay as the controller wrote them
    return decode_present_value(object_type, text)


class DistechPointConfig(PointConfig):
    object_type: str = Field(
        validation_alias=AliasChoices(
            "object_type", "Object Type", "BACnet Object Type", "bacnet_object_type"
        )
    )
    instance: int = Field(validation_alias=AliasChoices("instance", "Instance", "Index", "index"))
    property: Annotated[str, empty_str_is(PRESENT_VALUE)] = Field(
        default=PRESENT_VALUE, validation_alias=AliasChoices("property", "Property")
    )
    write_priority: Annotated[int, empty_str_is(16)] = Field(
        default=16, ge=1, le=16, validation_alias=AliasChoices("write_priority", "Write Priority")
    )


class DistechRemoteConfig(RemoteConfig):
    host: str = Field(validation_alias=AliasChoices("host", "device_address"))
    scheme: str = "https"
    verify_tls: bool = False
    credential: str | None = None  # secret://plenum/<name>, or a name N: DISTECH_N_USER / _PASS
    username: str | None = None  # explicit login; tests and one-off runs only
    password: str | None = None
    timeout: float = Field(default=10.0, gt=0)
    retries: int = Field(default=2, ge=0)
    max_per_request: int = Field(default=100, ge=0)  # references per request; 0 = all in one
    read_status_flags: bool = True
    read_reliability: bool = False
    write_enabled: bool = False
    min_priority: int = Field(default=8, ge=1, le=16)

    def resolve_login(self, refresh: bool = False) -> tuple[str, str]:
        if self.username is not None and self.password is not None:
            return self.username, self.password
        if not self.credential:
            raise DriverInterfaceError("distech device config needs `credential` (or username/password)")
        if self.credential.startswith(PLENUM_REF):
            nc = _plenum_credentials()
            try:
                c = nc.refresh(self.credential) if refresh else nc.get(self.credential)
            except RuntimeError as e:  # plenum_node_credentials.CredentialError and its kinds
                raise DriverInterfaceError(f"{self.credential}: {e}") from e
            return c.username or "", c.secret
        key = self.credential.upper().replace("-", "_")
        user, pw = os.environ.get(f"DISTECH_{key}_USER"), os.environ.get(f"DISTECH_{key}_PASS")
        if not user or not pw:
            raise DriverInterfaceError(f"DISTECH_{key}_USER / DISTECH_{key}_PASS not set in the environment")
        return user, pw


class DistechRegister(BaseRegister):
    def __init__(
        self,
        point_name: str,
        object_type: str,
        instance: int,
        prop: str,
        *,
        read_only: bool,
        units: str = "",
        description: str = "",
        priority: int = 16,
    ):
        super().__init__("byte", read_only, point_name, units, description)
        self.object_type = to_camel(object_type)
        self.instance = instance
        self.property = to_camel(prop)
        self.priority = priority
        if self.property != PRESENT_VALUE:
            self.python_type = str
        elif self.object_type.startswith("analog"):
            self.python_type = float
        elif self.object_type.startswith("binary"):
            self.python_type = bool
        else:
            self.python_type = int

    @property
    def ref(self) -> dict:
        return {"type": self.object_type, "instance": self.instance, "property": self.property}

    @property
    def key(self) -> tuple[str, int, str]:
        return self.object_type, self.instance, self.property


class Distech(BasicRevert, BaseInterface):
    REGISTER_CONFIG_CLASS = DistechPointConfig
    INTERFACE_CONFIG_CLASS = DistechRemoteConfig

    POINT_TYPES: ClassVar[frozenset[str]] = frozenset(POINT_OBJECT_TYPES)
    default_config: dict = {}  # the base class merges this with the device config; it must be a dict

    def __init__(self, config: RemoteConfig, driver_agent, *args, **kwargs):
        BaseInterface.__init__(self, config, driver_agent, *args, **kwargs)
        BasicRevert.__init__(self)
        self.config: DistechRemoteConfig
        self._client: EclypseClient | None = None
        self._flags_shown: set[str] = set()  # companion topics last published with a flag set

    # -- setup ---------------------------------------------------------------------------------

    @property
    def client(self) -> EclypseClient:
        if self._client is None:
            user, pw = self.config.resolve_login()
            self._client = EclypseClient(
                self.config.host,
                user,
                pw,
                scheme=self.config.scheme,
                verify_tls=self.config.verify_tls,
                timeout=self.config.timeout,
                retries=self.config.retries,
            )
        return self._client

    def prepare_registry_config(self, registry_config: list[dict], remote_config=None) -> list[dict]:
        """Add the companion status-flag (and optional reliability) rows for every present-value row."""
        cfg = self.INTERFACE_CONFIG_CLASS(**remote_config.model_dump()) if remote_config else self.config
        if not (cfg.read_status_flags or cfg.read_reliability):
            return registry_config
        out: list[dict] = []
        for row in registry_config:
            out.append(row)
            name = row.get("Volttron Point Name") or row.get("volttron_point_name")
            prop = to_camel(str(row.get("Property") or row.get("property") or PRESENT_VALUE))
            if not name or prop != PRESENT_VALUE:
                continue
            if cfg.read_status_flags:
                out.append(self._companion(row, name + STATUS_FLAGS_SUFFIX, "statusFlags"))
            if cfg.read_reliability:
                out.append(self._companion(row, name + RELIABILITY_SUFFIX, "reliability"))
        return out

    @staticmethod
    def _companion(row: dict, name: str, prop: str) -> dict:
        c = dict(row)
        for k in ("Volttron Point Name", "volttron_point_name"):
            if k in c:
                c[k] = name
        c.setdefault("Volttron Point Name", name)
        for k in ("Property", "property"):
            if k in c:
                c[k] = prop
        c.setdefault("Property", prop)
        for k in ("Units", "units", "Unit Details", "units_details"):
            if k in c:
                c[k] = ""
        for k in ("Writable", "writable"):
            if k in c:
                c[k] = False
        return c

    def create_register(self, register_definition: DistechPointConfig) -> DistechRegister:
        rd = register_definition
        obj = to_camel(rd.object_type)
        if obj not in self.POINT_TYPES and to_camel(rd.property) == PRESENT_VALUE:
            raise DriverInterfaceError(f"{rd.volttron_point_name}: unsupported object type {rd.object_type}")
        writable = bool(rd.writable) and to_camel(rd.property) == PRESENT_VALUE
        if writable and rd.write_priority < self.config.min_priority:
            raise DriverInterfaceError(
                f"{rd.volttron_point_name}: write priority {rd.write_priority} is below min_priority "
                f"{self.config.min_priority}"
            )
        return DistechRegister(
            rd.volttron_point_name,
            obj,
            rd.instance,
            rd.property,
            read_only=not writable,
            units=rd.units,
            description=rd.notes,
            priority=rd.write_priority,
        )

    # -- reads ---------------------------------------------------------------------------------

    def get_point(self, topic: str, **kwargs) -> Any:
        reg: DistechRegister = self.get_register_by_name(topic)  # type: ignore[assignment]
        results, errors = self._read([(topic, reg)])
        if topic in errors:
            raise DriverInterfaceError(errors[topic])
        return results.get(topic)

    def _get_multiple_points(self, topics: Iterable[str], **kwargs) -> tuple[dict, dict]:
        regs = [(t, self.point_map[t]) for t in topics if t in self.point_map]
        return self._read(regs)

    def _read(self, regs: list[tuple[str, DistechRegister]]) -> tuple[dict, dict]:
        results, errors = self._read_once(regs)
        if errors and all("(401)" in m for m in errors.values()) and self._relogin():
            results, errors = self._read_once(regs)
        # Status flags only when one is set, plus one all-clear when they clear (module docstring).
        for topic, reg in regs:
            if reg.property != "statusFlags" or topic not in results:
                continue
            if any_flag_set(results[topic]):
                self._flags_shown.add(topic)
            elif topic in self._flags_shown:
                self._flags_shown.discard(topic)
                results[topic] = "[,,,]"
            else:
                del results[topic]
        return results, errors

    def _relogin(self) -> bool:
        """The controller refused the login: fetch it again (a password replaced in Plenum)."""
        if self.config.username is not None or not self.config.credential:
            return False
        try:
            user, pw = self.config.resolve_login(refresh=True)
        except DriverInterfaceError as e:
            _log.warning("distech %s: login refused and could not be fetched again: %s", self.config.host, e)
            return False
        self.client.set_login(user, pw)
        return True

    def _read_once(self, regs: list[tuple[str, DistechRegister]]) -> tuple[dict, dict]:
        results: dict[str, Any] = {}
        errors: dict[str, str] = {}
        if not regs:
            return results, errors
        by_key: dict[tuple[str, int, str], str] = {}
        refs: list[dict] = []
        for topic, reg in regs:
            if reg.key not in by_key:
                by_key[reg.key] = topic
                refs.append(reg.ref)
        size = self.config.max_per_request or len(refs)
        for i in range(0, len(refs), size):
            chunk = refs[i : i + size]
            try:
                entries = self.client.read_property_multiple(chunk)
            except EclypseError as e:
                for r in chunk:
                    errors[by_key[(r["type"], r["instance"], r["property"])]] = str(e)
                continue
            seen: set[tuple[str, int, str]] = set()
            norm = {(k[0].lower(), k[1], k[2].lower()): k for k in by_key}
            for e in entries:
                key = norm.get((e["type"].lower(), e["instance"], e["property"].lower()))
                if key is None:
                    continue
                seen.add(key)
                topic = by_key[key]
                if e.get("error") is not None:
                    errors[topic] = e["error"]
                    continue
                # A present-value that does not decode (an analog "NaN") is published as None:
                # a gap, never a number and never the previous value held over.
                results[topic] = parse_value(key[0], key[2], e["value"])
            for r in chunk:
                key = (r["type"], r["instance"], r["property"])
                if key not in seen:
                    errors.setdefault(by_key[key], "not in controller response")
        # A register that maps to the same (type, instance, property) as another gets the same value.
        for topic, reg in regs:
            first = by_key[reg.key]
            if topic != first and first in results:
                results[topic] = results[first]
        return results, errors

    # -- writes --------------------------------------------------------------------------------

    def set_point(self, topic: str, value: Any, **kwargs) -> Any:
        result = self._set_point(topic, value, **kwargs)
        self._tracker.mark_dirty_point(topic)
        return result

    def _set_point(self, topic: str, value: Any, priority: int | None = None, **kwargs) -> Any:
        if not self.config.write_enabled:
            raise DriverInterfaceError("writes are disabled for this device (write_enabled is false)")
        reg: DistechRegister = self.get_register_by_name(topic)  # type: ignore[assignment]
        if reg.read_only:
            raise DriverInterfaceError(f"{topic} is read-only")
        prio = priority if priority is not None else reg.priority
        if prio < self.config.min_priority:
            raise DriverInterfaceError(f"priority {prio} is below min_priority {self.config.min_priority}")
        self.client.write_present_value(reg.object_type, reg.instance, value, prio)
        return value

    # -- identity ------------------------------------------------------------------------------

    @classmethod
    def unique_remote_id(cls, config_name: str, config: RemoteConfig) -> tuple:
        host = getattr(config, "host", None) or (config.model_extra or {}).get("host")
        return (host,) if host else (config_name,)
