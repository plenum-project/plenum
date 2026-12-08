"""The BACnet learner against a fake bacpypes3 application: no device, no
network. Guards the request shapes that only a live controller would
otherwise catch."""

from __future__ import annotations

import asyncio

import pytest

bacpypes3 = pytest.importorskip("bacpypes3")

from bacpypes3.apdu import ErrorRejectAbortNack  # noqa: E402
from bacpypes3.primitivedata import ObjectIdentifier  # noqa: E402

from plenum.connectors import bacnet_learn  # noqa: E402
from plenum.connectors.bacnet_address import parse  # noqa: E402


class FakeApp:
    """Answers object-list and per-object RPM the way a VAV would."""

    def __init__(self):
        self.rpm_calls: list[list] = []
        self.closed = False
        self.nsap = type("N", (), {"router_info_cache": None})()

    async def read_property(self, dest, objid, prop):
        if str(objid) == "device,202201" and prop == "object-list":
            return [
                ObjectIdentifier(("device", 202201)),
                ObjectIdentifier(("analog-input", 1)),
                ObjectIdentifier(("binary-value", 3)),
                ObjectIdentifier(("multi-state-value", 2)),
                ObjectIdentifier(("trend-log", 1)),
            ]
        raise ErrorRejectAbortNack("unknown-object")

    async def read_property_multiple(self, dest, parameter_list):
        self.rpm_calls.append(parameter_list)
        # the real one unpacks: object_identifier, property_reference_list, *rest
        objid, props, *rest = parameter_list
        assert isinstance(props, list) and not rest
        names = {
            "analog-input,1": "ZN-T",
            "binary-value,3": "OCC-CMD",
            "multi-state-value,2": "MODE",
        }
        out = []
        for p in props:
            if p == "object-name":
                out.append((objid, p, None, names[str(objid)]))
            elif p == "units":
                out.append((objid, p, None, "degrees-fahrenheit"))
            elif p == "state-text":
                out.append((objid, p, None, ["Off", "Heat", "Cool"]))
            elif p == "active-text":
                out.append((objid, p, None, "On"))
            elif p == "inactive-text":
                out.append((objid, p, None, "Off"))
            else:
                out.append((objid, p, None, type("Err", (), {"errorCode": "unknown-property"})()))
        return out

    def close(self):
        self.closed = True


def test_learn_reads_point_objects(monkeypatch):
    fake = FakeApp()
    monkeypatch.setattr(bacnet_learn, "_make_app", lambda target: fake)
    points = asyncio.run(
        bacnet_learn._learn(bacnet_learn.LearnTarget(parse("bacnet://192.0.2.101/202201")))
    )
    by_id = {p.external_id: p for p in points}
    assert set(by_id) == {
        "analogInput,1",
        "binaryValue,3",
        "multiStateValue,2",
    }  # no device, no trend-log
    assert (
        by_id["analogInput,1"].name == "ZN-T"
        and by_id["analogInput,1"].unit == "degrees-fahrenheit"
    )
    assert by_id["analogInput,1"].kind == "number" and not by_id["analogInput,1"].writable
    assert by_id["binaryValue,3"].kind == "bool" and by_id["binaryValue,3"].writable
    assert by_id["binaryValue,3"].attributes["enum_labels"] == ["Off", "On"]
    assert by_id["multiStateValue,2"].attributes["enum_labels"] == ["Off", "Heat", "Cool"]
    assert len(fake.rpm_calls) == 3 and all(len(c) == 2 for c in fake.rpm_calls)
    assert fake.closed


def test_camel():
    assert bacnet_learn.camel("analog-input") == "analogInput"
    assert bacnet_learn.camel("multi-state-value") == "multiStateValue"
    assert bacnet_learn.camel("accumulator") == "accumulator"


def test_bacnet_uri_round_trips():
    a = parse("bacnet://10.0.0.201/101004?dnet=1010&dadr=4")
    assert a.uri() == "bacnet://10.0.0.201/101004?dnet=1010&dadr=04"
    assert a.bacpypes_destination() == "1010:4" and a.router() == "10.0.0.201"
    b = parse("1019:0x7F000001B4C2", 2011)
    assert b.uri() == "bacnet://unknown/2011?dnet=1019&dadr=7F000001B4C2" and not b.reachable
    assert b.bacpypes_destination() == "1019:0x7F000001B4C2"
    c = parse("bacnet://?/5?dnet=2&dadr=0A")
    assert c.uri() == "bacnet://unknown/5?dnet=2&dadr=0A"
    with pytest.raises(ValueError):
        parse("bacnet://10.0.0.1/x")


def test_ping_and_learn_work_while_another_process_holds_47808():
    """0.7.2: on a host that is also a node, the node's BACnet proxy has UDP
    47808. Plenum's own client must speak from another port — a real device
    on the loopback, holding 47808, is asked from one."""
    import asyncio

    from bacpypes3.app import Application
    from bacpypes3.local.analog import AnalogValueObject
    from bacpypes3.local.device import DeviceObject
    from bacpypes3.local.networkport import NetworkPortObject

    from plenum.connectors import bacnet_address
    from plenum.connectors.bacnet_learn import LearnTarget, _learn, _ping

    async def run():
        device = Application.from_object_list(
            [
                DeviceObject(
                    objectIdentifier=("device", 4711), objectName="AHU-1", vendorIdentifier=999
                ),
                NetworkPortObject(
                    "127.0.0.1/8",  # the standard port, 47808: taken, as on a node
                    objectIdentifier=("network-port", 1),
                    objectName="port",
                    networkNumber=1,
                    networkNumberQuality="configured",
                ),
                AnalogValueObject(
                    objectIdentifier=("analog-value", 1),
                    objectName="SA-T",
                    presentValue=55.0,
                    units="degrees-fahrenheit",
                ),
            ]
        )
        try:
            await asyncio.sleep(0.3)
            target = LearnTarget(
                bacnet_address.parse("bacnet://127.0.0.1/4711"), "127.0.0.1/8", timeout_s=2.0
            )
            health = await _ping([target])
            points = await _learn(target)
        finally:
            device.close()
        return health, points

    health, points = asyncio.run(run())
    assert health[0].ok and "AHU-1" in health[0].detail, health[0].detail
    assert [(p.name, p.unit) for p in points] == [("SA-T", "degrees-fahrenheit")]


def test_a_local_port_that_will_not_open_is_said_plainly(monkeypatch):
    from plenum.connectors.bacnet_learn import LocalPortError, local_port_address

    assert local_port_address("127.0.0.1/8") == "127.0.0.1/8:0"
    assert local_port_address("127.0.0.1/8:47999") == "127.0.0.1/8:47999"  # named: left alone
    monkeypatch.setenv("PLENUM_BACNET_PORT", "47998")
    assert local_port_address("127.0.0.1/8") == "127.0.0.1/8:47998"
    monkeypatch.delenv("PLENUM_BACNET_PORT")
    with pytest.raises(LocalPortError, match="nothing was sent"):
        local_port_address("203.0.113.9/24")  # not an address of this host


def test_ping_accepts_a_reply_routed_back_from_another_network():
    """A device behind a router answers through it: the reply's NPDU carries
    the device's network and MAC as its source. The frame below is what a
    live router sent back for an object-name read of 1010:04. With only the
    path seeded in bacpypes3's routing cache the reply was dropped inside
    the library and the read timed out although the device had answered."""
    import socket
    import threading

    reply = bytes.fromhex(
        "810a0020"  # BVLL: original-unicast-NPDU, 32 octets
        "010803f20104"  # NPDU: source network 1010, source MAC 04
        "30000c0c02018a8c194d3e7508004148 55315f52463f".replace(" ", "")  # ComplexACK: "AHU1_RF"
    )
    router = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    router.bind(("127.0.0.1", 0))
    router.settimeout(5)
    seen: list[bytes] = []

    def serve():
        try:
            while True:
                data, sender = router.recvfrom(1500)
                seen.append(data)
                router.sendto(reply, sender)
        except OSError:
            pass

    threading.Thread(target=serve, daemon=True).start()
    port = router.getsockname()[1]
    try:
        target = bacnet_learn.LearnTarget(
            parse(f"bacnet://127.0.0.1:{port}/101004?dnet=1010&dadr=04"), "127.0.0.1", 2.0
        )
        (health,) = bacnet_learn.ping_bacnet([target])
    finally:
        router.close()
    # the request went to the router as a unicast NPDU for network 1010, MAC 04
    assert seen and seen[0][4:10] == bytes.fromhex("012403f20104")
    assert health.ok, health.detail
    assert "AHU1_RF" in health.detail
