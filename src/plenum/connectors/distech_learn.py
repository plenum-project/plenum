"""Learn a Distech ECLYPSE controller over its REST API (v1 or v2).

The REST client is the one the VOLTTRON driver polls with
(`plenum-node-distech`, in this repository under `node/distech`; the module
is `volttron.driver.interfaces.distech.client`),
so Plenum learns a controller exactly the way the node will read it: the
same v1/v2 detection, the same per-version learn, the same unit handling.
That module needs only `requests`; install the driver package without its
platform dependencies:

    pip install requests
    pip install --no-deps plenum_node_distech-<version>-py3-none-any.whl

The wheel is on the same release page as Plenum's.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from plenum.connectors.base import DiscoveredPoint, Health

INSTALL_HINT = (
    "the Distech REST client is not installed: pip install requests, then pip install --no-deps "
    "the plenum_node_distech wheel from the same release page as Plenum's (runbook 8.7)"
)


class LearnError(Exception):
    """The controller could not be learned (unreachable, refused, not an ECLYPSE)."""


@dataclass(frozen=True)
class Target:
    host: str
    scheme: str = "https"

    @classmethod
    def parse(cls, address: str) -> Target:
        """'https://10.0.0.9', '10.0.0.9' or 'bf01-vav-101.example.org' -> host + scheme."""
        a = address.strip()
        if "://" not in a:
            a = "https://" + a
        u = urlsplit(a)
        if u.scheme not in ("https", "http") or not u.hostname:
            raise ValueError(f"not a controller address: {address!r} (want https://host)")
        host = u.hostname + (f":{u.port}" if u.port else "")
        return cls(host=host, scheme=u.scheme)

    @property
    def url(self) -> str:
        return f"{self.scheme}://{self.host}"


def _kind(object_type: str) -> str:
    if object_type.startswith("binary"):
        return "bool"
    if object_type.startswith("multiState"):
        return "enum"
    return "number"


def learn_distech(
    target: Target, username: str, password: str, timeout_s: float = 10.0, verify_tls: bool = False
) -> tuple[int, list[DiscoveredPoint]]:
    """-> (REST API version, every point object on the controller)."""
    try:
        from volttron.driver.interfaces.distech.client import EclypseClient, EclypseError
    except ImportError as exc:
        raise ImportError(INSTALL_HINT) from exc
    client = EclypseClient(
        target.host,
        username,
        password,
        scheme=target.scheme,
        verify_tls=verify_tls,
        timeout=timeout_s,
        retries=1,
    )
    try:
        api = client.detect()
        objects = client.learn()
    except EclypseError as exc:
        raise LearnError(str(exc)) from exc
    points = [
        DiscoveredPoint(
            external_id=f"{o.object_type},{o.instance}",
            device_external_id=target.host,
            name=o.name,
            kind=_kind(o.object_type),
            unit=o.units or None,
            writable=o.writable,
            description=o.description or None,
            # the names of its states, as the BACnet learner gives them (0.41.1): a
            # multi-state point's in order, a binary point's as [inactive, active]
            attributes={"rest_api": api}
            | ({"enum_labels": list(o.states)} if getattr(o, "states", None) else {}),
        )
        for o in objects
    ]
    return api, points


def ping_distech(
    target: Target, username: str, password: str, timeout_s: float = 5.0, verify_tls: bool = False
) -> Health:
    """Is the controller there and does it take this login? The same v1/v2
    detection Learn and the node's poll start with. v1's detection request
    is itself authenticated; on v2 the detection request may not be, so one
    object collection is asked for with the login (a 404 — no objects of
    that type — still proves the login was accepted)."""
    try:
        from volttron.driver.interfaces.distech.client import (
            V2_OBJECTS,
            EclypseClient,
            EclypseError,
            v2_segment,
        )
    except ImportError as exc:
        raise ImportError(INSTALL_HINT) from exc
    client = EclypseClient(
        target.host,
        username,
        password,
        scheme=target.scheme,
        verify_tls=verify_tls,
        timeout=timeout_s,
        retries=0,
    )
    t0 = time.monotonic()
    try:
        api = client.detect()
        if api == 2:
            try:
                client.get(f"{V2_OBJECTS}/{v2_segment('analogInput')}")
            except EclypseError as exc:
                if exc.status != 404:
                    raise
    except EclypseError as exc:
        if exc.status == 401:
            return Health(False, "the controller answered but refused the login (401)")
        return Health(False, str(exc))
    ms = round((time.monotonic() - t0) * 1000, 1)
    return Health(True, f"REST API v{api}, login accepted", latency_ms=ms)
