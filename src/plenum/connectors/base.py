"""Connector interface (draft).

A connector talks to one kind of live data source (BACnet, a vendor REST API,
a Haystack server, Modbus ...) and does three things: discover what's there,
read values, and report its own health. Writes come later and will be gated.

This is the contract third parties implement; keep it small and stable.
Every connector returns the same normalized `Sample`, so the core never knows
which protocol produced a value. Status flags are standardized here: a
BACnet connector fills them from the object's status-flags property; a
connector whose protocol has no such concept leaves them None.

Nothing in this module is wired up yet. It exists so the shape is agreed
before the first connector is written. See docs/connector-interface.md.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass(frozen=True)
class DiscoveredDevice:
    external_id: str
    name: str
    vendor: str | None = None
    model: str | None = None
    address: str | None = None
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class DiscoveredPoint:
    external_id: str
    device_external_id: str
    name: str
    kind: str  # 'number' | 'bool' | 'enum' | 'string'
    unit: str | None = None
    writable: bool = False
    description: str | None = None
    attributes: dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class Sample:
    point_external_id: str
    ts: datetime
    value: float | bool | str | None
    # Standardized status, filled where the protocol provides it.
    in_alarm: bool | None = None
    fault: bool | None = None
    overridden: bool | None = None
    out_of_service: bool | None = None
    quality: str | None = None  # free text from the source, if any


@dataclass(frozen=True)
class Health:
    ok: bool
    detail: str = ""
    checked_at: datetime | None = None
    latency_ms: float | None = None  # how long the device took to answer, when measured


class Connector(Protocol):
    """The contract every live-source connector implements."""

    name: str
    """Short identifier registered via the `plenum.connectors` entry point."""

    def discover_devices(self) -> Iterable[DiscoveredDevice]: ...

    def discover_points(self, device_external_id: str) -> Iterable[DiscoveredPoint]: ...

    def read(self, point_external_ids: Iterable[str]) -> Iterable[Sample]:
        """Read current values. Implementations batch where the protocol allows."""
        ...

    def health(self) -> Health: ...
