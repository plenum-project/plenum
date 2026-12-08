"""A BACnet device's address as one URI, the form BAS operators read (the operator,
2026-11-07): the route is part of the address, so there is no router object
to keep in step with reality.

    bacnet://10.0.0.11/202201                        a BACnet/IP device
    bacnet://10.0.0.11:47809/202201                  on another UDP port
    bacnet://10.0.0.201/101004?dnet=1010&dadr=04     behind a router: send to
                                                     the host, for network 1010
                                                     MAC 04

host is where the packet goes (the device itself, or the router that reaches
it); the path is the device instance; dnet/dadr are the network and MAC
behind the router (dadr in hex, any length: '04', '0A', '7F000001BAC2').
A host of 'unknown' means the route is not known yet — the device can be
recorded but not reached (typing '?' as the host is accepted and means the
same).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

UNKNOWN_HOST = "unknown"
_IP_PORT = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})(?::(\d+))?$")
_LEGACY_ROUTED = re.compile(r"^(\d+):(?:0x)?([0-9A-Fa-f]+)$")


@dataclass(frozen=True)
class BacnetAddress:
    host: str  # IP, or 'unknown' when the route is not known yet
    instance: int
    port: int = 47808
    dnet: int | None = None
    dadr: str | None = None  # hex, upper case, no 0x

    @property
    def routed(self) -> bool:
        return self.dnet is not None

    @property
    def reachable(self) -> bool:
        return self.host != UNKNOWN_HOST

    def uri(self) -> str:
        hostport = self.host if self.port == 47808 else f"{self.host}:{self.port}"
        out = f"bacnet://{hostport}/{self.instance}"
        if self.routed:
            out += f"?dnet={self.dnet}&dadr={self.dadr}"
        return out

    def bacpypes_destination(self) -> str:
        """What bacpypes3 sends to: 'ip:port' or 'dnet:0xMAC' (routed)."""
        if self.routed:
            mac = self.dadr or ""
            return f"{self.dnet}:{int(mac, 16)}" if len(mac) <= 2 else f"{self.dnet}:0x{mac}"
        return f"{self.host}:{self.port}"

    def volttron_device_address(self) -> str:
        """What the platform driver's device config calls device_address."""
        if self.routed:
            return self.bacpypes_destination()
        return self.host if self.port == 47808 else f"{self.host}:{self.port}"

    def router(self) -> str | None:
        """The IP that reaches a routed device, for a static router entry."""
        if not self.routed or not self.reachable:
            return None
        return self.host if self.port == 47808 else f"{self.host}:{self.port}"


def parse(text: str, instance: int | None = None) -> BacnetAddress:
    """A bacnet:// URI. Also accepts the pre-0.4 shapes with a separate
    instance: '10.0.0.11', '10.0.0.11:47809', '1010:3', '1019:0x7F000001BAC2'
    (routed, route unknown)."""
    text = text.strip()
    if text.lower().startswith("bacnet://"):
        if text[9:].startswith("?/"):  # '?' as the host would read as a query string
            text = "bacnet://" + UNKNOWN_HOST + text[10:]
        u = urlsplit(text)
        host = (u.hostname or UNKNOWN_HOST).lower()
        if host in ("?", "unknown"):
            host = UNKNOWN_HOST
        port = u.port or 47808
        path = u.path.strip("/")
        if not path.isdigit():
            raise ValueError(f"{text}: the path must be the device instance, e.g. /202201")
        q = parse_qs(u.query)
        dnet = q.get("dnet", [None])[0]
        dadr = q.get("dadr", [None])[0]
        if (dnet is None) != (dadr is None):
            raise ValueError(f"{text}: dnet and dadr go together")
        if dnet is not None:
            if not dnet.isdigit():
                raise ValueError(f"{text}: dnet must be a network number")
            dadr = dadr.strip().removeprefix("0x").removeprefix("0X").upper()
            if not re.fullmatch(r"[0-9A-F]+", dadr):
                raise ValueError(f"{text}: dadr must be hex, e.g. 04")
            if len(dadr) % 2:
                dadr = "0" + dadr
        if host != UNKNOWN_HOST and not _IP_PORT.match(host):
            raise ValueError(f"{text}: host must be an IP address (or 'unknown' for now)")
        return BacnetAddress(host, int(path), port, int(dnet) if dnet else None, dadr)
    if instance is None:
        raise ValueError(f"{text!r} is not a bacnet:// address")
    if m := _IP_PORT.match(text):
        return BacnetAddress(m.group(1), instance, int(m.group(2) or 47808))
    if m := _LEGACY_ROUTED.match(text):
        mac = m.group(2).upper()
        if text.split(":")[1].startswith("0x"):
            pass
        elif mac.isdigit() and len(mac) <= 3:
            mac = f"{int(mac):02X}"  # a decimal MS/TP MAC
        if len(mac) % 2:
            mac = "0" + mac
        return BacnetAddress(UNKNOWN_HOST, instance, 47808, int(m.group(1)), mac)
    raise ValueError(f"{text!r} is not a BACnet address")


def is_bacnet_uri(text: str) -> bool:
    return text.strip().lower().startswith("bacnet://")
