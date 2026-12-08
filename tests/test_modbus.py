"""Modbus (0.7.0): points are built, not learned, and every one is read from
the device as it is built. The device here is modbus-tk's own TCP server on
the loopback, so the reads are real Modbus on a real socket."""

from __future__ import annotations

import socket
import struct

import pytest

from plenum import ops
from plenum.connectors import modbus
from plenum.connectors.modbus import Target, decode

modbus_tk = pytest.importorskip("modbus_tk")

UNIT = 3


def _regs(fmt: str, value) -> list[int]:
    """A value as big-endian registers (ABCD), the way most devices send it."""
    raw = struct.pack(">" + fmt, value)
    return [int.from_bytes(raw[i : i + 2], "big") for i in range(0, len(raw), 2)]


@pytest.fixture
def device():
    from modbus_tk import defines, modbus_tcp

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = modbus_tcp.TcpServer(port=port, address="127.0.0.1")
    server.start()
    slave = server.add_slave(UNIT)
    slave.add_block("holding", defines.HOLDING_REGISTERS, 100, 20)
    slave.add_block("input", defines.ANALOG_INPUTS, 0, 4)
    slave.add_block("coils", defines.COILS, 0, 8)
    slave.set_values("holding", 100, _regs("f", 480.25))  # volts, ABCD
    slave.set_values("holding", 104, [600])  # hertz x10
    slave.set_values("holding", 110, list(reversed(_regs("f", 480.25))))  # word-swapped (CDAB)
    slave.set_values("holding", 112, _regs("i", -12345))
    # 1,163,638 kWh as MOD10000, low register first (a Micrologic trip unit)
    slave.set_values("holding", 116, [3638, 116, 0, 0])
    slave.set_values("input", 0, [0xFFFE])  # -2 as int16
    slave.set_values("coils", 5, [1])
    yield f"modbus://127.0.0.1:{port}/{UNIT}"
    server.stop()


@pytest.fixture
def meter(db, device):
    assert ops.register_node(db, "node1", commit=True).ok
    r = ops.add_connection(db, "node1", "modbus", "MTR-1", device, "campus/bldg/MTR-1", commit=True)
    assert r.ok, r.problems
    return db


def test_address_and_decoding():
    assert Target.parse("10.0.0.20") == Target("10.0.0.20", 502, 1)
    assert Target.parse("10.0.0.20:1502/7").uri() == "modbus://10.0.0.20:1502/7"
    for bad in ("bacnet://10.0.0.20/1", "10.0.0.20/300", "10.0.0.20/x"):
        with pytest.raises(ValueError):
            Target.parse(bad)
    abcd = _regs("f", 480.25)
    assert decode(abcd, "float") == 480.25
    assert decode(list(reversed(abcd)), "float", word_swap=True) == 480.25  # CDAB
    dcba = [int.from_bytes(struct.pack("<f", 480.25)[i : i + 2], "big") for i in (0, 2)]
    assert decode(dcba, "float", byte_order="little") == 480.25
    assert decode([0xFFFE], "int16") == -2 and decode([0xFFFE], "uint16") == 65534
    assert decode(_regs("q", -5), "int64") == -5
    assert modbus.check_point("coil", 0, "float", "big")
    assert modbus.check_point("holding_register", 0, "bool", "big")
    assert modbus.check_point("holding_register", 70000, "uint16", "big")
    assert not modbus.check_point("holding_register", 100, "float", "big")


def test_mod10000_is_four_decimal_digits_a_register():
    assert decode([0, 0, 116, 3638], "int64m10k") == 1_163_638
    assert decode([3638, 116, 0, 0], "int64m10k", word_swap=True) == 1_163_638
    assert decode([116, 3638], "int32m10k") == 1_163_638
    assert decode([9999, 9999], "int32m10k") == 99_999_999
    assert decode([10000, 0], "int32m10k") is None  # not MOD10000
    assert modbus.m10k_from_raw(116 * 65536 + 3638, 4) == 1_163_638
    assert modbus.m10k_from_raw(10000, 2) is None
    assert modbus.check_point("holding_register", 0, "int64m10k", "little")
    assert not modbus.check_point("holding_register", 0, "int64m10k", "big")
    assert modbus.driver_point("holding_register", "int64m10k", "big", True) == {
        "table": "holding",
        "data_type": "uint64",
        "word_order": "little",
    }


def test_a_modbus_address_is_normalised_and_unit_ids_share_a_gateway(db):
    ops.register_node(db, "node1", commit=True)
    a = ops.add_connection(db, "node1", "modbus", "M1", "10.0.0.20/1", "c/b/M1", commit=True)
    assert a.ok and a.after["address"] == "modbus://10.0.0.20:502/1"
    # a second device behind the same gateway differs only by unit id
    assert ops.add_connection(db, "node1", "modbus", "M2", "10.0.0.20/2", "c/b/M2", commit=True).ok
    assert not ops.add_connection(db, "node1", "modbus", "M3", "nope://x", "c/b/M3", commit=True).ok
    assert ops.set_connection(db, "M1", address="10.0.0.21:1502/9", commit=True).after[
        "address"
    ] == ("modbus://10.0.0.21:1502/9")


def test_read_before_saving_shows_the_value_and_every_reading(meter):
    r = ops.read_modbus(meter, "MTR-1", "holding_register", 100, "float")
    assert r.ok and r.value == 480.25 and r.raw == _regs("f", 480.25)
    right = [
        i
        for i in r.interpretations
        if i["address"] == 100 and i["data_type"] == "float" and i["value"] == 480.25
    ]
    assert right == [
        {
            "address": 100,
            "data_type": "float",
            "byte_order": "big",
            "word_swap": False,
            "value": 480.25,
            "plausible": True,
        }
    ]
    # the wrong readings of the same registers are there too, to choose against
    assert {(i["data_type"], i["byte_order"], i["word_swap"]) for i in r.interpretations} >= {
        ("uint16", "big", False),
        ("int32", "little", True),
        ("float", "big", True),
    }
    # a register list that counts from 1: typed 101, the value is one lower
    off = ops.read_modbus(meter, "MTR-1", "holding_register", 101, "float")
    assert off.value != 480.25
    assert any(
        i["address"] == 100 and i["data_type"] == "float" and i["value"] == 480.25
        for i in off.interpretations
    )
    # word-swapped, scaled, signed, a coil
    assert (
        ops.read_modbus(meter, "MTR-1", "holding_register", 110, "float", word_swap=True).value
        == 480.25
    )
    assert (
        ops.read_modbus(meter, "MTR-1", "holding_register", 104, "uint16", scale=0.1).value == 60.0
    )
    assert ops.read_modbus(meter, "MTR-1", "holding_register", 112, "int32").value == -12345
    assert ops.read_modbus(meter, "MTR-1", "input_register", 0, "int16").value == -2
    coil = ops.read_modbus(meter, "MTR-1", "coil", 5, "bool")
    assert coil.value is True and coil.interpretations == []
    # no such register: the device says so, in words
    gone = ops.read_modbus(meter, "MTR-1", "holding_register", 5000, "uint16")
    assert not gone.ok and "illegal address" in gone.problems[0]
    assert not ops.read_modbus(meter, "MTR-1", "coil", 5, "float").ok  # refused before any read


def test_points_are_built_then_sit_on_the_device_like_learned_points(meter):
    v = ops.set_modbus_point(
        meter, "MTR-1", "Volts A-B", "holding_register", 100, "float", unit="V", commit=True
    )
    assert v.ok and v.after["register"] == "Volts_A_B"
    hz = ops.set_modbus_point(
        meter,
        "MTR-1",
        "Frequency",
        "holding_register",
        104,
        "uint16",
        scale=0.1,
        unit="Hz",
        commit=True,
    )
    assert hz.ok
    dup = ops.set_modbus_point(meter, "MTR-1", "Frequency", "holding_register", 105, "uint16")
    assert not dup.ok and "already has a point" in dup.problems[0]
    assert not ops.set_modbus_point(
        meter, "MTR-1", "X", "input_register", 0, "int16", writable=True
    ).ok
    live = ops.modbus_points(meter, "MTR-1", live=True)
    by = {p.name: p for p in live.points}
    assert by["Volts A-B"].value == 480.25 and by["Frequency"].value == 60.0
    assert by["Frequency"].scale == 0.1 and by["Volts A-B"].bound_to is None
    # the Tree's device pane sees them as it sees learned points
    learned = ops.learned_points(meter, "MTR-1").points
    assert [(p.name, p.kind, p.unit) for p in learned] == [
        ("Frequency", "number", "Hz"),
        ("Volts A-B", "number", "V"),
    ]
    # change one: the register name it was made with stays
    ch = ops.set_modbus_point(
        meter, "MTR-1", "Volts AB", "holding_register", 110, "float", word_swap=True, unit="V",
        point=v.id, commit=True,
    )  # fmt: skip
    assert ch.ok and ch.after["register"] == "Volts_A_B"
    assert {p.name: p for p in ops.modbus_points(meter, "MTR-1", live=True).points}[
        "Volts AB"
    ].value == 480.25
    # bind it: it is in the model; then it cannot be deleted from under the model
    site = ops.create(meter, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(meter, "MTR-1", location=site, connection="MTR-1", commit=True)
    assert len(ops.bind_connection(meter, "MTR-1", eq.target.id, commit=True).points) == 2
    kept = ops.remove_modbus_point(meter, v.id, commit=True)
    assert not kept.ok and "unbind it first" in kept.problems[0]
    bound = next(p for p in ops.modbus_points(meter, "MTR-1").points if p.id == v.id).bound_to
    assert ops.unbind(meter, bound, commit=True).ok
    assert ops.remove_modbus_point(meter, v.id, commit=True).ok
    assert [p.name for p in ops.modbus_points(meter, "MTR-1").points] == ["Frequency"]


def test_ping_and_status(meter, db):
    assert ops.connections(meter, "node1").connections[0].status == "unknown"
    r = ops.ping_devices(meter, ["MTR-1"])
    assert (
        r.answered == 1 and "unit 3 answered" in r.results[0]["detail"]
    )  # an exception answer counts
    ops.set_modbus_point(meter, "MTR-1", "Volts", "holding_register", 100, "float", commit=True)
    assert ops.ping_devices(meter, ["MTR-1"]).results[0]["detail"].startswith("unit 3 answered (")
    assert ops.connections(meter, "node1").connections[0].status == "ok"
    # nothing listening: fail, and said plainly
    ops.add_connection(
        meter, "node1", "modbus", "DEAD", "127.0.0.1:1/1", "campus/bldg/DEAD", commit=True
    )
    dead = ops.ping_devices(meter, ["DEAD"], timeout_s=1.0)
    assert dead.failed == 1 and "could not reach" in dead.results[0]["detail"]
    st = {c.label: c.status for c in ops.connections(meter, "node1").connections}
    assert st == {"DEAD": "fail", "MTR-1": "ok"}
    # there is no learn for Modbus, and saying so does not mark the device failed
    lr = ops.learn_device(meter, "MTR-1")
    assert not lr.ok and "no learn" in lr.problems[0]
    assert ops.connections(meter, "node1").connections[1].status == "ok"
    other = ops.modbus_points(meter, "nope")
    assert not other.points


# --- 0.7.4: templates, and finding registers in a maker's list -----------------


def test_a_device_s_points_become_a_template_for_the_next_device(meter, device):
    ops.set_modbus_point(
        meter, "MTR-1", "Volts A-B", "holding_register", 100, "float", unit="V", commit=True
    )
    hz = {"scale": 0.1, "unit": "Hz", "commit": True}
    ops.set_modbus_point(meter, "MTR-1", "Frequency", "holding_register", 104, "uint16", **hz)
    assert not ops.save_modbus_template(meter, "MTR-1", " ").ok
    dry = ops.save_modbus_template(meter, "MTR-1", "PM-test")
    assert dry.ok and not dry.committed and dry.after["points"] == 2
    assert ops.modbus_templates(meter).templates == []  # a dry run saved nothing
    assert ops.save_modbus_template(meter, "MTR-1", "PM-test", by="sam", commit=True).committed
    again = ops.save_modbus_template(meter, "MTR-1", "PM-test", commit=True)
    assert not again.ok and "exists" in again.problems[0]
    t = ops.modbus_templates(meter, "PM-test").templates[0]
    assert t.point_count == 2 and [(p.name, p.address, p.unit, p.scale) for p in t.points] == [
        ("Frequency", 104, "Hz", 0.1),
        ("Volts A-B", 100, "V", 1.0),
    ]
    assert not ops.apply_modbus_template(meter, "PM-test", []).ok
    assert not ops.apply_modbus_template(meter, "no-such", ["MTR-1"]).ok
    same = ops.apply_modbus_template(meter, "PM-test", ["MTR-1"], commit=True)
    assert same.created == 0 and same.skipped == 2 and not same.committed  # nothing to add


def test_applying_a_template_copies_points_that_read_on_the_new_device(db, device):
    ops.register_node(db, "node1", commit=True)
    host = device.rsplit("/", 1)[0]
    ops.add_connection(db, "node1", "modbus", "MTR-1", f"{host}/3", "c/b/MTR-1", commit=True)
    # a second device row for the same loopback meter, through another spelling of the host
    r2 = ops.add_connection(
        db, "node1", "modbus", "MTR-2", device.replace("127.0.0.1", "localhost"), "c/b/MTR-2",
        commit=True,
    )  # fmt: skip
    assert r2.ok, r2.problems
    volts = {"unit": "V", "commit": True}
    ops.set_modbus_point(db, "MTR-1", "Volts A-B", "holding_register", 100, "float", **volts)
    ops.set_modbus_point(db, "MTR-1", "Run", "coil", 5, "bool", commit=True)
    ops.save_modbus_template(db, "MTR-1", "PM-test", commit=True)
    ops.set_modbus_point(db, "MTR-2", "Run", "coil", 5, "bool", commit=True)  # already there
    dry = ops.apply_modbus_template(db, "PM-test", ["MTR-2", "nope"])
    assert dry.created == 1 and dry.skipped == 1 and not dry.committed
    assert [p.name for p in ops.modbus_points(db, "MTR-2").points] == ["Run"]
    r = ops.apply_modbus_template(db, "PM-test", ["MTR-2", "nope"], commit=True)
    assert r.committed and r.created == 1
    by = {d["connection"]: d for d in r.devices}
    assert by["MTR-2"]["created"] == 1 and by["MTR-2"]["skipped"] == ["Run"]
    assert by["nope"]["problem"]
    live = {p.name: p.value for p in ops.modbus_points(db, "MTR-2", live=True).points}
    assert live == {"Run": True, "Volts A-B": 480.25}  # the copy reads on the new device
    # the template is a copy: changing it later leaves devices alone, removing it too
    assert ops.remove_modbus_template(db, "PM-test", commit=True).ok
    assert len(ops.modbus_points(db, "MTR-2").points) == 2
    assert ops.modbus_templates(db).templates == []


def test_search_a_register_list_for_the_handful_wanted(tmp_path):
    from plenum.connectors.register_list import search

    openpyxl = pytest.importorskip("openpyxl")
    wb = openpyxl.Workbook()
    wb.active.title = "readme"
    wb.active.append(["How to use this document"])
    ws = wb.create_sheet("Detailed Map")
    ws.append(["Example Meter register list"])  # a title row above the headings
    ws.append(["Quantity", "Modbus Register", "# of Registers", "Data Type", "Units", "Access"])
    ws.append(["Meter Name", 30, 20, "UTF8", "---", "R/O"])
    ws.append(["Voltage A-B", 3020, 2, "FLOAT32", "V", "R/O"])
    ws.append(["Active Power Total", 3060, 2, "FLOAT32", "kW", "R/O"])
    ws.append(["Max Active Power Total", 27754, 2, "FLOAT32", "kW", "R/O"])
    ws.append(["Frequency", 3110, 2, "FLOAT32", "Hz", "R/O"])
    path = tmp_path / "meter-map.xlsx"
    wb.save(path)

    layout = search(str(path))
    detailed = next(s for s in layout["sheets"] if s["sheet"] == "Detailed Map")
    assert detailed["rows"] == 5 and detailed["columns"][:2] == ["Quantity", "Modbus Register"]
    found = search(str(path), "active power total")
    assert found["matched"] == 2
    assert found["rows"][0] == {
        "sheet": "Detailed Map",
        "Quantity": "Active Power Total",  # the plain one before "Max …"
        "Modbus Register": "3060",
        "# of Registers": "2",
        "Data Type": "FLOAT32",
        "Units": "kW",
        "Access": "R/O",
    }
    assert search(str(path), "VOLTAGE a-b")["rows"][0]["Modbus Register"] == "3020"
    assert search(str(path), "reactive")["rows"] == []
    assert search(str(path), "", sheet="Detailed Map")["rows"][0]["Quantity"] == "Meter Name"

    csv_path = tmp_path / "map.csv"
    csv_path.write_text(
        "Name,Address,Type,Unit\nSupply Temp,40011,INT16,degF\nSpeed,40012,INT16,%\n"
    )
    assert search(str(csv_path), "supply temp")["rows"][0]["Address"] == "40011"
    with pytest.raises(ValueError):
        search(str(tmp_path / "missing.xlsx"))
    (tmp_path / "x.pdf").write_text("x")
    with pytest.raises(ValueError, match="xlsx or .csv"):
        search(str(tmp_path / "x.pdf"))


def _as_the_node_driver(regs: list[int], d: dict):
    """Decode as volttron-lib-modbus-driver does (protocol-proxy-modbus,
    RegisterSpec.decode): a `<` type swaps the bytes of every register, then
    pymodbus converts with the word order."""
    pymodbus = pytest.importorskip("pymodbus.client.mixin")
    mixin = pymodbus.ModbusClientMixin
    name = d["data_type"]
    if name.startswith("<"):
        name = name[1:]
        regs = [((r & 0xFF) << 8) | (r >> 8) for r in regs]
    return mixin.convert_from_registers(regs, mixin.DATATYPE[name.upper()], d["word_order"])


def test_the_node_driver_decodes_a_point_as_plenum_reads_it():
    import itertools
    import random

    rng = random.Random(7)
    for data_type, (_code, count) in modbus.TYPES.items():
        if data_type == "bool":
            continue
        m10k = data_type in modbus.M10K
        for byte_order, word_swap in itertools.product(("big", "little"), (False, True)):
            if m10k and byte_order == "little":
                continue  # refused by check_point
            d = modbus.driver_point("holding_register", data_type, byte_order, word_swap)
            for _ in range(40):
                regs = [rng.randrange(10000 if m10k else 65536) for _ in range(count)]
                ours = decode(regs, data_type, byte_order, word_swap)
                theirs = _as_the_node_driver(regs, d)
                if m10k:  # the driver reads the raw integer; the sample view decodes it
                    theirs = modbus.m10k_from_raw(theirs, count)
                assert ours == theirs or (ours != ours and theirs != theirs), (d, regs)
    assert modbus.driver_point("coil", "bool") == {"table": "coil", "data_type": "bool"}
    assert modbus.driver_point("input_register", "float", "little", True) == {
        "table": "input",
        "data_type": "<float32",
        "word_order": "big",
    }


def test_bound_modbus_points_are_exported_to_the_node_and_scaled_in_history(meter, tmp_path):
    import json

    assert ops.set_modbus_point(
        meter, "MTR-1", "Volts A-B", "holding_register", 110, "float", word_swap=True, unit="V",
        commit=True,
    ).ok  # fmt: skip
    assert ops.set_modbus_point(
        meter, "MTR-1", "Frequency", "holding_register", 104, "uint16", scale=0.1, unit="Hz",
        commit=True,
    ).ok  # fmt: skip
    assert ops.set_modbus_point(meter, "MTR-1", "Run", "coil", 5, "bool", commit=True).ok
    # nothing bound: nothing polled
    assert ops.export_volttron_config(meter, "node1", tmp_path / "a").devices == []
    site = ops.create(meter, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(meter, "MTR-1", location=site, connection="MTR-1", commit=True)
    bound = ops.bind_connection(meter, "MTR-1", eq.target.id, commit=True).points
    assert len(bound) == 3

    r = ops.export_volttron_config(meter, "node1", tmp_path)
    assert [(d.device_path, d.points) for d in r.devices] == [("campus/bldg/MTR-1", 3)]
    cfg = json.loads((tmp_path / "devices" / "campus/bldg/MTR-1").read_text())
    assert cfg["driver_type"] == "modbus" and cfg["publish_depth_first_all"] is True
    dc = cfg["driver_config"]
    assert dc["device_address"] == "127.0.0.1" and dc["unit_id"] == UNIT
    assert isinstance(dc["port"], int) and dc["addressing"] == "offset"
    reg = (tmp_path / "registry" / "campus/bldg/MTR-1.csv").read_text().splitlines()
    assert reg[0] == "Volttron Point Name,Units,Table,Address,Data Type,Word Order,Writable,Notes"
    rows = {line.split(",")[0]: line for line in reg[1:]}
    with meter.cursor() as cur:
        cur.execute("select e.name, p.topic from point p join entity e on e.id = p.id")
        topics = dict(cur.fetchall())
    leaf = {name: topic.rsplit("/", 1)[1] for name, topic in topics.items()}
    assert rows[leaf["Volts A-B"]].endswith(",V,holding,110,float32,little,FALSE,")
    # the scale is not the driver's: it publishes 600, and history reads 60
    assert rows[leaf["Frequency"]].endswith(",Hz,holding,104,uint16,big,FALSE,")
    assert rows[leaf["Run"]].endswith(",,coil,5,bool,,FALSE,")
    assert "push.sh" in r.script

    with meter.cursor() as cur:
        for name, value in (("Frequency", 600), ("Volts A-B", 480.25), ("Run", True)):
            cur.execute(
                "insert into volttron.topics (topic_name) values (%s) returning topic_id",
                (topics[name],),
            )
            cur.execute(
                "insert into volttron.data (ts, topic_id, value_string) values "
                "('2026-01-01 10:00:00', %s, %s)",
                (cur.fetchone()[0], json.dumps(value)),
            )
        cur.execute(
            "select e.name, s.value_num, s.value_bool, s.raw "
            "from sample s join entity e on e.id = s.point_id order by e.name"
        )
        assert cur.fetchall() == [
            ("Frequency", 60.0, None, "600"),
            ("Run", None, True, "true"),
            ("Volts A-B", 480.25, None, "480.25"),
        ]
    meter.rollback()


def test_a_mod10000_point_reads_the_device_and_history_decodes_it(meter, device, tmp_path):
    import json

    with modbus.Reader(Target.parse(device)) as reader:
        assert modbus.read_point(reader, "holding_register", 116, "int64m10k", word_swap=True) == (
            1_163_638,
            [3638, 116, 0, 0],
        )
        seen = {
            (i["data_type"], i["word_swap"]): i
            for i in modbus.interpretations(reader, "holding_register", 116)
            if i["address"] == 116
        }
    assert seen[("int64m10k", True)]["value"] == 1_163_638
    assert seen[("int64m10k", True)]["plausible"]

    assert ops.set_modbus_point(
        meter, "MTR-1", "kWh", "holding_register", 116, "int64m10k", word_swap=True, unit="kWh",
        commit=True,
    ).ok  # fmt: skip
    site = ops.create(meter, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(meter, "MTR-1", location=site, connection="MTR-1", commit=True)
    assert len(ops.bind_connection(meter, "MTR-1", eq.target.id, commit=True).points) == 1
    ops.export_volttron_config(meter, "node1", tmp_path)
    reg = (tmp_path / "registry" / "campus/bldg/MTR-1.csv").read_text().splitlines()
    assert reg[1].endswith(",kWh,holding,116,uint64,little,FALSE,")

    with meter.cursor() as cur:
        cur.execute("select p.topic from point p join entity e on e.id = p.id where e.name = 'kWh'")
        topic = cur.fetchone()[0]
        cur.execute(
            "insert into volttron.topics (topic_name) values (%s) returning topic_id", (topic,)
        )
        tid = cur.fetchone()[0]
        # what the driver publishes: the four registers as one uint64, low register first
        raw = (116 << 16) | 3638
        for ts, value in (("10:00", raw), ("10:01", 10000), ("10:02", 1.5)):
            cur.execute(
                "insert into volttron.data (ts, topic_id, value_string) values (%s, %s, %s)",
                (f"2026-01-01 {ts}:00", tid, json.dumps(value)),
            )
        cur.execute(
            "select s.value_num, s.raw from sample s join entity e on e.id = s.point_id "
            "where e.name = 'kWh' order by s.ts"
        )
        assert cur.fetchall() == [(1_163_638.0, str(raw)), (None, "10000"), (None, "1.5")]
    meter.rollback()
