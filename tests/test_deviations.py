"""0.12.1: approved deviations from Brick.

Plenum follows Brick. Where Brick's shapes refuse something true of the
building — a heat exchanger feeding a storage tank or a solar thermal
collector: HVAC equipment may feed only HVAC equipment, a valve or a space —
the link stays and a person approves that one finding, with a reason. The
check then reports it as an approved deviation, not a violation.
"""

import asyncio

import pytest

from plenum import ops
from plenum.cli import main
from plenum.mcp_server import build_server
from plenum.web import build_app, required_role
from tests.conftest import TEST_URL, signed_in

pytest.importorskip("brickschema")

REASON = "The heat exchanger heats the domestic water going to the tank."


def _id(result):
    assert result.ok and result.committed, result.problems
    return result.target.id


@pytest.fixture
def solar(db):
    """HX-2 feeds a tank and a collector: two findings; HX-2 feeds a coil: none."""
    ops.brick_load(db)
    m = {"db": db}
    m["hx"] = _id(ops.add_equipment(db, "HX-2", "brick:Heat_Exchanger", commit=True))
    m["tank"] = _id(ops.add_equipment(db, "DHW1", "brick:Storage_Tank", commit=True))
    m["panel"] = _id(
        ops.add_equipment(db, "Solar Collector", "brick:Solar_Thermal_Collector", commit=True)
    )
    m["coil"] = _id(ops.add_equipment(db, "HC-1", "brick:Heating_Coil", commit=True))
    for other in ("tank", "panel", "coil"):
        assert ops.relate(db, m["hx"], "feeds", m[other], commit=True).ok
    return m


def _finding(m, other="tank"):
    return {"subject": m["hx"], "path": "feeds", "object": m[other]}


def test_the_check_takes_its_findings_apart(solar):
    v = ops.validate_brick(solar["db"])
    assert not v.ok and len(v.violations) == 2
    assert {f.said for f in v.findings} == {"HX-2 feeds DHW1", "HX-2 feeds Solar Collector"}
    f = next(f for f in v.findings if f.object.id == solar["tank"])
    assert (f.severity, f.path, f.subject.id) == ("violation", "feeds", solar["hx"])
    assert f.subject.curie == "brick:Heat_Exchanger" and f.object.curie == "brick:Storage_Tank"
    assert not v.deviations and not v.stale


def test_an_approved_finding_is_a_deviation_not_a_violation(solar):
    db = solar["db"]
    dry = ops.approve_deviations(db, [_finding(solar)], REASON, "sam")
    assert dry.ok and not dry.committed and len(dry.deviations) == 1
    assert not ops.deviations(db).deviations  # a dry run writes nothing

    done = ops.approve_deviations(db, [_finding(solar)], REASON, "sam", commit=True)
    assert done.committed
    d = done.deviations[0]
    assert (d.said, d.reason, d.approved_by) == ("HX-2 feeds DHW1", REASON, "sam")

    v = ops.validate_brick(db)
    assert not v.ok and len(v.violations) == 1  # the collector is still a violation
    assert [x.id for x in v.deviations] == [d.id]
    assert sum(v.summary.values()) == 1 and len(v.findings) == 1

    ops.approve_deviations(db, [_finding(solar, "panel")], REASON, "sam", commit=True)
    v = ops.validate_brick(db)
    assert v.ok and not v.violations and len(v.deviations) == 2 and not v.summary

    # approving it again says it once
    again = ops.approve_deviations(db, [_finding(solar)], REASON, "sam", commit=True)
    assert again.ok and not again.deviations
    assert len(ops.deviations(db).deviations) == 2


def test_only_what_the_check_reports_can_be_approved(solar):
    db = solar["db"]
    fine = ops.approve_deviations(db, [_finding(solar, "coil")], REASON, "sam", commit=True)
    assert not fine.ok and "does not report HX-2 feeds HC-1" in fine.problems[0]
    backwards = {"subject": solar["tank"], "path": "feeds", "object": solar["hx"]}
    assert not ops.approve_deviations(db, [backwards], REASON, "sam", commit=True).ok
    assert not ops.approve_deviations(db, [_finding(solar)], "  ", "sam", commit=True).ok
    assert not ops.approve_deviations(db, [_finding(solar)], REASON, "", commit=True).ok
    assert not ops.approve_deviations(db, [], REASON, "sam", commit=True).ok
    unknown = ops.approve_deviations(db, [{"subject": "AHU-9"}], REASON, "sam", commit=True)
    assert "nothing is named 'AHU-9'" in unknown.problems[0]
    assert not ops.deviations(db).deviations

    # by name, when only one thing has the name
    named = {"subject": "HX-2", "path": "feeds", "object": "DHW1"}
    assert ops.approve_deviations(db, [named], REASON, "sam", commit=True).committed


def test_revoking_keeps_the_record_and_the_finding_returns(solar):
    db = solar["db"]
    d = ops.approve_deviations(db, [_finding(solar)], REASON, "sam", commit=True).deviations[0]
    assert not ops.revoke_deviation(db, d.id, "").ok
    assert not ops.revoke_deviation(db, "not-an-id", "jacob", commit=True).ok
    assert not ops.revoke_deviation(db, d.id, "jacob").committed  # dry run
    assert len(ops.deviations(db).deviations) == 1

    r = ops.revoke_deviation(db, d.id, "jacob", commit=True)
    assert r.committed and r.deviations[0].revoked_by == "jacob"
    listed = ops.deviations(db, revoked=True)
    assert not listed.deviations and [x.id for x in listed.revoked] == [d.id]
    assert len(ops.validate_brick(db).violations) == 2
    assert not ops.revoke_deviation(db, d.id, "jacob", commit=True).ok  # once

    # and it can be approved again
    assert ops.approve_deviations(db, [_finding(solar)], REASON, "sam", commit=True).committed
    assert len(ops.deviations(db, revoked=True).revoked) == 1


def test_a_removed_link_or_entity_takes_its_deviation(solar):
    db = solar["db"]
    both = [_finding(solar), _finding(solar, "panel")]
    assert ops.approve_deviations(db, both, REASON, "sam", commit=True).committed
    assert ops.unrelate(db, solar["hx"], "feeds", solar["tank"], commit=True).ok
    assert [d.said for d in ops.deviations(db).deviations] == ["HX-2 feeds Solar Collector"]
    with db.cursor() as cur:
        cur.execute("delete from entity where id = %s", (solar["panel"],))
    db.commit()
    assert not ops.deviations(db, revoked=True).deviations


def test_an_approval_the_check_no_longer_reports_is_stale(solar):
    db = solar["db"]
    assert ops.approve_deviations(db, [_finding(solar)], REASON, "sam", commit=True).committed
    # the tank becomes a coil: Brick accepts the link, the approval has nothing to cover
    with db.cursor() as cur:
        cur.execute(
            "update entity set brick_class = (select brick_class from entity where id = %s) "
            "where id = %s",
            (solar["coil"], solar["tank"]),
        )
    db.commit()
    v = ops.validate_brick(db)
    assert not v.deviations and [d.said for d in v.stale] == ["HX-2 feeds DHW1"]


def test_over_http_an_operator_approves_and_a_viewer_reads(solar):
    app = build_app(TEST_URL)
    body = {"findings": [_finding(solar)], "reason": REASON, "commit": True}
    viewer = signed_in(app, "viewer")
    assert viewer.post("/api/brick/deviations", json=body).status_code == 403
    assert viewer.get("/api/brick/deviations").status_code == 200
    assert required_role("POST", "/api/brick/deviations") == "operator"
    assert required_role("POST", "/api/brick/deviations/x/revoke") == "operator"

    operator = signed_in(app, "operator")
    # the name recorded is the session's: one sent in the body is not read
    r = operator.post("/api/brick/deviations", json={**body, "by": "someone else"})
    assert r.status_code == 200 and r.json()["committed"]
    d = operator.get("/api/brick/deviations").json()["deviations"][0]
    assert d["approved_by"] == "test-operator" and d["reason"] == REASON
    check = operator.post("/api/validate-brick").json()
    assert len(check["deviations"]) == 1 and len(check["findings"]) == 1

    assert viewer.post(f"/api/brick/deviations/{d['id']}/revoke", json={}).status_code == 403
    r = operator.post(f"/api/brick/deviations/{d['id']}/revoke", json={"commit": True})
    assert r.json()["committed"]
    assert not operator.get("/api/brick/deviations").json()["deviations"]


def test_over_mcp_it_is_a_build_and_a_dry_run_by_default(solar):
    db = solar["db"]

    async def call(name, args):
        from mcp import Client

        async with Client(build_server(TEST_URL, gate_builds=True)) as c:
            return await c.call_tool(name, args)

    args = {"findings": [_finding(solar)], "reason": REASON, "approved_by": "sam"}
    dry = asyncio.run(call("approve_brick_deviations", args))
    assert not dry.is_error and not dry.structured_content["committed"]
    refused = asyncio.run(call("approve_brick_deviations", {**args, "commit": True}))
    assert refused.is_error and "builds over MCP are turned off" in refused.content[0].text
    assert not ops.deviations(db).deviations

    ops.set_mcp_builds(db, True)
    done = asyncio.run(call("approve_brick_deviations", {**args, "commit": True}))
    assert done.structured_content["committed"]
    listed = asyncio.run(call("brick_deviations", {})).structured_content
    assert listed["deviations"][0]["approved_by"] == "sam"
    check = asyncio.run(call("validate_brick", {})).structured_content
    assert len(check["deviations"]) == 1 and len(check["violations"]) == 1


def test_the_app_agent_records_who_is_signed_in(solar):
    from plenum.agent import Agent

    agent = Agent(database_url=TEST_URL, allow_commit=True)
    agent._turn_actor = "sam"
    args = {
        "findings": [_finding(solar)],
        "reason": REASON,
        "approved_by": "whoever the model wrote",
        "commit": True,
    }
    _, is_error = asyncio.run(agent.run_tool("approve_brick_deviations", args))
    assert not is_error
    assert ops.deviations(solar["db"]).deviations[0].approved_by == "sam"


def test_cli(solar, capsys):
    base = ["--database-url", TEST_URL, "deviations"]
    assert main(base) == 0
    assert "no approved deviations" in capsys.readouterr().out
    approve = [*base, "approve", "HX-2", "feeds", "DHW1", "--by", "sam"]
    assert main(approve) == 1  # no reason
    assert main([*approve, "--reason", REASON, "--dry-run"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert main([*approve, "--reason", REASON]) == 0
    capsys.readouterr()
    assert main(base) == 0
    out = capsys.readouterr().out
    assert "HX-2 feeds DHW1" in out and REASON in out
    assert main(["--database-url", TEST_URL, "validate-brick"]) == 1  # the collector
    assert "1 approved deviation(s)" in capsys.readouterr().out
    d = ops.deviations(solar["db"]).deviations[0]
    assert main([*base, "revoke", d.id, "--by", "sam"]) == 0
    assert not ops.deviations(solar["db"]).deviations
