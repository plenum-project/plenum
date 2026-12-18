"""The in-process agent: tools from the MCP server, a fake model, commits refused."""

import json
from pathlib import Path
from types import SimpleNamespace

import anyio

from plenum.agent import Agent, AgentConfig, Conversation, agent_config
from plenum.mcp_server import build_server
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in

EX = Path(__file__).parent.parent / "examples"
ROOMS = str(EX / "archibus-rooms-sample.csv")


class FakeModel:
    """Scripted responses in the Messages API shape; records what it was sent."""

    def __init__(self, turns):
        self.turns = list(turns)
        self.calls = []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.calls.append({**kw, "messages": [dict(m) for m in kw["messages"]]})
        blocks, stop = self.turns.pop(0)
        return SimpleNamespace(
            content=[SimpleNamespace(model_dump=lambda b=b: b) for b in blocks], stop_reason=stop
        )


def _cfg():
    return AgentConfig(provider="anthropic", model="fake", configured=True)


def _events(agent, conv, text):
    out = []

    async def go():
        async for ev in agent.turn(conv, text):
            out.append(ev)

    anyio.run(go)
    return out


def test_config_from_env():
    c = agent_config({})
    assert not c.configured and "PLENUM_LLM_MODEL" in c.reason
    c = agent_config({"PLENUM_LLM_MODEL": "m", "ANTHROPIC_API_KEY": "k"})
    assert c.configured and c.provider == "anthropic"
    c = agent_config(
        {
            "PLENUM_LLM_PROVIDER": "bedrock",
            "PLENUM_LLM_MODEL": "us.anthropic.claude-x",
            "PLENUM_LLM_BASE_URL": "https://gateway.example/awsai",
            "AWS_ACCESS_KEY_ID": "a",
            "AWS_SECRET_ACCESS_KEY": "b",
        }
    )
    assert c.configured and c.region == "us-west-2" and c.base_url.endswith("awsai")
    assert "AWS" in agent_config({"PLENUM_LLM_PROVIDER": "bedrock", "PLENUM_LLM_MODEL": "m"}).reason
    assert "secret" not in json.dumps(c.public()).lower()


def test_tools_come_from_the_mcp_server(db):
    agent = Agent(server=build_server(TEST_URL), client=FakeModel([]), cfg=_cfg())
    tools = anyio.run(agent.tools)
    names = {t["name"] for t in tools}
    assert {"inspect_source", "propose_mapping", "decide", "completeness"} <= names
    assert all("input_schema" in t and "description" in t for t in tools)


def test_turn_runs_tools_and_streams_events(db):
    model = FakeModel(
        [
            (
                [
                    {"type": "text", "text": "Looking at the file."},
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "inspect_source",
                        "input": {"file": ROOMS},
                    },
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "15 rows, header at row 3."}], "end_turn"),
        ]
    )
    agent = Agent(server=build_server(TEST_URL), client=model, cfg=_cfg())
    conv = Conversation(id="c1")
    ev = _events(agent, conv, "inspect rooms.csv")
    kinds = [e["type"] for e in ev]
    assert kinds == ["text", "tool_use", "tool_result", "text", "done"]
    assert ev[2]["ok"] and '"skip_rows": 2' in ev[2]["preview"]
    # the tool result went back to the model as a tool_result block
    assert model.calls[1]["messages"][-1]["content"][0]["type"] == "tool_result"
    assert model.calls[0]["system"].startswith(
        "Plenum GDF — the Grounded Data Foundation for Buildings"
    )
    assert len(conv.messages) == 4


def test_commit_is_refused_and_errors_are_returned(db):
    model = FakeModel(
        [
            (
                [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "load_locations",
                        "input": {"file": ROOMS, "commit": True},
                    },
                    {
                        "type": "tool_use",
                        "id": "t2",
                        "name": "completeness",
                        "input": {"site": "NOPE"},
                    },
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "ok"}], "end_turn"),
        ]
    )
    agent = Agent(server=build_server(TEST_URL), client=model, cfg=_cfg())
    ev = _events(agent, Conversation(id="c2"), "load it")
    results = [e for e in ev if e["type"] == "tool_result"]
    assert not results[0]["ok"] and "not said go" in results[0]["preview"]
    assert not results[1]["ok"] and "NOPE" in results[1]["preview"]
    with db.cursor() as cur:
        cur.execute("select count(*) from entity")
        assert cur.fetchone()[0] == 0


def test_chat_route_streams_sse(db):
    model = FakeModel([([{"type": "text", "text": "hello"}], "end_turn")])
    agent = Agent(server=build_server(TEST_URL), client=model, cfg=_cfg())
    c = signed_in(build_app(TEST_URL, agent=agent))
    assert c.get("/api/agent/config").json()["configured"] is True
    r = c.post("/api/agent/chat", json={"message": "hi"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    assert events[0]["type"] == "conversation" and events[1] == {"type": "text", "text": "hello"}
    assert events[-1]["type"] == "done"


def test_chat_route_unconfigured(db, monkeypatch):
    for k in ("PLENUM_LLM_MODEL", "ANTHROPIC_API_KEY", "PLENUM_LLM_PROVIDER"):
        monkeypatch.delenv(k, raising=False)
    c = signed_in(build_app(TEST_URL))
    assert c.get("/api/agent/config").json()["configured"] is False
    r = c.post("/api/agent/chat", json={"message": "hi"})
    assert r.status_code == 400 and "PLENUM_LLM_MODEL" in r.json()["detail"]


def test_recommend_roles_with_fake_model(db):
    from plenum.agent import recommend_roles

    class M:
        def __init__(self):
            self.messages = SimpleNamespace(create=self.create)
            self.prompt = None

        def create(self, **kw):
            self.prompt = kw["messages"][0]["content"]
            text = (
                "Here you go:\n"
                '[{"column": "Division Name", "role": "attribute", "reason": "department names"},'
                ' {"column": "Prorate", "role": "ignore", "reason": "always NONE"},'
                ' {"column": "Bogus", "role": "nope", "reason": "x"},'
                ' {"column": "Odd", "role": "made_up", "reason": "unknown"}]'
            )
            return SimpleNamespace(content=[SimpleNamespace(text=text)])

    m = M()
    cols = [
        {
            "name": "Division Name",
            "type": "text",
            "distinct": 2,
            "non_empty": 12,
            "samples": ["Medical Center"],
        },
        {"name": "Prorate", "type": "text", "distinct": 1, "non_empty": 15, "samples": ["NONE"]},
        {"name": "Odd", "type": "text", "distinct": 3, "non_empty": 3, "samples": ["a", "b"]},
    ]
    roles = ["attribute", "ignore", "room_type"]
    r = recommend_roles("rooms.csv", cols, roles, cfg=_cfg(), client=m)
    assert "Division Name" in m.prompt and "Medical Center" in m.prompt
    assert [x["column"] for x in r["recommendations"]] == ["Division Name", "Prorate", "Odd"]
    assert r["recommendations"][1]["role"] == "ignore"
    assert r["recommendations"][2]["role"] == "attribute"  # an unknown role is clamped
    assert recommend_roles("f", [], roles, cfg=_cfg(), client=m)["recommendations"] == []
    unconf = AgentConfig(
        provider="anthropic", model="", configured=False, reason="set PLENUM_LLM_MODEL"
    )
    assert "PLENUM_LLM_MODEL" in recommend_roles("f", cols, roles, cfg=unconf)["error"]


def test_chat_context_prefixes_the_message(db):
    model = FakeModel([([{"type": "text", "text": "ok"}], "end_turn")])
    agent = Agent(server=build_server(TEST_URL), client=model, cfg=_cfg())
    c = signed_in(build_app(TEST_URL, agent=agent))
    c.post(
        "/api/agent/chat",
        json={"message": "what is this?", "context": {"page": "/onboard", "file": "/x/rooms.csv"}},
    )
    sent = model.calls[0]["messages"][0]["content"]
    assert sent.startswith("[The operator is looking at — page: /onboard, file: /x/rooms.csv]")
    assert sent.endswith("what is this?")


def test_edit_commit_is_refused_but_dry_run_runs(db):
    model = FakeModel(
        [
            (
                [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "create_location",
                        "input": {"name": "Harbor Campus", "commit": True},
                    },
                    {
                        "type": "tool_use",
                        "id": "t2",
                        "name": "create_location",
                        "input": {"name": "Harbor Campus"},
                    },
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "ok"}], "end_turn"),
        ]
    )
    agent = Agent(server=build_server(TEST_URL), client=model, cfg=_cfg())
    ev = _events(agent, Conversation(id="c3"), "add a site")
    results = [e for e in ev if e["type"] == "tool_result"]
    assert not results[0]["ok"] and "not said go" in results[0]["preview"]
    assert results[1]["ok"] and '"committed": false' in results[1]["preview"]
    with db.cursor() as cur:
        cur.execute("select count(*) from entity where name = 'Harbor Campus'")
        assert cur.fetchone()[0] == 0


def test_go_allows_commit_for_one_turn(db):
    """The operator's go (allow_commit on the chat body) lets a commit through
    for that turn only; dropped files are prefixed into the message."""
    sample = str(EX / "bacnet-device-table-sample.csv")
    model = FakeModel(
        [
            (
                [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "import_devices",
                        "input": {"node": "n1", "file": sample, "prefix": "c/b", "commit": True},
                    }
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "built"}], "end_turn"),
            (
                [
                    {
                        "type": "tool_use",
                        "id": "t2",
                        "name": "set_connection",
                        "input": {"connection": "VAV_201", "group": "X", "commit": True},
                    }
                ],
                "tool_use",
            ),
            ([{"type": "text", "text": "refused"}], "end_turn"),
        ]
    )
    from plenum import ops

    ops.register_node(db, "n1", commit=True)
    agent = Agent(server=build_server(TEST_URL), client=model, cfg=_cfg())
    c = signed_in(build_app(TEST_URL, agent=agent))
    r = c.post(
        "/api/agent/chat",
        json={"message": "go", "allow_commit": True, "files": [sample]},
    )
    body = r.text
    assert '"ok": true' in body and "import_devices" in body
    assert model.calls[0]["messages"][0]["content"].startswith(f"[file: {sample}]")
    assert len(ops.connections(db, "n1").connections) == 7
    # next turn, no go: refused
    r = c.post("/api/agent/chat", json={"message": "rename it", "allow_commit": False})
    assert "not said go" in r.text
    assert {x.label: x.group for x in ops.connections(db, "n1").connections}[
        "VAV_201"
    ] == "TerminalUnits"


def test_inspect_device_list_tool(db):
    import asyncio

    from plenum.connectors.device_list import inspect_device_list

    r = inspect_device_list(EX / "bacnet-device-table-sample.csv")
    assert r["layout"] == "device-table" and r["count"] == 7
    assert r["devices"][0]["name"] == "AH_1" and r["networks"][0]["network"] == 2010
    generic = EX.parent / "tests" / "_generic.csv"
    generic.write_text("Name,IP,Device ID\nVAV1,192.0.2.5,device:12\n")
    try:
        g = inspect_device_list(generic)
        assert g["layout"] == "generic" and g["devices"][0]["device_instance"] == 12
        assert g["devices"][0]["address"] == "bacnet://192.0.2.5/12"
    finally:
        generic.unlink()
    server = build_server(TEST_URL)
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert {
        "inspect_device_list",
        "import_devices",
        "add_connection",
        "set_connection",
        "tuning_profiles",
        "device_list_template",
        "learn_devices",
    } <= names


# --- 0.11.2: the go rule and the uploads folder ---------------------------------


def test_go_rule_covers_every_tool_that_can_commit(db):
    """The rule is read from the tools: any tool with a `commit` option is
    refused without the operator's go. A list kept by hand missed thirteen
    (add_equipment, relate, set_historian_id, …); this fails if one ever
    slips through again."""
    from plenum.agent import commit_tools

    agent = Agent(server=build_server(TEST_URL), client=FakeModel([]), cfg=_cfg())
    tools = anyio.run(agent.tools)
    names = commit_tools(tools)
    assert {"add_equipment", "relate", "unrelate", "set_historian_id", "bind_points"} <= names
    assert {"set_meter", "meter_link", "add_collection", "load_locations"} <= names
    assert "tree" not in names and "brick_classes" not in names

    async def go():
        for name in sorted(names):
            text, is_error = await agent.run_tool(name, {"commit": True})
            assert is_error and "not said go" in text, name

    anyio.run(go)
    assert db.execute("select count(*) from entity where kind = 'equipment'").fetchone()[0] == 0


def test_panel_agent_reads_only_the_uploads_folder(db, tmp_path):
    """With a file root (the panel's agent), a path argument outside it is
    refused before the tool runs; a file inside it is read; a saved mapping's
    name is not a path."""
    from plenum.agent import PATH_ARGS, confine

    root = tmp_path / "uploads"
    root.mkdir()
    inside = root / "rooms.csv"
    inside.write_text(Path(ROOMS).read_text(encoding="utf-8"), encoding="utf-8")
    secret = tmp_path / "plenum.env"
    secret.write_text("NOT_A_REAL_SETTING=marker-value\n", encoding="utf-8")
    (root / "link.csv").symlink_to(secret)

    agent = Agent(server=build_server(TEST_URL), client=FakeModel([]), cfg=_cfg(), file_root=root)

    async def go():
        for bad in (str(secret), "../plenum.env", "/etc/passwd", "link.csv"):
            text, is_error = await agent.run_tool("inspect_source", {"file": bad})
            assert is_error and "uploads folder" in text, bad
            assert "marker-value" not in text
        text, is_error = await agent.run_tool("export_brick", {"out": str(tmp_path / "o.ttl")})
        assert is_error and "uploads folder" in text
        for good in (str(inside), "rooms.csv"):
            text, is_error = await agent.run_tool("inspect_source", {"file": good})
            assert not is_error and '"skip_rows": 2' in text, good

    anyio.run(go)
    assert not (tmp_path / "o.ttl").exists()
    args = {"file": "rooms.csv", "mapping": "archibus-rooms"}
    assert confine(args, root) is None
    assert args == {"file": str(inside.resolve()), "mapping": "archibus-rooms"}
    assert "uploads folder" in confine({"mapping": "../m.toml"}, root)
    # every argument that names a file is one the rule knows
    for t in anyio.run(agent.tools):
        for arg in t["input_schema"].get("properties", {}):
            if any(w in arg for w in ("file", "path", "dir", "folder")) or arg == "out":
                # device_path is a device's name; direction (0.45.0) a loop join's way
                assert arg in PATH_ARGS or arg in ("device_path", "direction"), (t["name"], arg)


def test_the_panel_builds_its_agent_on_the_uploads_folder(db, monkeypatch, tmp_path):
    import plenum.web as web

    made = {}

    class Recorder:
        def __init__(self, **kw):
            made.update(kw)
            self.cfg = kw["cfg"]

        async def turn(self, conv, text, allow_commit=False):
            yield {"type": "done", "stop": "end_turn"}

    monkeypatch.setenv("PLENUM_UPLOAD_DIR", str(tmp_path))
    monkeypatch.setattr(web, "Agent", Recorder)
    monkeypatch.setattr(web, "agent_config", _cfg)
    c = signed_in(build_app(TEST_URL))
    assert c.post("/api/agent/chat", json={"message": "hi"}).status_code == 200
    assert made["file_root"] == tmp_path
