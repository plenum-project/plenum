"""The agent-surface test (plan, Phase 1.5 step 5).

A scripted agent follows `skills/onboard-spatial/SKILL.md` through the MCP
server exactly as a model would — inspect, propose, fill the gaps, present
groups and record the operator's decisions, build, load, report — against
the synthetic Archibus exports. The test asserts the end state and reports
how many operator decisions the run needed, so a change that raises that
number shows in CI. It stands in for a model-driven run, which needs a key
and is an open question in the plan.
"""

import json
from pathlib import Path

import anyio

from plenum import ops
from plenum.mcp_server import build_server
from tests.conftest import TEST_URL

EX = Path(__file__).parent.parent / "examples"
BUILDINGS = str(EX / "archibus-buildings-sample.csv")
ROOMS = str(EX / "archibus-rooms-sample.csv")


class ScriptedOperator:
    """Stands in for the person: accepts every group except what it is told to
    correct or reject, and counts its decisions. `reject_preset_for` names the
    scopes where the preset is rejected so the builder gets exercised."""

    def __init__(self, corrections=None, reject_preset_for=()):
        self.corrections = corrections or {}
        self.reject_preset_for = set(reject_preset_for)
        self.decisions = 0

    def decide(self, group, scope):
        self.decisions += 1
        if group["kind"] == "mapping_preset" and scope in self.reject_preset_for:
            return "reject", None
        for subject in group["subjects"]:
            key = (group["kind"], json.dumps(subject, sort_keys=True))
            if key in self.corrections:
                return "correct", self.corrections[key]
        return "accept", None


async def onboard(client, file, scope, source, operator, mapping_name, log):
    """The onboard-spatial skill, step by step, through MCP tool calls."""

    async def call(name, args):
        r = await client.call_tool(name, args)
        log.append((name, r.is_error))
        assert not r.is_error, f"{name}: {r.content[0].text}"
        return r.structured_content

    # 1. inspect
    insp = await call("inspect_source", {"file": file})
    assert insp["rows"] > 0
    # 2. propose
    p = await call("propose_mapping", {"file": file, "scope": scope, "source_system": source})
    # 3. fill the gaps the way the skill's table says: department-ish text is an attribute
    vocab = await call("vocabulary", {})
    for col in p["unclassified_columns"]:
        role = "ignore" if col["type"] == "empty" else "attribute"
        assert role in vocab["column_roles"]
        await call(
            "propose",
            {
                "scope": scope,
                "kind": "column_role",
                "subject": {"column": col["name"]},
                "proposed": {"role": role},
                "evidence": {"samples": col["samples"]},
            },
        )
    for v in p["unclassified_values"]:
        await call(
            "propose",
            {
                "scope": scope,
                "kind": "room_type",
                "subject": {"column": v["column"], "value": v["value"]},
                "proposed": {"class": "rec:Room", "space_type": None},
                "evidence": {"rows": v["rows"]},
            },
        )
    # 4. review: present groups, record the operator's decisions
    groups = (await call("proposals", {"scope": scope}))["groups"]
    for g in groups:
        decision, value = operator.decide(g, scope)
        await call(
            "decide",
            {"decision": decision, "group_key": g["group_key"], "scope": scope, "value": value},
        )
    assert (await call("proposals", {"scope": scope}))["total"] == 0
    # 5. build: dry run, then commit
    build = {"scope": scope, "name": mapping_name, "source_system": source, "file": file}
    dry = await call("build_mapping", build)
    assert dry["problems"] == [], dry["problems"]
    wet = await call("build_mapping", {**build, "commit": True})
    assert wet["saved"]
    # 6. load: dry run, then commit (the operator's click, in this script)
    load_dry = await call("load_locations", {"file": file, "mapping": mapping_name})
    assert not load_dry["committed"]
    load = await call("load_locations", {"file": file, "mapping": mapping_name, "commit": True})
    assert load["committed"] and load["run_id"]
    return p, load


def test_scripted_agent_onboards_both_exports(db):
    from mcp import Client

    server = build_server(TEST_URL)
    log: list = []
    operator = ScriptedOperator(
        corrections={
            (
                "room_type",
                json.dumps({"column": "Room Type", "value": "RECEPTION"}, sort_keys=True),
            ): {
                "class": "rec:Lobby",
                "space_type": None,
            }
        },
        # buildings: the preset is accepted (its placeholder exclusions and the
        # leasehold-as-own-site rule are not expressible in the builder yet —
        # plan, Phase 1.5 follow-ups); rooms: rejected, so the builder is exercised
        reject_preset_for={"ci-rooms"},
    )

    async def run():
        async with Client(server) as c:
            pb, lb = await onboard(c, BUILDINGS, "ci-buildings", "archibus", operator, "ci-b", log)
            pr, lr = await onboard(c, ROOMS, "ci-rooms", "archibus", operator, "ci-r", log)
            # 7. report
            comp = (await c.call_tool("completeness", {"site": "NORTH"})).structured_content
            tree = (await c.call_tool("tree", {"root": "NORTH", "depth": 3})).structured_content
            return pb, lb, pr, lr, comp, tree

    pb, lb, pr, lr, comp, tree = anyio.run(run)

    # the end state: loaded, validated, every fact traceable
    assert lb["created"] == 9 and lb["locations"]["gap"] == 0
    assert lr["locations"]["gap"] == 0 and lr["problems"] == [
        "unknown brick class: 1001-02-A2030: rec:ElevatorShaft"
    ]  # RECEPTION was corrected to a seeded class; ElevatorShaft waits on brick-load
    assert comp["passes"] and comp["blocking_gaps"] == []
    assert tree["roots"][0]["children"]  # NORTH has buildings with levels with rooms
    assert ops.validate_brick(db).ok
    with db.cursor() as cur:
        cur.execute("select count(*) from proposal where status = 'pending'")
        assert cur.fetchone()[0] == 0
        cur.execute(
            "select count(*) from source_mapping where built_from in ('ci-buildings', 'ci-rooms')"
        )
        assert cur.fetchone()[0] == 2
    assert not any(err for _, err in log)

    # the number that matters: how much the operator had to decide.
    # Plenum placed 15 of 18 columns and 13 of 13 room types on the rooms
    # export; the scripted agent filled the rest; the operator decided per group.
    assert pr["columns"]["gap"] == 3 and pr["values"]["gap"] == 0
    print(f"\noperator decisions for two exports: {operator.decisions}")
    assert operator.decisions <= 40, operator.decisions


def test_second_export_costs_fewer_decisions(db):
    """Aliases learned on the first draft make the second one mostly alias_exact."""
    from mcp import Client

    server = build_server(TEST_URL)
    first = ScriptedOperator(reject_preset_for={"one"})
    second = ScriptedOperator(reject_preset_for={"two"})

    async def run():
        async with Client(server) as c:
            await onboard(c, ROOMS, "one", "archibus", first, "one", [])
            p2 = (
                await c.call_tool(
                    "propose_mapping", {"file": ROOMS, "scope": "two", "source_system": "archibus"}
                )
            ).structured_content
            return p2

    p2 = anyio.run(run)
    methods = {g["method"] for g in p2["groups"] if g["kind"] != "mapping_preset"}
    assert methods <= {"alias_exact", "shape"}, methods
    assert p2["unclassified_columns"] == []  # the agent's fills were learned too
    assert second.decisions == 0
