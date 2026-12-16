"""A fake ECLYPSE controller behind a requests.Session-compatible object.

Shapes are copied from a real ECY-VAV (REST API v1, firmware 1.19): the object-type index, the
per-type href listings, and text-encoded read-property-multiple entries.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from volttron.driver.base.interfaces import BaseInterface

API = "/api/rest/v1"


class FakeResponse:
    def __init__(self, status: int, body: Any):
        self.status_code = status
        self._body = body
        self.text = body if isinstance(body, str) else json.dumps(body)
        self.headers = {"content-type": "text/html" if isinstance(body, str) else "application/json"}

    def json(self):
        if isinstance(self._body, str):
            raise ValueError("not json")
        return self._body


class FakeController:
    """Holds objects as {(camelType, instance): {property: textValue}}; records every request."""

    def __init__(self):
        self.auth = None
        self.verify = True
        self.calls: list[tuple[str, str, Any, Any]] = []
        self.fail_next: int | None = None  # status to return on the next request, once
        self.objects: dict[tuple[str, int], dict[str, str]] = {
            ("analogInput", 105): {
                "objectName": "DP",
                "presentValue": "0.0486",
                "statusFlags": "[,,,]",
                "reliability": "No Fault Detected",
                "outOfService": "false",
                "units": " inH₂O",
                "description": "duct static",
            },
            ("analogInput", 5021): {
                "objectName": "SAT",
                "presentValue": "NaN",
                "statusFlags": "[,fault,,]",
                "reliability": "Communication Failure",
                "outOfService": "false",
                "units": "°F",
                "description": "",
            },
            ("analogValue", 7): {
                "objectName": "Zone Temp Setpoint",
                "presentValue": "72.0",
                "statusFlags": "[,,,]",
                "units": "°F",
                "description": "",
            },
            ("binaryValue", 3): {
                "objectName": "Occupied",
                "presentValue": "active",
                "statusFlags": "[,,,]",
                "description": "",
                "inactiveText": "Unoccupied",
                "activeText": "Occupied",
            },
            ("multiStateValue", 2): {
                "objectName": "Mode",
                "presentValue": "Heating",
                "statusFlags": "[,,,]",
                "description": "",
                "stateText": "[Off,Heating,Cooling]",
            },
            ("trendLog", 1): {"objectName": "TL1"},
        }
        self.writes: list[tuple[str, int, str, Any]] = []

    # requests.Session surface used by the client -------------------------------------------
    def request(self, method: str, url: str, timeout=None, allow_redirects=True, params=None, json=None):
        if API not in url:
            # The v2 probe, GET /api/rest: a live v1 unit redirects to /api/rest/ and answers 403
            # with an HTML page.
            self.calls.append((method, url.split("://", 1)[1].split("/", 1)[1], params, json))
            return FakeResponse(403, "<html><title>ECLYPSE</title>Forbidden</html>")
        path = url.split(API, 1)[1]
        self.calls.append((method, path, params, json))
        if self.fail_next is not None:
            status, self.fail_next = self.fail_next, None
            return FakeResponse(status, {"error": "forced"})
        if method == "GET":
            return self._get(path)
        return self._post(path, params or {}, json or {})

    def _dashed(self, camel: str) -> str:
        return "".join("-" + c.lower() if c.isupper() else c for c in camel)

    def _get(self, path: str) -> FakeResponse:
        if path == "/info/device":
            return FakeResponse(
                200,
                {
                    "hostName": "LS01-VAV-101",
                    "modelName": "ECY-VAV Rev 1.0A",
                    "softwareVersion": "1.19.23041.871",
                    "vendorName": "Distech Controls, Inc.",
                },
            )
        if path == "/protocols/bacnet/local/objects":
            types = sorted({t for t, _ in self.objects})
            return FakeResponse(
                200,
                {
                    "bacnetObjectTypes": [
                        {"name": t, "href": f"{API}/protocols/bacnet/local/objects/{self._dashed(t)}"}
                        for t in types
                    ]
                },
            )
        if path.startswith("/protocols/bacnet/local/objects/"):
            dashed = path.rsplit("/", 1)[1]
            items = [
                {"href": f"{API}{path}/{i}", "name": f"{t}_{i}"}
                for (t, i) in self.objects
                if self._dashed(t) == dashed
            ]
            return FakeResponse(200, items)
        return FakeResponse(404, "not found")

    def _post(self, path: str, params: dict, body: dict) -> FakeResponse:
        if path == "/protocols/bacnet/local/objects/read-property-multiple":
            out = []
            for ref in body.get("propertyReferences", []):
                key = (ref["type"], int(ref["instance"]))
                props = self.objects.get(key)
                entry = {"type": ref["type"], "instance": ref["instance"], "property": ref["property"]}
                if props is not None and ref["property"] in props:
                    entry["value"] = props[ref["property"]]
                else:  # the real controller puts the error in the value, as text
                    entry["value"] = "errorClass=Property, errorCode=Unknown Property"
                out.append(entry)
            return FakeResponse(200, out)
        if path.endswith("/properties/present-value"):
            parts = path.split("/")
            dashed, inst = parts[-4], int(parts[-3])
            camel = dashed.split("-")[0] + "".join(p.capitalize() for p in dashed.split("-")[1:])
            self.writes.append((camel, inst, str(params.get("priority")), body.get("value")))
            if (camel, inst) in self.objects and body.get("value") != "null":
                self.objects[(camel, inst)]["presentValue"] = body["value"]
            return FakeResponse(200, {"value": body.get("value")})
        return FakeResponse(404, "not found")


V2 = "/api/rest/v2"
V2_UNITS_OUT = {"°F": "DegreesFahrenheit", " inH₂O": "InchesOfWater"}


class FakeV2Controller(FakeController):
    """The same objects, served the way a live v2 ECLYPSE answered:
    a JSON version probe, plural collection segments keyed by instance with hyphenated keys and
    enum units, a bulk read that wants `property-references` and wraps its reply in `results`,
    and `instance: -1` answered with N copies of one object."""

    def __init__(self):
        super().__init__()
        self.objects[("analogValue", 8)] = {
            "objectName": "SpaceHum",
            "presentValue": "NaN",
            "statusFlags": "[,,,]",
            "units": "Luxes",  # an enum no table entry covers
            "description": "",
        }

    def request(self, method: str, url: str, timeout=None, allow_redirects=True, params=None, json=None):
        path = "/" + url.split("://", 1)[1].split("/", 1)[1]
        self.calls.append((method, path, params, json))
        if self.fail_next is not None:
            status, self.fail_next = self.fail_next, None
            return FakeResponse(status, {"error": "forced"})
        if path == "/api/rest":
            return FakeResponse(200, {"versions": [2]})
        objects = V2 + "/services/bacnet/local/objects"
        if method == "POST" and path == objects + "/read-property-multiple":
            body = json or {}
            if "property-references" not in body:
                return FakeResponse(400, {"error": "property-references parameter missing"})
            results = []
            refs = body["property-references"]
            for ref in refs:
                inst = int(ref["instance"])
                if inst == -1:  # not a fan-out: N copies of the last object
                    last = [k for k in self.objects if k[0] == ref["type"]][-1]
                    v = self.objects[last].get(ref["property"])
                    results.append(
                        {"type": ref["type"], "instance": -1, "property": ref["property"], "value": v}
                    )
                    continue
                props = self.objects.get((ref["type"], inst))
                e = {"type": ref["type"], "instance": inst, "property": ref["property"]}
                if props is not None and ref["property"] in props:
                    e["value"] = props[ref["property"]]
                else:
                    e["value"] = "errorClass=Property, errorCode=Unknown Property"
                results.append(e)
            return FakeResponse(200, {"results": results})
        if method == "GET" and path.startswith(objects + "/"):
            seg = path.rsplit("/", 1)[1]
            out = {}
            for (t, i), props in self.objects.items():
                if self._plural(t) != seg:
                    continue
                pv = props.get("presentValue")
                if t.startswith("analog"):
                    pv = "NaN" if pv == "NaN" else float(pv)
                elif t.startswith("binary"):
                    pv = "Active" if str(pv).lower() == "active" else "Inactive"
                elif t.startswith("multiState"):
                    pv = 3
                obj = {
                    "key": str(i),
                    "object-name": props.get("objectName", ""),
                    "description": props.get("description", ""),
                    "object-type": t[0].upper() + t[1:],
                    "present-value": pv,
                }
                if "units" in props:
                    obj["units"] = V2_UNITS_OUT.get(props["units"], props["units"])
                if "stateText" in props:
                    obj["state-text"] = props["stateText"].strip("[]").split(",")
                for camel, dashed in (("inactiveText", "inactive-text"), ("activeText", "active-text")):
                    if camel in props:
                        obj[dashed] = props[camel]
                out[str(i)] = obj
            if not out and seg.endswith("s") is False:
                return FakeResponse(404, "not found")
            return FakeResponse(200, out) if out else FakeResponse(404, "not found")
        return FakeResponse(404, "<html>not found</html>")

    def _plural(self, camel: str) -> str:
        d = self._dashed(camel)
        return d + "s"


class FakeDriverAgent:
    """The interface only stores this; nothing in the driver calls into it."""


@pytest.fixture
def controller() -> FakeController:
    return FakeController()


@pytest.fixture
def v2controller() -> FakeV2Controller:
    return FakeV2Controller()


@pytest.fixture
def interface(controller):
    from volttron.driver.base.config import RemoteConfig

    from volttron.driver.interfaces.distech.client import EclypseClient
    from volttron.driver.interfaces.distech.distech import Distech

    cfg = RemoteConfig(driver_type="distech", host="10.0.0.1", username="u", password="p")
    iface: Distech = Distech(cfg, FakeDriverAgent())
    iface._client = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=1)
    assert isinstance(iface, BaseInterface)
    return iface


REGISTRY = [
    {
        "Volttron Point Name": "DP",
        "Units": "inH2O",
        "Unit Details": "",
        "Object Type": "analogInput",
        "Instance": "105",
        "Property": "",
        "Writable": "FALSE",
        "Write Priority": "",
        "Notes": "duct static",
    },
    {
        "Volttron Point Name": "SAT",
        "Units": "degF",
        "Unit Details": "",
        "Object Type": "analog-input",
        "Instance": "5021",
        "Property": "present-value",
        "Writable": "FALSE",
        "Write Priority": "",
        "Notes": "",
    },
    {
        "Volttron Point Name": "ZoneTempSp",
        "Units": "degF",
        "Unit Details": "",
        "Object Type": "analogValue",
        "Instance": "7",
        "Property": "",
        "Writable": "TRUE",
        "Write Priority": "10",
        "Notes": "",
    },
    {
        "Volttron Point Name": "Occupied",
        "Units": "",
        "Unit Details": "",
        "Object Type": "binaryValue",
        "Instance": "3",
        "Property": "",
        "Writable": "FALSE",
        "Write Priority": "",
        "Notes": "",
    },
    {
        "Volttron Point Name": "Mode",
        "Units": "",
        "Unit Details": "",
        "Object Type": "multiStateValue",
        "Instance": "2",
        "Property": "",
        "Writable": "FALSE",
        "Write Priority": "",
        "Notes": "",
    },
]


BASE_TOPIC = "devices/site/vav101"


def load_registry(iface, rows=REGISTRY, base_topic=BASE_TOPIC):
    """Do what the platform driver does: prepare rows, validate, create and insert registers."""
    prepared = iface.prepare_registry_config([dict(r) for r in rows], iface.config)
    for row in prepared:
        reg = iface.create_register(iface.REGISTER_CONFIG_CLASS(**row))
        iface.insert_register(reg, base_topic)
    iface.finalize_setup(initial_setup=True)
    return prepared
