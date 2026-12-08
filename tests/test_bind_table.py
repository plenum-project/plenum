"""0.18.2: points from a table. One row a point; a device need not be learned."""

from __future__ import annotations

import json

import pytest

from plenum import ops
from plenum.ops.bind_table import object_id
from tests.test_points import ZAT, ZSP, world  # noqa: F401 - the fixture

ROWS = [
    # the learned controller: its zone temperature goes on VAV-201, its setpoint on VAV-202
    {"device": "VAV_201", "object": "AI1", "target": "VAV-201", "brick_class": ZAT,
     "historian_id": "p:site:r:aaaa-0001"},
    {"device": "VAV_201", "object": "AV-2", "target": "VAV-202",
     "brick_class": "Zone Air Temperature Setpoint"},
    # a controller that was never learned: the same objects, declared
    {"device": "VAV_202", "object": "analogInput,1", "target": "VAV-202", "brick_class": ZAT,
     "name": "ZN-T", "unit": "degF", "historian_id": "p:site:r:aaaa-0002"},
]  # fmt: skip


@pytest.mark.parametrize(
    "text, want",
    [
        ("AV5", "analogValue,5"),
        ("av-5", "analogValue,5"),
        ("AV 05", "analogValue,5"),
        ("analog-value 5", "analogValue,5"),
        ("analogValue,5", "analogValue,5"),
        ("BI3", "binaryInput,3"),
        ("MSV1", "multiStateValue,1"),
        ("MV:12", "multiStateValue,12"),
        ("AO105", "analogOutput,105"),
        ("ZN-T", None),
        ("5", None),
        ("XX5", None),
        ("", None),
    ],
)
def test_an_object_is_read_the_ways_people_write_it(text, want):
    assert object_id(text) == want


def test_a_table_binds_learned_and_never_learned_devices_alike(world):  # noqa: F811
    db = world["db"]
    dry = ops.bind_table(db, rows=ROWS, under="Building A")
    assert dry.ok and not dry.committed and dry.plan
    assert (dry.total, dry.ready, dry.already, dry.declared) == (3, 3, 0, 1)
    assert (dry.devices, dry.targets) == (2, 2)
    assert dry.by_class == {ZAT: 2, ZSP: 1}
    assert ops.status(db).to_dict()  # nothing written: the model is as it was
    with db.cursor() as cur:
        cur.execute("select count(*) from point")
        assert cur.fetchone()[0] == 0
    db.rollback()

    done = ops.bind_table(db, plan=dry.plan, by="sam", commit=True)
    assert done.ok and done.committed and done.ready == 3
    with db.cursor() as cur:
        cur.execute(
            "select e.name, o.name, cp.external_id, cp.attributes ? 'declared', "
            "(select external_id from identifier i where i.entity_id = p.id "
            " and i.source_system = 'historian') "
            "from point p join entity e on e.id = p.id "
            "join entity o on o.id = p.equipment_id "
            "join connection_point cp on cp.id = p.connection_point_id "
            "join connection c on c.id = cp.connection_id order by c.label, cp.external_id"
        )
        rows = cur.fetchall()
    db.rollback()
    assert rows == [
        ("Zone Air Temperature Sensor", "VAV-201", "analogInput,1", False, "p:site:r:aaaa-0001"),
        ("Zone Air Temperature Setpoint", "VAV-202", "analogValue,2", False, None),
        ("Zone Air Temperature Sensor", "VAV-202", "analogInput,1", True, "p:site:r:aaaa-0002"),
    ]
    # a plan is built once
    again = ops.bind_table(db, plan=dry.plan, commit=True)
    assert not again.ok and "already built" in again.problems[0]


def test_a_declared_point_is_polled_like_a_learned_one(world):  # noqa: F811
    from plenum.connectors.volttron import device_configs

    db = world["db"]
    dry = ops.bind_table(db, rows=ROWS, under="Building A")
    assert ops.bind_table(db, plan=dry.plan, commit=True).committed
    configs = {d.device_path: d for d in device_configs(db, "node1").devices}
    reg = configs["campus/bldg/VAV_202"].registry_csv.splitlines()
    assert len(reg) == 2 and "ZN-T,ZN-T,°F,,analogInput,presentValue,FALSE,1" in reg[1]


def test_a_table_run_again_changes_nothing(world):  # noqa: F811
    db = world["db"]
    first = ops.bind_table(db, rows=ROWS, under="Building A")
    assert ops.bind_table(db, plan=first.plan, commit=True).committed
    again = ops.bind_table(db, rows=ROWS, under="Building A")
    assert again.ok and (again.ready, again.already) == (0, 3)


def test_nothing_is_written_while_a_row_has_a_problem(world):  # noqa: F811
    db = world["db"]
    rows = [
        *ROWS,
        {"device": "VAV_201", "object": "AV99", "target": "VAV-201", "brick_class": ZSP},
        {"device": "NOPE", "object": "AV1", "target": "VAV-201", "brick_class": ZSP},
        {"device": "VAV_202", "object": "AV3", "target": "VAV-999", "brick_class": ZSP},
        {"device": "VAV_202", "object": "AV4", "target": "VAV-202", "brick_class": "Not A Class"},
        {"device": "VAV_202", "object": "ZN-T", "target": "VAV-202", "brick_class": ZSP},
        {"device": "VAV_202", "object": "AI1", "target": "VAV-202", "brick_class": ZSP},
        {"device": "VAV_202", "object": "AV5", "target": "VAV-202", "brick_class": ZAT},
        {"device": "VAV_202", "object": "AV6", "target": "VAV-201", "brick_class": ZSP,
         "historian_id": "p:site:r:aaaa-0001"},
        {"device": "", "object": "AV7", "target": "VAV-201", "brick_class": ZSP},
    ]  # fmt: skip
    r = ops.bind_table(db, rows=rows, under="Building A", show=50)
    assert not r.ok and r.problem_rows == 9 and r.ready == 3 and r.plan
    why = {t.row: t.problem for t in r.rows if t.state == "problem"}
    assert "has no AV99" in why[4] and "it was learned" in why[4]  # checked against the learn
    assert "no connection matches" in why[5]
    assert "VAV-999" in why[6]
    assert "unknown point class" in why[7]
    assert "not an object Plenum can read" in why[8]
    assert "row 3 already names" in why[9]
    assert "already has a Zone Air Temperature Sensor" in why[10] and "qualifier" in why[10]
    assert "row 1 already carries historian ID" in why[11]
    assert why[12] == "no device"
    assert [t.state for t in r.rows[:9]] == ["problem"] * 9  # problem rows first
    built = ops.bind_table(db, plan=r.plan, commit=True)
    assert not built.committed and built.problem_rows == 9
    with db.cursor() as cur:
        cur.execute("select count(*) from point")
        assert cur.fetchone()[0] == 0
    db.rollback()


def test_a_qualifier_tells_two_of_one_class_apart(world):  # noqa: F811
    db = world["db"]
    rows = [
        {"device": "VAV_202", "object": "AI1", "target": "VAV-202", "brick_class": ZAT,
         "qualifier": "North"},
        {"device": "VAV_202", "object": "AI2", "target": "VAV-202", "brick_class": ZAT,
         "qualifier": "South"},
    ]  # fmt: skip
    dry = ops.bind_table(db, rows=rows, under="Building A")
    assert dry.ok, [t.problem for t in dry.rows]
    assert ops.bind_table(db, plan=dry.plan, commit=True).committed
    with db.cursor() as cur:
        cur.execute("select name from entity where kind = 'point' order by name")
        assert [r[0] for r in cur.fetchall()] == [
            "Zone Air Temperature Sensor North",
            "Zone Air Temperature Sensor South",
        ]
    db.rollback()


def test_a_file_with_its_own_headers_is_mapped(world, tmp_path):  # noqa: F811
    db = world["db"]
    f = tmp_path / "points.csv"
    f.write_text(
        "﻿Controller,bacnetCur,Equipment,Class,Historian ID\n"
        "VAV_201,AI1,VAV-201,Zone Air Temperature Sensor,p:x:r:1\n"
        "VAV_202,AV2,VAV-202,Zone Air Temperature Setpoint,\n",
        encoding="utf-8",
    )
    r = ops.bind_table(
        db, file=f, under="Building A", columns={"device": "Controller", "object": "bacnetCur"}
    )
    assert r.ok and r.ready == 2 and r.declared == 1, [t.problem for t in r.rows]
    bad = ops.bind_table(db, file=f, columns={"thing": "Controller"})
    assert not bad.ok and "unknown column" in bad.problems[0]
    assert not ops.bind_table(db, file=tmp_path / "missing.csv").ok
    assert not ops.bind_table(db, rows=[]).ok
    assert "run it without commit" in ops.bind_table(db, rows=ROWS, commit=True).problems[0]


def test_over_mcp_the_table_is_a_tool_with_a_dry_run(world):  # noqa: F811
    import asyncio

    from tests.test_mcp_server import _client

    async def go():
        async with await _client() as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert {"bind_table", "bind_table_template"} <= set(tools)
            assert "commit" in tools["bind_table"].input_schema["properties"]
            r = await c.call_tool("bind_table", {"rows": ROWS, "under": "Building A"})
            body = json.loads(r.content[0].text)
            assert body["ready"] == 3 and body["plan"] and not body["committed"]
            t = json.loads((await c.call_tool("bind_table_template", {})).content[0].text)
            assert t["required"] == ["device", "object", "target", "brick_class"]

    asyncio.run(go())


def test_under_a_building_a_bare_name_is_also_a_room_in_it(world):  # noqa: F811
    # a room pressure monitor's points go on the room; with `under` the room's
    # name was looked up as an equipment's id and not found (0.18.9)
    db = world["db"]
    other = ops.create(db, "Building B", "rec:Building", commit=True).target.id
    ops.create(db, "Room 210", "rec:Room", other, commit=True)  # the same name next door
    rows = [
        {"device": "VAV_201", "object": "AI1", "target": "Room 210", "brick_class": ZAT},
        {"device": "VAV_201", "object": "AV-2", "target": "VAV-202",
         "brick_class": "Zone Air Temperature Setpoint"},
        {"device": "VAV_202", "object": "AI5", "target": "Room 999", "brick_class": ZAT},
    ]  # fmt: skip
    dry = ops.bind_table(db, rows=rows, under="Building A", show=50)
    by_target = {r.target: r for r in dry.rows}
    assert by_target["Room 210"].state == "ready" and by_target["VAV-202"].state == "ready"
    assert by_target["Room 999"].problem == (
        "no equipment, loop or space named 'Room 999' in Building A"
    )
    good = ops.bind_table(db, rows=rows[:2], under="Building A")
    done = ops.bind_table(db, plan=good.plan, by="sam", commit=True)
    assert done.ok and done.committed
    with db.cursor() as cur:
        cur.execute("select location_id::text from point where location_id is not null")
        assert [r[0] for r in cur.fetchall()] == [world["room"]]
    db.rollback()
    # without `under` the bare name is every building's, and two rooms have it
    loose = ops.bind_table(db, rows=rows[:1])
    assert "matches 2" in loose.rows[0].problem
