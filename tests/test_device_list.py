"""The device list: Plenum's format, and other exports mapped into it."""

from pathlib import Path

from plenum.connectors.device_list import detect_layout, inspect_device_list, read_device_list

EX = Path(__file__).resolve().parents[1] / "examples"


def test_plenum_format_reads_as_is():
    dl = read_device_list(EX / "plenum-devices-sample.csv")
    assert dl.layout == "plenum" and dl.mapping["address"] == "address"
    assert [r.name for r in dl.rows] == ["AH_1", "AH_1_SF", "VAV_201"]
    assert dl.rows[1].bacnet().uri() == "bacnet://192.0.2.201/101003?dnet=1010&dadr=03"
    assert dl.rows[1].notes == "supply fan VFD"
    insp = inspect_device_list(EX / "plenum-devices-sample.csv")
    assert insp["count"] == 3 and len(insp["devices"]) == 2  # the bare IP has no device ID
    assert insp["problems"][0].startswith("VAV_201:")
    assert insp["networks"] == [{"network": 1010, "devices": 1, "router": "192.0.2.201"}]


def test_device_table_maps_automatically():
    dl = read_device_list(EX / "bacnet-device-table-sample.csv")
    assert dl.layout == "device-table" and len(dl.rows) == 7
    by = {r.name: r for r in dl.rows}
    assert by["VAV_201"].bacnet().uri() == "bacnet://192.0.2.101/202201"
    assert by["AH_1_SF_VFD"].bacnet().uri() == "bacnet://unknown/201101?dnet=2010&dadr=03"
    insp = inspect_device_list(EX / "bacnet-device-table-sample.csv")
    assert {n["network"] for n in insp["networks"]} == {2010, 2019}
    assert "routers=" in insp["note"]


def test_haystack_conn_export_maps_and_skips_disabled():
    dl = read_device_list(EX / "haystack-conn-sample.csv")
    assert dl.layout == "haystack-conn"
    assert dl.mapping["name"].startswith("dis (without the leading 'BLDG ')")
    names = [r.name for r in dl.rows]
    assert names == ["CHWP-3", "VAV/EAV-206", "AH-1 SF", "ACM1010 (CHWS)", "Power Monitoring"]
    assert dl.skipped == ["BLDG Nortek PLC Ah-1 Supply: disabled at the source"]
    by = {r.name: r for r in dl.rows}
    assert by["AH-1 SF"].vendor == "Siemens Building Technologies" and by["AH-1 SF"].model is None
    assert by["AH-1 SF"].notes == "AHU1_SF"
    # the export carries vendorName and an empty vendorname twin: the one with data wins
    assert dl.mapping["vendor"] == "vendorName" and by["CHWP-3"].model == "ABB ECLIPSE 80 ACH580"
    insp = inspect_device_list(EX / "haystack-conn-sample.csv", prefix="annex/")
    dev = {d["name"]: d for d in insp["devices"]}
    assert dev["VAV/EAV-206"]["device_path"] == "annex/VAV_EAV-206"
    assert dev["ACM1010 (CHWS)"]["device_path"] == "annex/ACM1010_CHWS"
    assert "device_path is prefix/name" in insp["note"]
    routers = {n["network"]: n["router"] for n in insp["networks"]}
    assert routers == {1010: "192.0.2.201", 1036: "192.0.2.144"}
    assert insp["skipped"] and not insp["problems"]


def test_other_layouts_need_a_column_map(tmp_path):
    f = tmp_path / "mine.csv"
    f.write_text(
        "Controller,IP,Dev ID,Area\nVAV-1,10.0.0.5,2001,Floor 2\nVAV-2,10.0.0.6,2002,Floor 2\n"
    )
    assert detect_layout(["Controller", "IP", "Dev ID", "Area"]) == "generic"
    guessed = read_device_list(f)  # Controller and IP are known synonyms, Dev ID is not
    assert guessed.layout == "generic" and guessed.mapping["name"] == "Controller"
    assert guessed.rows[0].device_instance is None
    insp = inspect_device_list(f)
    assert insp["problems"][0].startswith("VAV-1:")  # an IP without a device ID
    mapped = read_device_list(f, {"instance": "Dev ID", "group": "Area"})
    assert mapped.rows[0].bacnet().uri() == "bacnet://10.0.0.5/2001"
    assert mapped.rows[0].group == "Floor 2"
    f2 = tmp_path / "odd.csv"
    f2.write_text("a,b\n1,2\n")
    unknown = read_device_list(f2)
    assert unknown.layout == "unknown" and "no column for name and address" in unknown.problems[0]
