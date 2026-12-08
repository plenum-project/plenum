from __future__ import annotations

import pytest
from volttron.driver.base.config import RemoteConfig
from volttron.driver.base.interfaces import DriverInterfaceError

from volttron.driver.interfaces.distech.distech import (
    STATUS_FLAGS_SUFFIX,
    Distech,
    DistechRemoteConfig,
    parse_status_flags,
    parse_value,
)

from .conftest import REGISTRY, FakeDriverAgent, load_registry

BASE = "devices/site/vav101"


def test_parse_status_flags():
    assert parse_status_flags("[,,,]") == {
        "in-alarm": False,
        "fault": False,
        "overridden": False,
        "out-of-service": False,
    }
    assert parse_status_flags("[,fault,,]")["fault"] is True
    assert parse_status_flags("[in-alarm,,overridden,]") == {
        "in-alarm": True,
        "fault": False,
        "overridden": True,
        "out-of-service": False,
    }


@pytest.mark.parametrize(
    ("object_type", "text", "expected"),
    [
        ("analogInput", "31.1", 31.1),
        ("analogInput", "NaN", None),
        ("analogValue", "garbage", None),
        ("binaryValue", "active", True),
        ("binaryInput", "false", False),
        ("binaryOutput", "maybe", None),
        ("multiStateValue", "3", 3),
        ("multiStateValue", "Heating", "Heating"),
    ],
)
def test_parse_present_value(object_type, text, expected):
    assert parse_value(object_type, "presentValue", text) == expected


def test_non_present_value_properties_stay_text():
    assert parse_value("analogInput", "statusFlags", "[,fault,,]") == "[,fault,,]"
    assert parse_value("analogInput", "reliability", "Communication Failure") == "Communication Failure"


def test_companion_rows_added_for_present_value_points(interface):
    prepared = load_registry(interface)
    names = [r["Volttron Point Name"] for r in prepared]
    assert names == [
        "DP",
        "DP" + STATUS_FLAGS_SUFFIX,
        "SAT",
        "SAT" + STATUS_FLAGS_SUFFIX,
        "ZoneTempSp",
        "ZoneTempSp" + STATUS_FLAGS_SUFFIX,
        "Occupied",
        "Occupied" + STATUS_FLAGS_SUFFIX,
        "Mode",
        "Mode" + STATUS_FLAGS_SUFFIX,
    ]
    companion = next(r for r in prepared if r["Volttron Point Name"] == "ZoneTempSp" + STATUS_FLAGS_SUFFIX)
    assert companion["Property"] == "statusFlags"
    assert companion["Writable"] is False
    assert companion["Units"] == ""


def test_companions_off_when_disabled(controller):
    cfg = RemoteConfig(driver_type="distech", host="h", username="u", password="p", read_status_flags=False)
    iface = Distech(cfg, FakeDriverAgent())
    assert len(iface.prepare_registry_config([dict(r) for r in REGISTRY], cfg)) == len(REGISTRY)


def test_poll_is_one_rpm_with_values_and_flags(interface, controller):
    load_registry(interface)
    topics = list(interface.point_map)
    results, errors = interface.get_multiple_points(topics)
    rpm_calls = [c for c in controller.calls if c[1].endswith("read-property-multiple")]
    assert len(rpm_calls) == 1
    assert len(rpm_calls[0][3]["propertyReferences"]) == 10  # 5 points x (value + flags)
    assert results[f"{BASE}/DP"] == pytest.approx(0.0486)
    assert f"{BASE}/DP{STATUS_FLAGS_SUFFIX}" not in results  # all clear: not published
    assert results[f"{BASE}/SAT"] is None  # NaN -> gap
    assert results[f"{BASE}/SAT{STATUS_FLAGS_SUFFIX}"] == "[,fault,,]"
    assert results[f"{BASE}/Occupied"] is True
    assert results[f"{BASE}/Mode"] == "Heating"
    assert results[f"{BASE}/ZoneTempSp"] == 72.0
    assert errors == {}


def test_poll_chunks_by_max_per_request(controller):
    cfg = RemoteConfig(driver_type="distech", host="h", username="u", password="p", max_per_request=3)
    iface = Distech(cfg, FakeDriverAgent())
    from volttron.driver.interfaces.distech.client import EclypseClient

    iface._client = EclypseClient("h", "u", "p", session=controller, retries=0)
    load_registry(iface)
    results, errors = iface.get_multiple_points(list(iface.point_map))
    rpm_calls = [c for c in controller.calls if c[1].endswith("read-property-multiple")]
    assert len(rpm_calls) == 4  # 10 refs / 3 per request
    assert len(results) == 6 and errors == {}  # 5 values + the one flag that is set


def test_missing_entry_becomes_error_not_silence(interface, controller):
    load_registry(interface)
    del controller.objects[("analogValue", 7)]
    results, errors = interface.get_multiple_points(list(interface.point_map))
    assert f"{BASE}/ZoneTempSp" not in results
    assert "Unknown Property" in errors[f"{BASE}/ZoneTempSp"]
    assert f"{BASE}/DP" in results


def test_transport_failure_errors_every_point_in_chunk(interface, controller):
    load_registry(interface)
    controller.fail_next = 401
    results, errors = interface.get_multiple_points(list(interface.point_map))
    assert results == {}
    assert len(errors) == 10
    assert "401" in next(iter(errors.values()))


def test_get_point_single(interface):
    load_registry(interface)
    assert interface.get_point(f"{BASE}/DP") == pytest.approx(0.0486)
    with pytest.raises(DriverInterfaceError):
        interface.get_point(f"{BASE}/Nope")


def test_writes_disabled_by_default(interface, controller):
    load_registry(interface)
    with pytest.raises(DriverInterfaceError, match="write_enabled"):
        interface.set_point(f"{BASE}/ZoneTempSp", 70.0)
    assert controller.writes == []


def test_write_when_enabled_respects_priority_and_read_only(controller):
    cfg = RemoteConfig(driver_type="distech", host="h", username="u", password="p", write_enabled=True)
    iface = Distech(cfg, FakeDriverAgent())
    from volttron.driver.interfaces.distech.client import EclypseClient

    iface._client = EclypseClient("h", "u", "p", session=controller, retries=0)
    load_registry(iface)
    iface.get_multiple_points([f"{BASE}/ZoneTempSp"])  # a poll before any write records the clean value
    assert iface.set_point(f"{BASE}/ZoneTempSp", 70.5) == 70.5
    assert controller.writes == [("analogValue", 7, "10", "70.5")]
    with pytest.raises(DriverInterfaceError, match="read-only"):
        iface.set_point(f"{BASE}/DP", 1)
    with pytest.raises(DriverInterfaceError, match="min_priority"):
        iface.set_point(f"{BASE}/ZoneTempSp", 70.5, priority=4)
    iface.revert_point(f"{BASE}/ZoneTempSp")  # back to the clean value the controller reported
    assert controller.writes[-1] == ("analogValue", 7, "10", "72.0")


def test_write_priority_below_min_is_rejected_at_register_creation(interface):
    row = dict(REGISTRY[2]) | {"Write Priority": "3"}
    with pytest.raises(DriverInterfaceError, match="min_priority"):
        interface.create_register(interface.REGISTER_CONFIG_CLASS(**row))


def test_unsupported_object_type_rejected(interface):
    row = dict(REGISTRY[0]) | {"Object Type": "trendLog"}
    with pytest.raises(DriverInterfaceError, match="unsupported"):
        interface.create_register(interface.REGISTER_CONFIG_CLASS(**row))


def test_credential_resolution_from_environment(monkeypatch):
    cfg = DistechRemoteConfig(driver_type="distech", host="h", credential="lakeside")
    with pytest.raises(DriverInterfaceError, match="DISTECH_LAKESIDE_USER"):
        cfg.resolve_login()
    monkeypatch.setenv("DISTECH_LAKESIDE_USER", "admin")
    monkeypatch.setenv("DISTECH_LAKESIDE_PASS", "s3cret")
    assert cfg.resolve_login() == ("admin", "s3cret")


def test_unique_remote_id_is_the_host():
    cfg = RemoteConfig(driver_type="distech", host="10.0.0.9", credential="x")
    assert Distech.unique_remote_id("devices/a/b", cfg) == ("10.0.0.9",)


def test_error_text_in_value_is_an_error_not_a_value(interface, controller):
    load_registry(interface)
    controller.objects[("analogInput", 105)]["presentValue"] = (
        "errorClass=Property, errorCode=Unknown Property"
    )
    results, errors = interface.get_multiple_points(list(interface.point_map))
    assert f"{BASE}/DP" not in results
    assert errors[f"{BASE}/DP"].startswith("errorClass=")
