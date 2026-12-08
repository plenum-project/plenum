"""The in-process agent: Draft's API path (R-33).

Runs the same tools the MCP server exposes, in-process, against a model
reached through the Anthropic SDK — direct, through any base URL that
speaks the Messages API, or through a Bedrock-compatible gateway (the
`AnthropicBedrock` client with a custom `base_url`). Configuration is
environment only (`agent_config()`); no key or host enters the repository.

The loop is plain: send the conversation with the tool list, run every
tool the model asks for, append the results, repeat until the model stops.
Each step is yielded as an event so a front can stream it. Every write the
model makes still goes through proposals and dry runs (the tools enforce
that), and `commit: true` on a load is refused here unless the request
allows it — the operator commits from the screen, not through the agent.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from plenum.mcp_server import (  # noqa: F401 - PATH_ARGS is read from here too
    ACTOR_ARGUMENT,
    INSTRUCTIONS,
    PATH_ARGS,
    build_server,
    confine,
)

MAX_STEPS = 24
MAX_TOKENS = 4096


@dataclass
class AgentConfig:
    provider: str  # anthropic | bedrock
    model: str
    base_url: str | None = None
    region: str | None = None
    configured: bool = False
    reason: str = ""

    def public(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "region": self.region,
            "configured": self.configured,
            "reason": self.reason,
        }


def agent_config(env: dict[str, str] | None = None) -> AgentConfig:
    """Read the agent configuration from the environment.

    PLENUM_LLM_PROVIDER   anthropic (default) | bedrock
    PLENUM_LLM_MODEL      model id (required)
    PLENUM_LLM_BASE_URL   optional: a Messages-API host, or the Bedrock gateway
    anthropic: ANTHROPIC_API_KEY
    bedrock:   AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION (default us-west-2)
    """
    if env is None:
        from plenum.settings import effective_env

        env = effective_env()
    e = env
    provider = e.get("PLENUM_LLM_PROVIDER", "anthropic").lower()
    model = e.get("PLENUM_LLM_MODEL", "")
    cfg = AgentConfig(
        provider=provider,
        model=model,
        base_url=e.get("PLENUM_LLM_BASE_URL") or None,
        region=e.get("AWS_REGION", "us-west-2") if provider == "bedrock" else None,
    )
    if provider not in ("anthropic", "bedrock"):
        cfg.reason = f"PLENUM_LLM_PROVIDER must be anthropic or bedrock, not {provider!r}"
    elif not model:
        cfg.reason = "set PLENUM_LLM_MODEL"
    elif provider == "anthropic" and not e.get("ANTHROPIC_API_KEY"):
        cfg.reason = "set ANTHROPIC_API_KEY"
    elif provider == "bedrock" and not (
        e.get("AWS_ACCESS_KEY_ID") and e.get("AWS_SECRET_ACCESS_KEY")
    ):
        cfg.reason = "set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY"
    else:
        cfg.configured = True
    return cfg


def make_client(cfg: AgentConfig, env: dict[str, str] | None = None):
    """An Anthropic SDK client for the configured provider."""
    if env is None:
        from plenum.settings import effective_env

        env = effective_env()
    e = env
    if cfg.provider == "bedrock":
        from anthropic import AnthropicBedrock

        return AnthropicBedrock(
            aws_access_key=e.get("AWS_ACCESS_KEY_ID"),
            aws_secret_key=e.get("AWS_SECRET_ACCESS_KEY"),
            aws_session_token=e.get("AWS_SESSION_TOKEN"),
            aws_region=cfg.region,
            base_url=cfg.base_url,
        )
    from anthropic import Anthropic

    return Anthropic(api_key=e.get("ANTHROPIC_API_KEY"), base_url=cfg.base_url)


# --- the loop ----------------------------------------------------------------


@dataclass
class Conversation:
    id: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    steps: int = 0


# Arguments that name a file on the host. In the panel the agent may only
# touch what the operator dropped in, so these are held to the uploads folder
# (`Agent.file_root`). `mapping` is a saved mapping's name or a file.


def commit_tools(tools: list[dict[str, Any]]) -> set[str]:
    """The tools that can change the model: every one with a `commit` option.
    Read from the tools themselves, so a new tool is covered the day it is
    added — a list kept by hand here once missed thirteen of them."""
    return {
        t["name"] for t in tools if "commit" in (t.get("input_schema") or {}).get("properties", {})
    }


class Agent:
    def __init__(
        self,
        server: MCPServer | None = None,
        client: Any = None,
        cfg: AgentConfig | None = None,
        database_url: str | None = None,
        allow_commit: bool = False,
        file_root: Path | None = None,
    ):
        self.cfg = cfg or agent_config()
        self.file_root = file_root  # None: paths are not confined (tests, headless use)
        self.server = server or build_server(database_url)
        self.client = client
        self.allow_commit = allow_commit  # standing permission (tests, headless use)
        self._turn_allows_commit = False  # the operator's go, for one turn
        self._turn_actor: str | None = None  # who is signed in, for this turn
        self._tools: list[dict[str, Any]] | None = None

    async def tools(self) -> list[dict[str, Any]]:
        """The MCP server's tools in the Messages API's tool format."""
        if self._tools is None:
            self._tools = [
                {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
                for t in await self.server.list_tools()
            ]
        return self._tools

    async def run_tool(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """(result text, is_error). Commits are refused unless allowed; file
        arguments are held to `file_root` when one is set."""
        if (
            name in commit_tools(await self.tools())
            and args.get("commit")
            and not (self.allow_commit or self._turn_allows_commit)
        ):
            return (
                "refused: the operator has not said go on this turn. Show the dry run and "
                "ask them to say 'go' (or 'build it') to commit.",
                True,
            )
        if self._turn_actor and name in ACTOR_ARGUMENT:
            # who approved is the signed-in person, never what the model wrote
            args = {**args, ACTOR_ARGUMENT[name]: self._turn_actor}
        if self.file_root is not None:
            refusal = confine(args, self.file_root)
            if refusal:
                return refusal, True
        try:
            r = await self.server.call_tool(name, args)
        except ToolError as exc:
            return str(exc), True
        if r.structured_content is not None:
            return json.dumps(r.structured_content), bool(r.is_error)
        text = "\n".join(c.text for c in r.content if getattr(c, "type", "") == "text")
        return text, bool(r.is_error)

    async def turn(
        self,
        conv: Conversation,
        user_text: str,
        allow_commit: bool = False,
        actor: str | None = None,
    ) -> AsyncIterator[dict[str, Any]]:
        """Run one user turn to completion, yielding events:
        {"type": "text", "text"}, {"type": "tool_use", "name", "input"},
        {"type": "tool_result", "name", "ok", "preview"}, {"type": "done", "stop"}.
        `allow_commit` is the operator's go for this turn only; `actor` is who
        is signed in, recorded where a tool asks who approved."""
        if self.client is None:
            self.client = make_client(self.cfg)
        self._turn_allows_commit = allow_commit
        self._turn_actor = actor
        conv.messages.append({"role": "user", "content": user_text})
        tools = await self.tools()
        for _ in range(MAX_STEPS):
            conv.steps += 1
            resp = await anyio.to_thread.run_sync(
                lambda: self.client.messages.create(
                    model=self.cfg.model,
                    max_tokens=MAX_TOKENS,
                    system=INSTRUCTIONS,
                    tools=tools,
                    messages=conv.messages,
                )
            )
            blocks = [b.model_dump() if hasattr(b, "model_dump") else b for b in resp.content]
            conv.messages.append({"role": "assistant", "content": blocks})
            tool_uses = [b for b in blocks if b.get("type") == "tool_use"]
            for b in blocks:
                if b.get("type") == "text" and b.get("text"):
                    yield {"type": "text", "text": b["text"]}
            if resp.stop_reason != "tool_use" or not tool_uses:
                yield {"type": "done", "stop": resp.stop_reason}
                return
            results = []
            for tu in tool_uses:
                yield {"type": "tool_use", "name": tu["name"], "input": tu["input"]}
                text, is_error = await self.run_tool(tu["name"], tu["input"] or {})
                yield {
                    "type": "tool_result",
                    "name": tu["name"],
                    "ok": not is_error,
                    "preview": text[:400],
                }
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": tu["id"],
                        "content": text[:20000],
                        "is_error": is_error,
                    }
                )
            conv.messages.append({"role": "user", "content": results})
        yield {"type": "done", "stop": "max_steps"}


def test_connection(cfg: AgentConfig | None = None, env: dict[str, str] | None = None) -> dict:
    """One short model call; returns ok plus the model's reply or the error."""
    cfg = cfg or agent_config(env)
    if not cfg.configured:
        return {"ok": False, "error": cfg.reason}
    try:
        client = make_client(cfg, env)
        resp = client.messages.create(
            model=cfg.model,
            max_tokens=20,
            messages=[{"role": "user", "content": "Reply with the single word: ready"}],
        )
        text = "".join(getattr(b, "text", "") for b in resp.content).strip()
        return {"ok": True, "model": cfg.model, "reply": text[:80]}
    except Exception as exc:  # the SDK raises many types; the text is what helps
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:600]}


# --- inline recommendations ---------------------------------------------------

RECOMMEND_SYSTEM = """\
You classify columns of a building space-management export for Plenum.
Answer with JSON only: an array of objects {"column", "role", "reason"},
one per column given, in the order given. `reason` is one short clause a
facilities engineer would read beside a dropdown. Roles and what they mean:

- site_code / site_name: the campus or site a building sits on
- building_code / building_name: the building
- level: the floor
- room_code / room_name: the room's id / its human name
- room_type: the column that says what kind of room it is
- area: a floor area in ft2 or m2
- attribute: worth keeping on the record (department, cost center name,
  occupancy, an address on a building export); a value that repeats across
  every room of a building belongs on the building, so on a rooms export
  prefer ignore and say it comes with the buildings export
- ignore: bookkeeping (revision dates, comments, managers, prorate flags,
  empty columns)

Use only these role names. If you cannot tell, use "attribute" and say why.
"""


def recommend_roles(
    file: str,
    columns: list[dict[str, Any]],
    roles: list[str],
    cfg: AgentConfig | None = None,
    client: Any = None,
    env: dict[str, str] | None = None,
) -> dict[str, Any]:
    """One structured model call: a role and a reason per unclassified column.
    Returns {"recommendations": [...], "model"} or {"error"}."""
    cfg = cfg or agent_config(env)
    if not cfg.configured:
        return {"error": cfg.reason, "recommendations": []}
    if not columns:
        return {"recommendations": [], "model": cfg.model}
    client = client or make_client(cfg, env)
    desc = "\n".join(
        f"- {c['name']}: type {c.get('type')}, {c.get('distinct')} distinct, "
        f"{c.get('non_empty')} filled; samples: {', '.join(map(str, c.get('samples', [])[:5]))}"
        for c in columns
    )
    prompt = (
        f"Export file: {Path(file).name}\nAllowed roles: {', '.join(roles)}\n"
        f"Columns to classify:\n{desc}\n\nJSON array only."
    )
    try:
        resp = client.messages.create(
            model=cfg.model,
            max_tokens=1024,
            system=RECOMMEND_SYSTEM,
            messages=[{"role": "user", "content": prompt}],
        )
        text = "".join(getattr(b, "text", "") for b in resp.content).strip()
        start, end = text.find("["), text.rfind("]")
        items = json.loads(text[start : end + 1])
    except Exception as exc:
        return {"error": f"{type(exc).__name__}: {exc}"[:400], "recommendations": []}
    wanted = {c["name"] for c in columns}
    out = []
    for it in items:
        if not isinstance(it, dict) or it.get("column") not in wanted:
            continue
        role = str(it.get("role", "")).strip()
        if role not in roles:
            role = "attribute"
        out.append(
            {"column": it["column"], "role": role, "reason": str(it.get("reason", ""))[:200]}
        )
    return {"recommendations": out, "model": cfg.model}
