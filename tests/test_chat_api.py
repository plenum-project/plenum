"""A model reached over the chat-completions API (0.38.0, chat_api.py).

No provider is called: `StandIn` answers in that API's shape from a script,
so these run anywhere, with no key."""

import json
import re

import anyio
import httpx
import pytest

from plenum import settings
from plenum.agent import (
    CHAT_MAX_TOOLS,
    CHAT_PROVIDERS,
    FIND_TOOL,
    FIRST_TOOLS,
    PROVIDERS,
    USE_TOOL,
    Agent,
    AgentConfig,
    Conversation,
    agent_config,
    commit_tools,
    make_client,
    provider_choices,
    recommend_roles,
    test_connection,
)
from plenum.chat_api import (
    ChatClient,
    ProviderError,
    from_chat_reply,
    to_chat_messages,
    to_chat_tools,
)
from plenum.mcp_server import build_server
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in

test_connection.__test__ = False  # a function of Plenum's, not a test


def say(text=None, calls=None, finish=None, **extra):
    """One answer in the API's shape. `calls` is [(id, name, arguments)]."""
    msg = {"role": "assistant", "content": text}
    if calls:
        msg["tool_calls"] = [
            {
                "id": i,
                "type": "function",
                "function": {"name": n, "arguments": a if isinstance(a, str) else json.dumps(a)},
            }
            for i, n, a in calls
        ]
    finish = finish or ("tool_calls" if calls else "stop")
    return {"choices": [{"index": 0, "message": msg, "finish_reason": finish}], **extra}


class StandIn:
    """Answers POST …/chat/completions from a script; keeps what it was sent."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.requests = []
        self.transport = httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(
            {
                "url": str(request.url),
                "auth": request.headers.get("authorization"),
                "body": json.loads(request.content),
            }
        )
        answer = self.answers.pop(0)
        if isinstance(answer, tuple):
            status, body = answer
            if isinstance(body, str):
                return httpx.Response(status, text=body)
            return httpx.Response(status, json=body)
        if isinstance(answer, Exception):
            raise answer
        return httpx.Response(200, json=answer)

    def client(self, key="k-test"):
        return ChatClient("https://models.example/v1/", key, transport=self.transport)


def _cfg(**kw):
    return AgentConfig(
        provider="compatible",
        model="m1",
        base_url="https://models.example/v1",
        configured=True,
        max_tools=CHAT_MAX_TOOLS,
        **kw,
    )


def _events(agent, conv, text, **kw):
    out = []

    async def go():
        async for ev in agent.turn(conv, text, **kw):
            out.append(ev)

    anyio.run(go)
    return out


# --- settings ----------------------------------------------------------------------


def test_each_provider_is_configured_from_the_environment():
    for name, (_label, url) in CHAT_PROVIDERS.items():
        if name == "compatible":
            continue
        env = {"PLENUM_LLM_PROVIDER": name, "PLENUM_LLM_MODEL": "m"}
        c = agent_config(env)
        assert not c.configured and c.reason == "set PLENUM_LLM_API_KEY", name
        c = agent_config({**env, "PLENUM_LLM_API_KEY": "k"})
        assert c.configured and c.chat and c.base_url == url, name
        assert c.max_tools == CHAT_MAX_TOOLS
        assert url.startswith("https://") and not url.endswith("/")
    # a gateway in front of a named provider
    c = agent_config(
        {
            "PLENUM_LLM_PROVIDER": "OpenAI",
            "PLENUM_LLM_MODEL": "m",
            "PLENUM_LLM_API_KEY": "k",
            "PLENUM_LLM_BASE_URL": "https://gateway.example/v1",
        }
    )
    assert c.configured and c.provider == "openai" and c.base_url == "https://gateway.example/v1"
    assert "k" not in json.dumps(c.public()).replace("chat", "")


def test_other_or_local_needs_an_address_and_no_key():
    env = {"PLENUM_LLM_PROVIDER": "compatible", "PLENUM_LLM_MODEL": "m"}
    assert agent_config(env).reason == "set PLENUM_LLM_BASE_URL"
    assert "http://" in agent_config({**env, "PLENUM_LLM_BASE_URL": "localhost:11434"}).reason
    c = agent_config({**env, "PLENUM_LLM_BASE_URL": "http://localhost:11434/v1"})
    assert c.configured and c.chat


def test_the_first_two_providers_are_as_they_were():
    c = agent_config({"PLENUM_LLM_MODEL": "m", "ANTHROPIC_API_KEY": "k"})
    assert c.configured and c.provider == "anthropic" and not c.chat
    assert c.max_tools is None and c.base_url is None
    # a key for the other kind of provider does not configure this one
    assert not agent_config({"PLENUM_LLM_MODEL": "m", "PLENUM_LLM_API_KEY": "k"}).configured
    bad = agent_config({"PLENUM_LLM_PROVIDER": "nope", "PLENUM_LLM_MODEL": "m"})
    assert not bad.configured and all(p in bad.reason for p in PROVIDERS)


def test_tool_limit_setting():
    env = {"PLENUM_LLM_PROVIDER": "xai", "PLENUM_LLM_MODEL": "m", "PLENUM_LLM_API_KEY": "k"}
    assert agent_config({**env, "PLENUM_LLM_MAX_TOOLS": "30"}).max_tools == 30
    for bad in ("0", "3", "many", "-5"):
        c = agent_config({**env, "PLENUM_LLM_MAX_TOOLS": bad})
        assert not c.configured and "PLENUM_LLM_MAX_TOOLS" in c.reason, bad
    # it holds for the first two providers as well, when someone sets it
    c = agent_config(
        {"PLENUM_LLM_MODEL": "m", "ANTHROPIC_API_KEY": "k", "PLENUM_LLM_MAX_TOOLS": "40"}
    )
    assert c.configured and c.max_tools == 40


def test_provider_choices_are_named_and_in_order():
    choices = provider_choices()
    assert [c["value"] for c in choices][-1] == "compatible"
    assert {c["value"] for c in choices} == set(PROVIDERS)
    labels = [c["label"] for c in choices[:-1]]
    assert labels == sorted(labels, key=str.lower)
    assert {"OpenAI", "Google Gemini", "xAI Grok"} <= set(labels)
    assert all(c["base_url"] for c in choices if c["chat"] and c["value"] != "compatible")


def test_make_client_picks_the_api(monkeypatch):
    c = agent_config(
        {"PLENUM_LLM_PROVIDER": "mistral", "PLENUM_LLM_MODEL": "m", "PLENUM_LLM_API_KEY": "k"}
    )
    client = make_client(c, {"PLENUM_LLM_API_KEY": "k"})
    assert isinstance(client, ChatClient) and client.host == "api.mistral.ai"
    c = agent_config({"PLENUM_LLM_MODEL": "m", "ANTHROPIC_API_KEY": "k"})
    assert not isinstance(make_client(c, {"ANTHROPIC_API_KEY": "k"}), ChatClient)


def test_settings_route_lists_providers_and_keeps_the_key(db, tmp_path, monkeypatch):
    monkeypatch.setenv(settings.SECRETS_FILE_VAR, str(tmp_path / "secrets.env"))
    for k, _ in settings.AGENT_FIELDS:
        monkeypatch.delenv(k, raising=False)
    client = signed_in(build_app(TEST_URL))
    r = client.get("/api/settings/agent").json()
    assert [p["value"] for p in r["providers"]] == [p["value"] for p in provider_choices()]
    assert {"PLENUM_LLM_API_KEY", "PLENUM_LLM_MAX_TOOLS"} <= {f["key"] for f in r["fields"]}
    r = client.put(
        "/api/settings/agent",
        json={
            "PLENUM_LLM_PROVIDER": "gemini",
            "PLENUM_LLM_MODEL": "some-model",
            "PLENUM_LLM_API_KEY": "s3cr3t-key",  # pragma: allowlist secret
        },
    )
    assert r.status_code == 200, r.text
    assert "s3cr3t-key" not in r.text
    body = r.json()
    assert body["config"]["configured"] and body["config"]["provider"] == "gemini"
    assert body["config"]["base_url"].startswith("https://generativelanguage.googleapis.com/")
    key = next(f for f in body["fields"] if f["key"] == "PLENUM_LLM_API_KEY")
    assert key["secret"] and key["value"] is None and key["length"] == 10


# --- the translation ---------------------------------------------------------------


def test_the_conversation_goes_out_in_the_api_shape():
    tools = [{"name": "tree", "description": "The tree", "input_schema": {"type": "object"}}]
    assert to_chat_tools(tools) == [
        {
            "type": "function",
            "function": {
                "name": "tree",
                "description": "The tree",
                "parameters": {"type": "object"},
            },
        }
    ]
    out = to_chat_messages(
        "be brief",
        [
            {"role": "user", "content": "what is here?"},
            {
                "role": "assistant",
                "content": [
                    {"type": "text", "text": "Looking."},
                    {"type": "tool_use", "id": "c1", "name": "tree", "input": {"depth": 2}},
                    {"type": "tool_use", "id": "c2", "name": "points", "input": {}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "c1",
                        "content": "{}",
                        "is_error": False,
                    },
                    {
                        "type": "tool_result",
                        "tool_use_id": "c2",
                        "content": "no such building",
                        "is_error": True,
                    },
                ],
            },
        ],
    )
    assert [m["role"] for m in out] == ["system", "user", "assistant", "tool", "tool"]
    assert out[2]["content"] == "Looking."
    assert out[2]["tool_calls"][0] == {
        "id": "c1",
        "type": "function",
        "function": {"name": "tree", "arguments": '{"depth": 2}'},
    }
    assert out[3] == {"role": "tool", "tool_call_id": "c1", "content": "{}"}
    # this API has no flag for a failed tool
    assert out[4]["content"] == "ERROR: no such building"
    # an assistant turn that only calls tools has no text
    only = to_chat_messages(
        None,
        [
            {
                "role": "assistant",
                "content": [{"type": "tool_use", "id": "c", "name": "t", "input": {}}],
            }
        ],
    )
    assert only[0]["content"] is None and len(only) == 1


def test_an_answer_comes_back_in_the_agents_shape():
    r = from_chat_reply(say("Here.", [("c1", "tree", {"depth": 1})]))
    assert r.stop_reason == "tool_use"
    text, call = (b.model_dump() for b in r.content)
    assert text == {"type": "text", "text": "Here."}
    assert (call["id"], call["name"], call["input"]) == ("c1", "tree", {"depth": 1})
    assert from_chat_reply(say("Done.")).stop_reason == "end_turn"
    assert from_chat_reply(say("Cut", finish="length")).stop_reason == "max_tokens"
    # servers differ: "stop" with tool calls, no id, the arguments as an object
    loose = {
        "choices": [
            {
                "finish_reason": "stop",
                "message": {
                    "content": [{"type": "text", "text": "a"}, {"type": "text", "text": "b"}],
                    "tool_calls": [{"function": {"name": "tree", "arguments": {"depth": 3}}}],
                },
            }
        ]
    }
    r = from_chat_reply(loose)
    assert r.stop_reason == "tool_use" and r.content[0].text == "ab"
    call = r.content[1].model_dump()
    assert call["id"] and call["input"] == {"depth": 3}
    # "tool_calls" with none to run is an end, not a loop
    assert from_chat_reply(say("x", finish="tool_calls")).stop_reason == "end_turn"
    with pytest.raises(ProviderError):
        from_chat_reply({"choices": []})


def test_arguments_that_are_not_json_are_kept_as_a_mistake():
    r = from_chat_reply(say(None, [("c1", "tree", '{"depth": '), ("c2", "tree", "[1]")]))
    a, b = (x.model_dump() for x in r.content)
    assert a["input"] == {} and a["invalid"] == '{"depth": '
    assert b["input"] == {} and b["invalid"] == "[1]"
    # sent back as an empty object: a server may refuse to read its own mistake
    out = to_chat_messages(None, [{"role": "assistant", "content": [a]}])
    assert out[0]["tool_calls"][0]["function"]["arguments"] == "{}"


def test_what_a_provider_adds_to_a_tool_call_is_sent_back():
    """Some providers put a field of their own on a tool call and refuse the
    next request when it is missing."""
    data = say(None, [("c1", "tree", {})])
    data["choices"][0]["message"]["tool_calls"][0]["extra_content"] = {"vendor": {"sig": "abc"}}
    block = from_chat_reply(data).content[0].model_dump()
    out = to_chat_messages(None, [{"role": "assistant", "content": [block]}])
    call = out[0]["tool_calls"][0]
    assert call["extra_content"] == {"vendor": {"sig": "abc"}}
    assert call["id"] == "c1" and call["function"]["name"] == "tree"
    json.dumps(block)  # the conversation is kept as plain data


# --- the call ----------------------------------------------------------------------


def test_the_request_carries_the_key_and_no_output_limit():
    s = StandIn([say("ready"), say("ready")])
    r = s.client().messages.create(
        model="m1", max_tokens=20, system="sys", messages=[{"role": "user", "content": "hi"}]
    )
    assert r.content[0].text == "ready"
    req = s.requests[0]
    assert req["url"] == "https://models.example/v1/chat/completions"
    assert req["auth"] == "Bearer k-test"
    assert set(req["body"]) == {"model", "messages"}  # no limit, and no tools when none given
    s.client(key=None).messages.create(model="m1", messages=[{"role": "user", "content": "hi"}])
    assert s.requests[1]["auth"] is None  # a model on your own machine asks for none


@pytest.mark.parametrize(
    "answer, with_tools, words",
    [
        (
            (401, {"error": {"message": "Incorrect API key"}}),
            False,
            ["refused the API key", "Incorrect"],
        ),
        ((404, {"error": {"message": "model x not found"}}), False, ["no such model", "not found"]),
        ((429, {"error": "quota"}), False, ["limiting requests", "quota"]),
        (
            (400, {"error": {"message": "m1 does not support tools"}}),
            True,
            ["cannot use tools", "does not support tools"],
        ),
        (
            (400, [{"error": {"message": "bad tool schema"}}]),
            True,
            ["did not accept the agent's tools"],
        ),
        (
            (400, {"error": {"message": "context length exceeded"}}),
            True,
            ["larger than this model"],
        ),
        ((503, "upstream down"), False, ["failed while answering", "upstream down"]),
        ((200, "<html>Welcome</html>"), False, ["not this API", "Base URL"]),
        ((200, {"error": {"message": "overloaded"}}), False, ["overloaded"]),
        (httpx.ConnectError("refused"), False, ["Could not reach models.example"]),
        (httpx.ReadTimeout("slow"), False, ["did not answer in time"]),
    ],
)
def test_a_failure_is_said_in_plain_words(answer, with_tools, words):
    s = StandIn([answer])
    tools = [{"name": "t", "description": "", "input_schema": {"type": "object"}}]
    with pytest.raises(ProviderError) as err:
        s.client().messages.create(
            model="m1",
            messages=[{"role": "user", "content": "hi"}],
            tools=tools if with_tools else None,
        )
    for w in words:
        assert w in str(err.value), str(err.value)
    assert "k-test" not in str(err.value)


def test_connection_test_sends_a_tool_and_reads_either_answer():
    cfg = _cfg()
    s = StandIn([say("ready")])
    assert test_connection_with(cfg, s) == {"ok": True, "model": "m1", "reply": "ready"}
    assert [t["function"]["name"] for t in s.requests[0]["body"]["tools"]] == ["say_ready"]
    # a model that answers by calling the tool is connected too
    s = StandIn([say(None, [("c1", "say_ready", {})])])
    assert test_connection_with(cfg, s)["reply"] == "ready"
    # one that cannot use tools is told so here, not later in the panel
    s = StandIn([(400, {"error": {"message": "m1 does not support tools"}})])
    r = test_connection_with(cfg, s)
    assert not r["ok"] and r["error"].startswith("This model cannot use tools")


def test_connection_with(cfg, stand_in):
    import plenum.agent as agent_module

    real = agent_module.make_client
    agent_module.make_client = lambda cfg, env=None: stand_in.client()
    try:
        return test_connection(cfg, {})
    finally:
        agent_module.make_client = real


test_connection_with.__test__ = False


def test_recommendations_work_over_this_api():
    s = StandIn([say('[{"column": "BL", "role": "building_code", "reason": "codes"}]')])
    r = recommend_roles(
        "rooms.csv",
        [{"name": "BL", "type": "text", "distinct": 3, "non_empty": 9, "samples": ["A"]}],
        ["building_code", "attribute"],
        cfg=_cfg(),
        client=s.client(),
    )
    assert r["recommendations"] == [{"column": "BL", "role": "building_code", "reason": "codes"}]
    assert s.requests[0]["body"]["messages"][0]["role"] == "system"
    s = StandIn([(401, {"error": {"message": "bad key"}})])
    r = recommend_roles("f.csv", [{"name": "BL"}], ["attribute"], cfg=_cfg(), client=s.client())
    assert r["error"].startswith("models.example refused the API key")


# --- the loop, and the tools that do not fit -----------------------------------------


def test_a_turn_runs_tools_over_this_api(db):
    s = StandIn([say("Looking.", [("c1", "status", {})]), say("Nothing is loaded yet.")])
    agent = Agent(server=build_server(TEST_URL), client=s.client(), cfg=_cfg())
    conv = Conversation(id="c")
    evs = _events(agent, conv, "what is loaded?")
    assert [e["type"] for e in evs] == ["text", "tool_use", "tool_result", "text", "done"]
    assert evs[1]["name"] == "status" and evs[2]["ok"]
    assert evs[-1] == {"type": "done", "stop": "end_turn"}
    first, second = (r["body"] for r in s.requests)
    assert first["model"] == "m1" and first["messages"][0]["role"] == "system"
    assert [m["role"] for m in second["messages"]] == ["system", "user", "assistant", "tool"]
    assert second["messages"][3]["tool_call_id"] == "c1"
    json.dumps(conv.messages)  # kept as plain data, whichever API answered
    # the next turn sends the whole conversation again
    s.answers.append(say("Still nothing."))
    _events(agent, conv, "and now?")
    assert [m["role"] for m in s.requests[2]["body"]["messages"]][-2:] == ["assistant", "user"]


def test_tools_fit_the_limit_and_the_rest_are_reachable(db):
    server = build_server(TEST_URL)
    agent = Agent(server=server, client=StandIn([]).client(), cfg=_cfg())
    tools = anyio.run(agent.tools)
    offered = anyio.run(agent.offered_tools)
    names = [t["name"] for t in offered]
    assert len(tools) > CHAT_MAX_TOOLS, "all tools fit now: the general tools are not exercised"
    assert len(offered) == CHAT_MAX_TOOLS and len(set(names)) == len(names)
    assert names[-2:] == [FIND_TOOL, USE_TOOL]
    all_names = {t["name"] for t in tools}
    assert not {FIND_TOOL, USE_TOOL} & all_names, "a real tool took a general tool's name"
    assert set(FIRST_TOOLS) <= all_names, "FIRST_TOOLS names a tool that is gone"
    assert names[: len(FIRST_TOOLS)] == list(FIRST_TOOLS)
    # every tool that only reads is sent by name; what is left out changes something
    writes = commit_tools(tools)
    left_out = all_names - set(names)
    assert left_out and left_out <= writes
    # each one left out is named where the model will read it
    find_desc = offered[-2]["description"]
    assert all(n in find_desc for n in left_out)
    # the names every provider of this API accepts
    assert all(re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", n) for n in all_names | {FIND_TOOL, USE_TOOL})
    # what goes out is the API's shape, for every tool
    sent = to_chat_tools(offered)
    assert all(t["function"]["parameters"].get("type") == "object" for t in sent)

    # the first two providers are sent every tool, as before
    plain = Agent(
        server=server,
        client=StandIn([]).client(),
        cfg=AgentConfig(provider="anthropic", model="m", configured=True),
    )
    assert anyio.run(plain.offered_tools) == tools
    # a small limit, for a small model
    small = Agent(server=server, client=StandIn([]).client(), cfg=_cfg())
    small.cfg.max_tools = len(FIRST_TOOLS) + 2
    few = [t["name"] for t in anyio.run(small.offered_tools)]
    assert few == [*FIRST_TOOLS, FIND_TOOL, USE_TOOL]


def test_a_tool_left_out_is_found_and_used_under_the_same_rules(db):
    server = build_server(TEST_URL)
    add = {"name": "add_equipment", "arguments": {"name": "AHU-9", "commit": True}}
    s = StandIn(
        [
            say(None, [("c1", FIND_TOOL, {"query": "add_equipment"})]),
            say(None, [("c2", USE_TOOL, add)]),
            say("It needs your go."),
        ]
    )
    agent = Agent(server=server, client=s.client(), cfg=_cfg())
    assert "add_equipment" not in {t["name"] for t in anyio.run(agent.offered_tools)}
    evs = _events(agent, Conversation(id="c"), "add an air handler")
    uses = [e for e in evs if e["type"] == "tool_use"]
    results = [e for e in evs if e["type"] == "tool_result"]
    # found: the answer holds how the tool is called
    found = json.loads(s.requests[1]["body"]["messages"][-1]["content"])
    assert found["found"][0]["name"] == "add_equipment"
    assert "commit" in found["found"][0]["input_schema"]["properties"]
    # used: shown as the tool it is, and refused without the operator's go
    assert uses[1] == {"type": "tool_use", "name": "add_equipment", "input": add["arguments"]}
    assert not results[1]["ok"] and "not said go" in results[1]["preview"]
    assert s.requests[2]["body"]["messages"][-1]["content"].startswith("ERROR: refused")
    assert db.execute("select count(*) from entity where kind = 'equipment'").fetchone()[0] == 0


def test_every_tool_that_commits_is_refused_through_use_tool(db):
    agent = Agent(server=build_server(TEST_URL), client=StandIn([]).client(), cfg=_cfg())
    names = sorted(commit_tools(anyio.run(agent.tools)))
    calls = [
        (f"c{i}", USE_TOOL, {"name": n, "arguments": {"commit": True}}) for i, n in enumerate(names)
    ]
    s = StandIn([say(None, calls), say("done")])
    agent.client = s.client()
    evs = _events(agent, Conversation(id="c"), "do everything")
    results = [e for e in evs if e["type"] == "tool_result"]
    assert [r["name"] for r in results] == names
    assert all(not r["ok"] and "not said go" in r["preview"] for r in results)


def test_mistakes_a_model_makes_are_handed_back_not_raised(db):
    s = StandIn(
        [
            say(
                None,
                [
                    ("c1", "tree", '{"depth": '),  # arguments cut short
                    ("c2", USE_TOOL, {"arguments": {}}),  # no tool named
                    ("c3", "no_such_tool", {}),  # a name it made up
                    ("c4", USE_TOOL, {"name": "no_such_tool"}),
                    ("c5", FIND_TOOL, {"query": "zzzz qqqq"}),
                ],
            ),
            say("Sorry."),
        ]
    )
    agent = Agent(server=build_server(TEST_URL), client=s.client(), cfg=_cfg())
    evs = _events(agent, Conversation(id="c"), "go on")
    results = [e for e in evs if e["type"] == "tool_result"]
    assert [r["ok"] for r in results] == [False, False, False, False, True]
    assert "not valid JSON" in results[0]["preview"]
    assert "needs the name of a tool" in results[1]["preview"]
    assert json.loads(results[4]["preview"])["found"] == []
    assert evs[-1] == {"type": "done", "stop": "end_turn"}
    sent_back = s.requests[1]["body"]["messages"]
    assert [m["tool_call_id"] for m in sent_back if m["role"] == "tool"] == [
        "c1",
        "c2",
        "c3",
        "c4",
        "c5",
    ]


def test_chat_route_reports_a_provider_failure_in_plain_words(db, monkeypatch):
    s = StandIn([(401, {"error": {"message": "Incorrect API key"}})])
    agent = Agent(server=build_server(TEST_URL), client=s.client(), cfg=_cfg())
    client = signed_in(build_app(TEST_URL, agent=agent))
    r = client.post("/api/agent/chat", json={"message": "hi"})
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    assert events[-1]["type"] == "error"
    assert events[-1]["text"].startswith("models.example refused the API key")
