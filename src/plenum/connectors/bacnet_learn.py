"""Learn a BACnet device's points: the object list, read once, as
`DiscoveredPoint`s for `ops.learn`. Read-only. Needs the `bacnet` extra
(bacpypes3).

This is the one place Plenum itself speaks BACnet, and only to ask a device
what it has; polling is VOLTTRON's. It speaks from a UDP port of its own,
not 47808: on a host that is also a node, the node's BACnet proxy has that
port (`local_port_address`). Devices behind a router (MS/TP trunks,
a supervisor's virtual network) are reached by telling bacpypes3 which
router serves their network — the host of their bacnet:// address. Unicast
only: nothing here broadcasts, so no BBMD is needed across subnets.
"""

from __future__ import annotations

import asyncio
import os
import socket
import time
from collections.abc import Iterable
from dataclasses import dataclass

from plenum.connectors.bacnet_address import BacnetAddress
from plenum.connectors.base import DiscoveredPoint, Health

# BACnet object types that are points, and what kind of value they carry.
POINT_TYPES = {
    "analog-input": ("number", False),
    "analog-output": ("number", True),
    "analog-value": ("number", True),
    "binary-input": ("bool", False),
    "binary-output": ("bool", True),
    "binary-value": ("bool", True),
    "multi-state-input": ("enum", False),
    "multi-state-output": ("enum", True),
    "multi-state-value": ("enum", True),
    "accumulator": ("number", False),
    "pulse-converter": ("number", False),
}


def camel(kebab: str) -> str:
    """'analog-input' -> 'analogInput' (the spelling VOLTTRON's registry uses)."""
    head, *rest = kebab.split("-")
    return head + "".join(w.capitalize() for w in rest)


class LearnError(Exception):
    """The device could not be learned: no answer, rejected, aborted."""


@dataclass(frozen=True)
class LearnTarget:
    address: BacnetAddress  # parsed bacnet:// URI; must be reachable (host known)
    local_address: str = "host"  # bacpypes3 address for the local port, e.g. '10.0.0.5/24'
    timeout_s: float = 5.0


PORT_VAR = "PLENUM_BACNET_PORT"


class LocalPortError(OSError):
    """Plenum could not open its own BACnet port. Nothing was sent, so this
    says nothing about any device."""


def local_port_address(local_address: str) -> str:
    """The local address Plenum's own BACnet client binds: the given address
    on a port of its own — never 47808, which the node's BACnet proxy holds
    when Plenum and a node share a host. The port is the operating system's
    choice (a device answers the port a request came from), or the one named
    in PLENUM_BACNET_PORT where a firewall passes only a fixed source port.
    An address that already names a port is left alone. Raises LocalPortError
    if the port cannot be opened — bacpypes3 would only retry in silence and
    every read would time out as if the device were not there."""
    from bacpypes3.pdu import IPv4Address

    if ":" in local_address:
        chosen = local_address
    else:
        chosen = f"{local_address}:{int(os.environ.get(PORT_VAR) or 0)}"
    host, port = IPv4Address(chosen).addrTuple
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.bind((host, port))
        except OSError as exc:
            what = f"UDP port {port}" if port else "a UDP port"
            raise LocalPortError(
                f"Plenum could not open {what} on {host} for BACnet ({exc.strerror or exc}); "
                "nothing was sent to the device"
            ) from None
    return chosen


def _make_app(target: LearnTarget):
    from bacpypes3.app import Application
    from bacpypes3.local.device import DeviceObject
    from bacpypes3.local.networkport import NetworkPortObject

    target = LearnTarget(target.address, local_port_address(target.local_address), target.timeout_s)
    return Application.from_object_list(
        [
            DeviceObject(
                objectIdentifier=("device", 3999902),
                objectName="plenum-learn",
                vendorIdentifier=999,
                apduTimeout=int(target.timeout_s * 1000),
                numberOfApduRetries=1,
            ),
            NetworkPortObject(
                target.local_address,
                objectIdentifier=("network-port", 1),
                objectName="port",
                networkNumber=1,
                networkNumberQuality="configured",
            ),
        ]
    )


async def _install_route(app, a: BacnetAddress) -> None:
    """Tell bacpypes3 that network `a.dnet` is reached through `a.router()`,
    so the request is unicast to the router instead of waiting on a broadcast
    router search that cannot cross subnets.

    The routing cache has two halves and both must be filled: the path
    (network -> router) is what sends the request; the router's set of
    networks is what bacpypes3 checks the routed *reply* against. With only
    the path set, the reply raises inside bacpypes3 ("routing cache: no
    router ...") and is dropped, and every read of a device behind a router
    times out although the device answered."""
    from bacpypes3.basetypes import RouterEntryStatus
    from bacpypes3.pdu import Address

    cache = app.nsap.router_info_cache
    router = Address(a.router())
    for snet in (1, None):
        await cache.set_path_info(snet, a.dnet, router, RouterEntryStatus.available)
        dnets = await cache.get_router_dnets(snet, router) or set()
        await cache.set_router_dnets(snet, router, dnets | {a.dnet})


async def _learn(target: LearnTarget) -> list[DiscoveredPoint]:
    from bacpypes3.apdu import ErrorRejectAbortNack
    from bacpypes3.pdu import Address
    from bacpypes3.primitivedata import ObjectIdentifier

    app = _make_app(target)
    try:
        await asyncio.sleep(0.2)
        a = target.address
        if a.routed:
            await _install_route(app, a)
        dest = Address(a.bacpypes_destination())
        device = ObjectIdentifier(("device", a.instance))
        try:
            object_list = await app.read_property(dest, device, "object-list")
        except ErrorRejectAbortNack as exc:  # a BaseException in bacpypes3: wrap it
            raise LearnError(
                f"{a.uri()} did not answer the object-list read "
                f"({getattr(exc, 'apdu', None) or exc.args or 'no response'})"
            ) from None
        found: list[DiscoveredPoint] = []
        for objid in object_list:
            otype = str(objid[0])
            if otype not in POINT_TYPES:
                continue
            kind, writable = POINT_TYPES[otype]
            props = ["object-name", "description"]
            if kind == "number":
                props.append("units")
            elif kind == "enum":
                props.append("state-text")
            elif kind == "bool":
                props += ["active-text", "inactive-text"]
            values: dict[str, object] = {}
            try:
                # bacpypes3 takes a flat list: object, [properties], object, [properties] ...
                for _, prop, _, value in await app.read_property_multiple(dest, [objid, props]):
                    if not isinstance(value, ErrorRejectAbortNack) and not hasattr(
                        value, "errorCode"
                    ):
                        values[str(prop)] = value
            except ErrorRejectAbortNack:
                for prop in props:  # no RPM, or a property this object lacks: one at a time
                    try:
                        values[prop] = await app.read_property(dest, objid, prop)
                    except ErrorRejectAbortNack:
                        pass
            name = str(values.get("object-name") or str(objid))
            unit = values.get("units")
            attrs: dict[str, object] = {}
            if kind == "enum" and values.get("state-text"):
                attrs["enum_labels"] = [str(s) for s in values["state-text"]]
            if kind == "bool" and (values.get("active-text") or values.get("inactive-text")):
                attrs["enum_labels"] = [
                    str(values.get("inactive-text") or "inactive"),
                    str(values.get("active-text") or "active"),
                ]
            found.append(
                DiscoveredPoint(
                    external_id=f"{camel(otype)},{objid[1]}",
                    device_external_id=str(a.instance),
                    name=name,
                    kind=kind,
                    unit=str(unit) if unit is not None else None,
                    writable=writable,
                    description=str(values["description"]) if values.get("description") else None,
                    attributes=attrs,
                )
            )
        return found
    finally:
        app.close()


def learn_bacnet(target: LearnTarget) -> list[DiscoveredPoint]:
    """Read a device's point objects. Raises ImportError without bacpypes3."""
    import bacpypes3  # noqa: F401  (the extra)

    return asyncio.run(_learn(target))


async def _ping(targets: list[LearnTarget]) -> list[Health]:
    from bacpypes3.apdu import ErrorRejectAbortNack
    from bacpypes3.pdu import Address
    from bacpypes3.primitivedata import ObjectIdentifier

    app = _make_app(targets[0])  # one local port for the whole run
    gate = asyncio.Semaphore(16)

    async def one(target: LearnTarget) -> Health:
        a = target.address
        device = ObjectIdentifier(("device", a.instance))
        async with gate:
            t0 = time.monotonic()
            try:
                name = await app.read_property(
                    Address(a.bacpypes_destination()), device, "object-name"
                )
            except ErrorRejectAbortNack as exc:  # a BaseException in bacpypes3
                reason = getattr(exc, "apdu", None) or exc.args or "no response"
                return Health(False, f"no answer ({reason})")
            ms = round((time.monotonic() - t0) * 1000, 1)
            return Health(True, f"device {a.instance} answered: {name}", latency_ms=ms)

    try:
        await asyncio.sleep(0.2)
        for target in targets:
            a = target.address
            if a.routed:
                await _install_route(app, a)
        return list(await asyncio.gather(*(one(t) for t in targets)))
    finally:
        app.close()


def ping_bacnet(targets: list[LearnTarget]) -> list[Health]:
    """Is each device there? One read of the device object's name — the
    lightest request that proves the device answers BACnet at this address
    and instance, through its router if it has one. Raises ImportError
    without bacpypes3."""
    import bacpypes3  # noqa: F401  (the extra)

    if not targets:
        return []
    return asyncio.run(_ping(targets))


def learn_many(targets: Iterable[LearnTarget]) -> dict[str, list[DiscoveredPoint]]:
    return {t.address.uri(): learn_bacnet(t) for t in targets}
