from __future__ import annotations

import csv
import json

from volttron.driver.interfaces.distech.client import EclypseClient
from volttron.driver.interfaces.distech.registry import REGISTRY_COLUMNS, device_config, discover, main


def test_discover_one_row_per_point_object(controller):
    client = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    rows = discover(client)
    names = {r["Volttron Point Name"]: r for r in rows}
    assert set(names) == {"DP", "SAT", "Zone_Temp_Setpoint", "Occupied", "Mode"}  # trendLog excluded
    assert names["DP"]["Units"] == "inH₂O"
    assert names["DP"]["Notes"] == "duct static"
    assert names["DP"]["Object Type"] == "analogInput" and names["DP"]["Instance"] == 105
    assert names["SAT"]["Writable"] == "FALSE"
    # binary / multi-state objects have no units property; the cell stays empty, never an error string
    assert names["Occupied"]["Units"] == "" and names["Mode"]["Units"] == ""
    units_refs = [
        r
        for c in controller.calls
        if c[1].endswith("read-property-multiple")
        for r in c[3]["propertyReferences"]
        if r["property"] == "units"
    ]
    assert {r["type"] for r in units_refs} == {"analogInput", "analogValue"}
    # one describe RPM per object type present, and one more for the state names of each
    # type that has states (binary, multi-state)
    rpm = [c for c in controller.calls if c[1].endswith("read-property-multiple")]
    assert len(rpm) == 6


def test_discover_filters_types(controller):
    client = EclypseClient("10.0.0.1", "u", "p", session=controller, retries=0)
    rows = discover(client, types=["binary-value"])
    assert [r["Volttron Point Name"] for r in rows] == ["Occupied"]


def test_device_config_carries_credential_name_not_login():
    cfg = device_config("10.0.0.1", "lakeside", 300, False, "LS01-VAV-101.csv")
    assert cfg["driver_type"] == "distech"
    assert cfg["driver_config"]["credential"] == "lakeside"
    assert "password" not in json.dumps(cfg)
    assert cfg["driver_config"]["write_enabled"] is False
    assert cfg["registry_config"] == "config://LS01-VAV-101.csv"


def test_cli_writes_csv_and_config(controller, tmp_path, monkeypatch):
    monkeypatch.setenv("DISTECH_LAB_USER", "u")
    monkeypatch.setenv("DISTECH_LAB_PASS", "p")
    monkeypatch.setattr("requests.Session", lambda: controller)
    assert main(["10.0.0.1", "--credential", "lab", "--out", str(tmp_path)]) == 0
    csv_path = tmp_path / "LS01-VAV-101.csv"
    with csv_path.open(newline="") as f:
        reader = csv.DictReader(f)
        assert reader.fieldnames == REGISTRY_COLUMNS
        rows = list(reader)
    assert len(rows) == 5
    cfg = json.loads((tmp_path / "LS01-VAV-101.config").read_text())
    assert cfg["driver_config"]["host"] == "10.0.0.1"


def test_cli_refuses_without_credentials(monkeypatch, capsys):
    monkeypatch.delenv("DISTECH_LAB_USER", raising=False)
    assert main(["10.0.0.1", "--credential", "lab"]) == 2
