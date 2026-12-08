"""The MCP server is a front on ops: same results, dry-run by default."""

import json
from pathlib import Path

import anyio
import pytest

from plenum import ops
from plenum.mcp_server import FILES_ONLY, build_server
from tests.conftest import TEST_URL

EX = Path(__file__).parent.parent / "examples"
BUILDINGS = (
    str(EX / "archibus-buildings-sample.csv"),
    str(EX / "mappings/archibus-buildings.toml"),
)
ROOMS = (str(EX / "archibus-rooms-sample.csv"), str(EX / "mappings/archibus-rooms.toml"))


def _run(coro_fn):
    return anyio.run(coro_fn)


async def _client():
    from mcp import Client

    return Client(build_server(TEST_URL))


def _payload(result):
    if result.structured_content:
        return result.structured_content
    return json.loads(result.content[0].text)


def test_tools_and_resources_listed(db):
    async def go():
        async with await _client() as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert {
                "migrate",
                "brick_load",
                "load_locations",
                "load_attributes",
                "export_brick",
                "validate_brick",
                "status",
                "completeness",
                "tree",
                "load_runs",
                "checks",
                "nodes",
                "connections",
                "learned_points",
                "search_register_list",
                "modbus_points",
                "read_modbus",
                "set_modbus_point",
                "modbus_templates",
                "save_modbus_template",
                "apply_modbus_template",
                "units",
                "map_unit",
                "ping_devices",
                "create_equipment",
                "bind_point",
                "bind_connection",
                "unbind_point",
                "import_devices",
                "remove_connection",
            } <= set(tools)
            schema = tools["import_devices"].input_schema["properties"]
            assert "routers" in schema
            assert tools["bind_point"].annotations.read_only_hint is False
            assert tools["load_locations"].annotations.read_only_hint is False
            assert tools["completeness"].annotations.read_only_hint is True
            assert tools["ping_devices"].annotations.read_only_hint is False  # it sets status
            uris = {str(r.uri) for r in (await c.list_resources()).resources}
            assert {"plenum://status", "plenum://completeness", "plenum://tree"} <= uris
            assert c.instructions and "dry run" in c.instructions

    _run(go)


def test_load_tool_dry_run_then_commit(db):
    async def go():
        async with await _client() as c:
            dry = _payload(
                await c.call_tool("load_locations", {"file": BUILDINGS[0], "mapping": BUILDINGS[1]})
            )
            assert dry["committed"] is False and dry["created"] == 9
            assert dry["locations"] == {"have": 9, "population": 9, "gap": 0}
            wet = _payload(
                await c.call_tool(
                    "load_locations",
                    {"file": BUILDINGS[0], "mapping": BUILDINGS[1], "commit": True},
                )
            )
            assert wet["committed"] is True and wet["run_id"] is not None
            runs = _payload(await c.call_tool("load_runs", {}))
            assert len(runs["runs"]) == 1 and runs["runs"][0]["created"] == 9

    _run(go)
    assert ops.status(db).roots == 4


def test_completeness_tool_and_resource_agree(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)

    async def go():
        async with await _client() as c:
            tool = _payload(await c.call_tool("completeness", {"site": "NORTH"}))
            assert tool["passes"] is True and tool["blocking_gaps"] == []
            res = await c.read_resource("plenum://completeness/NORTH")
            resource = json.loads(res.contents[0].text)
            assert resource["checks"] == tool["checks"]
            t = _payload(await c.call_tool("tree", {"root": "NORTH", "depth": 1}))
            assert t["roots"][0]["identifiers"]["archibus"] == "NORTH"
            assert t["roots"][0]["children"][0]["child_count"] >= 1

    _run(go)


def test_tool_error_is_reported_not_raised(db):
    async def go():
        async with await _client() as c:
            r = await c.call_tool("load_locations", {"file": "/no/such/file.csv"})
            assert r.is_error
            r = await c.call_tool("completeness", {"site": "NO-SUCH-SITE"})
            assert r.is_error and "NO-SUCH-SITE" in r.content[0].text
            r = await c.call_tool("tree", {"root": "NO-SUCH-SITE"})
            assert r.is_error

    _run(go)


@pytest.mark.skipif(TEST_URL is None, reason="needs a database")
def test_serve_is_wired_in_cli(monkeypatch):
    import plenum.mcp_server as m
    from plenum.cli import main

    called = {}
    monkeypatch.setattr(m, "serve", lambda url: called.update(url=url))
    assert main(["--database-url", TEST_URL, "serve"]) == 0
    assert called == {"url": TEST_URL}  # stdio; over HTTP it is the web app's /mcp


# --- 0.11.2: builds over MCP are off until an admin allows them ------------------


def _fill(schema: dict) -> dict:
    """Smallest arguments that pass a tool's schema."""
    out = {}
    for name in schema.get("required", []):
        spec = schema["properties"][name]
        kind = spec.get("type") or next(
            (a.get("type") for a in spec.get("anyOf", []) if a.get("type") != "null"), "string"
        )
        out[name] = {"string": "x", "array": [], "object": {}, "integer": 1, "number": 1.0}.get(
            kind, True
        )
    return out


def test_mcp_builds_are_off_until_allowed(db):
    """`plenum serve` builds the gated server: with the setting off a client
    reads and dry-runs, and anything that would change the model is refused —
    a commit, and every tool that writes without a dry run."""

    async def call(name, args):
        from mcp import Client

        async with Client(build_server(TEST_URL, gate_builds=True)) as c:
            return await c.call_tool(name, args), {t.name: t for t in (await c.list_tools()).tools}

    def refused(result):
        return result.is_error and "builds over MCP are turned off" in result.content[0].text

    assert not ops.mcp_builds_allowed(db)
    ahu = {"name": "AHU-1", "brick_class": "brick:Equipment"}
    r, tools = _run(lambda: call("add_equipment", ahu))
    assert not r.is_error and not _payload(r)["committed"]  # the dry run is shown
    r, _ = _run(lambda: call("add_equipment", {**ahu, "commit": True}))
    assert refused(r)
    assert _payload(_run(lambda: call("mechanical", {}))[0])["equipment"] == []

    direct = [
        t
        for t in tools.values()
        if not t.annotations.read_only_hint and "commit" not in t.input_schema["properties"]
    ]
    assert {t.name for t in direct} >= {"migrate", "brick_load", "decide", "propose"}
    # what writes a file and no model is the one kind let through, by name
    assert FILES_ONLY == {"upload_table"} <= {t.name for t in direct}
    for t in direct:
        if t.name in FILES_ONLY:
            continue
        r, _ = _run(lambda t=t: call(t.name, _fill(t.input_schema)))
        assert refused(r), t.name

    ops.set_mcp_builds(db, True)
    r, _ = _run(lambda: call("add_equipment", {**ahu, "commit": True}))
    assert not r.is_error and _payload(r)["committed"]
    ops.set_mcp_builds(db, False)
    r, _ = _run(lambda: call("add_equipment", {**ahu, "name": "AHU-2", "commit": True}))
    assert refused(r)


def test_mcp_builds_switch_from_the_cli_and_settings(db, capsys):
    from plenum.cli import main
    from plenum.web import build_app, required_role
    from tests.conftest import signed_in

    assert main(["--database-url", TEST_URL, "mcp-builds"]) == 0
    assert "off" in capsys.readouterr().out
    assert main(["--database-url", TEST_URL, "mcp-builds", "on"]) == 0
    assert "on" in capsys.readouterr().out and ops.mcp_builds_allowed(db)

    app = build_app(TEST_URL)
    admin = signed_in(app)
    assert admin.get("/api/settings/mcp").json() == {"allow_builds": True}
    assert admin.put("/api/settings/mcp", json={"allow_builds": False}).json() == {
        "allow_builds": False
    }
    assert required_role("PUT", "/api/settings/mcp") == "admin"
    operator = signed_in(app, "operator")
    assert operator.put("/api/settings/mcp", json={"allow_builds": True}).status_code == 403
    assert not ops.mcp_builds_allowed(db)


def test_load_attributes_takes_rows_over_mcp(db):
    """0.14.4: a table from the conversation loads with no file on the host —
    a dry run, then its plan. The switch for builds over MCP still decides."""
    spec = {
        "source": {"system": "real-estate", "ref": "Buildings list: {Name}"},
        "match": {"source": "archibus", "id": "{Code}"},
        "attributes": {
            "gross_area": {"column": "GSF", "unit": "ft²", "type": "number"},
            "year_built": {"column": "Year", "type": "integer"},
        },
    }
    rows = [{"Code": "1001", "Name": "Example Medical Building", "GSF": 182800, "Year": 2024}]

    async def go():
        from mcp import Client

        async with await _client() as c:
            await c.call_tool(
                "load_locations", {"file": BUILDINGS[0], "mapping": BUILDINGS[1], "commit": True}
            )
            dry = _payload(await c.call_tool("load_attributes", {"rows": rows, "spec": spec}))
            assert dry["committed"] is False and dry["matched"] == 1 and dry["plan"]
            bad = await c.call_tool("load_attributes", {"rows": rows})
            assert bad.is_error and "need a spec" in bad.content[0].text
        async with Client(build_server(TEST_URL, gate_builds=True)) as gated:
            off = await gated.call_tool("load_attributes", {"plan": dry["plan"], "commit": True})
            assert off.is_error and "builds over MCP are turned off" in off.content[0].text
        async with await _client() as c:
            wet = _payload(
                await c.call_tool("load_attributes", {"plan": dry["plan"], "commit": True})
            )
            assert wet["committed"] is True and wet["attributes"] == 2
            tree = _payload(await c.call_tool("tree", {"root": "1001", "depth": 0}))
            return tree

    tree = _run(go)
    node = tree["roots"][0] if "roots" in tree else tree
    got = {
        a["key"]: (a["value"], a["source_system"])
        for a in node["attributes"]
        if a["source_system"] == "real-estate"
    }
    assert got == {"gross_area": (182800.0, "real-estate"), "year_built": (2024, "real-estate")}
