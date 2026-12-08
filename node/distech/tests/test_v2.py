"""REST API v1/v2 detection and the v2 differences, against a fake shaped like a live v2 ECLYPSE."""

from __future__ import annotations

import pytest

from volttron.driver.interfaces.distech.client import EclypseClient, EclypseError, v2_segment
from volttron.driver.interfaces.distech.distech import STATUS_FLAGS_SUFFIX

from .conftest import BASE_TOPIC, FakeController, FakeDriverAgent, load_registry


def test_v1_unit_is_detected_by_api_not_model(controller):
    c = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    assert c.detect() == 1
    paths = [p for _, p, _, _ in controller.calls]
    assert paths[:2] == ["api/rest", "/info/device"]  # the HTML 403 probe, then the v1 verify


def test_v2_unit_is_detected_from_the_json_probe(v2controller):
    c = EclypseClient("10.0.0.2", "u", "p", session=v2controller, retries=0)
    assert c.detect() == 2
    assert c.detect() == 2 and len(v2controller.calls) == 1  # decided once


def test_neither_api_names_both_attempts():
    class Nothing(FakeController):
        def request(self, method, url, **kw):
            from .conftest import FakeResponse

            return FakeResponse(404, "<html>no</html>")

    c = EclypseClient("10.0.0.3", "u", "p", session=Nothing(), retries=0)
    with pytest.raises(EclypseError, match="v2 probe .* v1 verify"):
        c.detect()


def test_v2_segments_are_plural():
    assert v2_segment("analogValue") == "analog-values"
    assert v2_segment("multi-state-value") == "multi-state-values"
    assert v2_segment("binaryInput") == "binary-inputs"


def test_v2_learn_is_one_collection_get_per_type(v2controller):
    c = EclypseClient("10.0.0.2", "u", "p", session=v2controller, retries=0)
    objs = {(o.object_type, o.instance): o for o in c.learn()}
    sat = objs[("analogInput", 5021)]
    assert sat.name == "SAT" and sat.units == "°F" and sat.present_value is None  # "NaN" -> no value
    assert objs[("analogInput", 105)].units == "inH₂O"  # enum mapped
    assert objs[("analogValue", 8)].units == ""  # unmapped enum: no unit, never a guess
    assert objs[("binaryValue", 3)].present_value is True
    assert objs[("analogValue", 7)].writable and not sat.writable
    gets = [p for m, p, _, _ in v2controller.calls if m == "GET" and "/objects/" in p]
    assert all(p.endswith("s") for p in gets)  # plural segments only
    assert not any(m == "POST" for m, *_ in v2controller.calls)  # no instance -1 bulk read


def test_v2_bulk_read_uses_its_body_key_and_envelope(v2controller):
    c = EclypseClient("10.0.0.2", "u", "p", session=v2controller, retries=0)
    out = c.read_property_multiple(
        [
            {"type": "analogInput", "instance": 105, "property": "presentValue"},
            {"type": "analogInput", "instance": 999, "property": "presentValue"},
        ]
    )
    body = [b for m, _, _, b in v2controller.calls if m == "POST"][0]
    assert "property-references" in body and "propertyReferences" not in body
    assert out[0]["value"] == "0.0486"
    assert out[1]["value"] is None and "errorClass" in out[1]["error"]


def test_v2_refuses_instance_minus_one(v2controller):
    c = EclypseClient("10.0.0.2", "u", "p", session=v2controller, retries=0)
    with pytest.raises(EclypseError, match="not a fan-out"):
        c.read_property_multiple([{"type": "analogValue", "instance": -1, "property": "objectName"}])


def test_a_v2_device_polls_through_the_interface(v2controller):
    from volttron.driver.base.config import RemoteConfig

    from volttron.driver.interfaces.distech.distech import Distech

    iface = Distech(
        RemoteConfig(driver_type="distech", host="10.0.0.2", username="u", password="p"), FakeDriverAgent()
    )
    iface._client = EclypseClient("10.0.0.2", "u", "p", session=v2controller, retries=0)
    load_registry(iface)
    results, errors = iface._get_multiple_points(list(iface.point_map))
    assert errors == {}
    assert results[f"{BASE_TOPIC}/DP"] == pytest.approx(0.0486)
    assert results[f"{BASE_TOPIC}/SAT"] is None
    assert results[f"{BASE_TOPIC}/SAT{STATUS_FLAGS_SUFFIX}"] == "[,fault,,]"
    assert f"{BASE_TOPIC}/DP{STATUS_FLAGS_SUFFIX}" not in results


def test_flags_are_published_when_set_and_once_when_cleared(interface, controller):
    load_registry(interface)
    topics = list(interface.point_map)
    flag = f"{BASE_TOPIC}/SAT{STATUS_FLAGS_SUFFIX}"
    assert interface._get_multiple_points(topics)[0][flag] == "[,fault,,]"
    controller.objects[("analogInput", 5021)]["statusFlags"] = "[,,,]"
    assert interface._get_multiple_points(topics)[0][flag] == "[,,,]"  # the clear, once
    assert flag not in interface._get_multiple_points(topics)[0]  # then nothing


def test_a_refused_login_is_fetched_again_from_plenum(controller, monkeypatch):
    from volttron.driver.base.config import RemoteConfig

    from volttron.driver.interfaces.distech import distech

    calls = []

    class FakeNodeClient:
        def get(self, ref):
            calls.append(("get", ref))
            return type("C", (), {"username": "ops", "secret": "old"})()

        def refresh(self, ref):
            calls.append(("refresh", ref))
            return type("C", (), {"username": "ops", "secret": "new"})()

    monkeypatch.setattr(distech, "_node_client", FakeNodeClient())
    iface = distech.Distech(
        RemoteConfig(driver_type="distech", host="10.0.0.1", credential="secret://plenum/lakeside"),
        FakeDriverAgent(),
    )
    user, pw = iface.config.resolve_login()
    iface._client = EclypseClient("10.0.0.1", user, pw, session=controller, retries=0)
    load_registry(iface)
    iface.client.detect()
    controller.fail_next = 401  # the password was replaced in Plenum
    results, errors = iface._get_multiple_points(list(iface.point_map))
    assert errors == {} and results
    assert calls == [("get", "secret://plenum/lakeside"), ("refresh", "secret://plenum/lakeside")]
    assert controller.auth == ("ops", "new")
