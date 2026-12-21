"""The in-process agent: Draft's API path (R-33).

Runs the same tools the MCP server exposes, in-process, against a model.
The model is reached one of two ways: over the Messages API (direct, through
any base URL that speaks it, or through a Bedrock-compatible gateway), or
over the chat-completions API that most other providers and locally run
models answer (`chat_api.py`, 0.38.0). `PROVIDERS` lists the choices.
Configuration is environment only (`agent_config()`); no key or host enters
the repository.

The loop is plain: send the conversation with the tool list, run every
tool the model asks for, append the results, repeat until the model stops.
Each step is yielded as an event so a front can stream it. Every write the
model makes still goes through proposals and dry runs (the tools enforce
that), and `commit: true` on a load is refused here unless the request
allows it — the operator commits from the screen, not through the agent.
"""

from __future__ import annotations

import json
import time
import uuid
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
from plenum.ops import ask as ask_ops

MAX_STEPS = 24
MAX_TOKENS = 4096

# Providers reached over the chat-completions API: the name a person knows
# each by, and its address. "compatible" is anything else that answers the
# same API, a model run on your own machine included: its address is asked
# for, and it may need no key.
CHAT_PROVIDERS: dict[str, tuple[str, str | None]] = {
    "gemini": ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai"),
    "mistral": ("Mistral", "https://api.mistral.ai/v1"),
    "openai": ("OpenAI", "https://api.openai.com/v1"),
    "xai": ("xAI Grok", "https://api.x.ai/v1"),
    "compatible": ("Other or local", None),
}
PROVIDERS: tuple[str, ...] = ("anthropic", "bedrock", *CHAT_PROVIDERS)


def provider_choices() -> list[dict[str, Any]]:
    """The providers as the Settings page lists them: by the name a person
    knows, in alphabetical order, the open-ended one last."""
    named = [
        {"value": "anthropic", "label": "Anthropic", "base_url": None, "chat": False},
        {"value": "bedrock", "label": "AWS Bedrock", "base_url": None, "chat": False},
        *(
            {"value": v, "label": label, "base_url": url, "chat": True}
            for v, (label, url) in CHAT_PROVIDERS.items()
            if v != "compatible"
        ),
    ]
    named.sort(key=lambda p: p["label"].lower())
    label, url = CHAT_PROVIDERS["compatible"]
    return [*named, {"value": "compatible", "label": label, "base_url": url, "chat": True}]


# The most tools one chat-completions request may carry. The best-known
# provider of that API refuses more than 128; Plenum has more. Past the limit
# the agent sends the tools that read and reaches the rest through two general
# tools (`Agent.offered_tools`). PLENUM_LLM_MAX_TOOLS changes it, for any
# provider: a small model does better with far fewer.
CHAT_MAX_TOOLS = 128
MIN_TOOLS = 4

FIND_TOOL = "find_tool"
USE_TOOL = "use_tool"

# Sent first when not every tool fits, in this order; then the other tools
# that read, then the ones that change something.
FIRST_TOOLS: tuple[str, ...] = (
    "help",
    "overview",
    "status",
    "tree",
    "find_equipment",
    "equipment",
    "points",
    "point_trend",
    "data_quality_buildings",
    "data_quality",
    "utilities",
)


@dataclass
class AgentConfig:
    provider: str  # one of PROVIDERS
    model: str
    base_url: str | None = None
    region: str | None = None
    configured: bool = False
    reason: str = ""
    max_tools: int | None = None  # None: send every tool

    @property
    def chat(self) -> bool:
        """Reached over the chat-completions API."""
        return self.provider in CHAT_PROVIDERS

    def public(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "base_url": self.base_url,
            "region": self.region,
            "max_tools": self.max_tools,
            "configured": self.configured,
            "reason": self.reason,
        }


def agent_config(env: dict[str, str] | None = None) -> AgentConfig:
    """Read the agent configuration from the environment.

    PLENUM_LLM_PROVIDER   one of PROVIDERS (anthropic when unset)
    PLENUM_LLM_MODEL      model id (required)
    PLENUM_LLM_BASE_URL   optional, except for `compatible`: the address to
                          call in place of the provider's own
    PLENUM_LLM_MAX_TOOLS  optional: the most tools sent in one request
    anthropic:  ANTHROPIC_API_KEY
    bedrock:    AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION (default us-west-2)
    the others: PLENUM_LLM_API_KEY (`compatible` may go without one)
    """
    if env is None:
        from plenum.settings import effective_env

        env = effective_env()
    e = env
    provider = (e.get("PLENUM_LLM_PROVIDER") or "anthropic").strip().lower()
    model = e.get("PLENUM_LLM_MODEL", "")
    base_url = (e.get("PLENUM_LLM_BASE_URL") or "").strip() or None
    if base_url is None and provider in CHAT_PROVIDERS:
        base_url = CHAT_PROVIDERS[provider][1]
    cfg = AgentConfig(
        provider=provider,
        model=model,
        base_url=base_url,
        region=e.get("AWS_REGION", "us-west-2") if provider == "bedrock" else None,
        max_tools=CHAT_MAX_TOOLS if provider in CHAT_PROVIDERS else None,
    )
    limit = (e.get("PLENUM_LLM_MAX_TOOLS") or "").strip()
    if provider not in PROVIDERS:
        cfg.reason = f"PLENUM_LLM_PROVIDER must be one of {', '.join(PROVIDERS)}, not {provider!r}"
    elif limit and not (limit.isdigit() and int(limit) >= MIN_TOOLS):
        cfg.reason = f"PLENUM_LLM_MAX_TOOLS must be a whole number, {MIN_TOOLS} or more"
    elif not model:
        cfg.reason = "set PLENUM_LLM_MODEL"
    elif provider == "anthropic" and not e.get("ANTHROPIC_API_KEY"):
        cfg.reason = "set ANTHROPIC_API_KEY"
    elif provider == "bedrock" and not (
        e.get("AWS_ACCESS_KEY_ID") and e.get("AWS_SECRET_ACCESS_KEY")
    ):
        cfg.reason = "set AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY"
    elif provider == "compatible" and not base_url:
        cfg.reason = "set PLENUM_LLM_BASE_URL"
    elif cfg.chat and not (base_url or "").lower().startswith(("http://", "https://")):
        cfg.reason = "PLENUM_LLM_BASE_URL must start with http:// or https://"
    elif cfg.chat and provider != "compatible" and not e.get("PLENUM_LLM_API_KEY"):
        cfg.reason = "set PLENUM_LLM_API_KEY"
    else:
        cfg.configured = True
    if limit.isdigit() and int(limit) >= MIN_TOOLS:
        cfg.max_tools = int(limit)
    return cfg


def make_client(cfg: AgentConfig, env: dict[str, str] | None = None):
    """A client for the configured provider. Whichever it is, the agent makes
    one call on it: `client.messages.create(...)`."""
    if env is None:
        from plenum.settings import effective_env

        env = effective_env()
    e = env
    if cfg.chat:
        from plenum.chat_api import ChatClient

        return ChatClient(cfg.base_url or "", e.get("PLENUM_LLM_API_KEY") or None)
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
    owner: str | None = None  # who started it; nobody else continues it
    used: float = field(default_factory=time.monotonic)  # when it was last used


# Conversations live in the web app's memory only (0.46.0): lost when it
# restarts, dropped after an hour without use, and no more than this many at
# once (the least recently used goes first).
IDLE_S = 3600
MAX_CONVERSATIONS = 200


class Conversations:
    """The conversations of one front, each tied to the person who started
    it. `take` gives back theirs, or a new one when the id is unknown, has
    been dropped for being idle, or is someone else's: a conversation is
    never continued by another person, and whether one exists is not told."""

    def __init__(self, idle_s: float = IDLE_S, cap: int = MAX_CONVERSATIONS):
        self.idle_s = idle_s
        self.cap = cap
        self._by_id: dict[str, Conversation] = {}

    def __len__(self) -> int:
        return len(self._by_id)

    def take(self, conversation_id: str | None, owner: str | None) -> Conversation:
        now = time.monotonic()
        for cid in [c for c, v in self._by_id.items() if now - v.used > self.idle_s]:
            del self._by_id[cid]
        conv = self._by_id.get(conversation_id or "")
        if conv is None or conv.owner != owner:
            while len(self._by_id) >= self.cap:
                oldest = min(self._by_id.values(), key=lambda v: v.used)
                del self._by_id[oldest.id]
            conv = Conversation(id=uuid.uuid4().hex[:12], owner=owner)
            self._by_id[conv.id] = conv
        conv.used = now
        return conv


# Arguments that name a file on the host. In the panel the agent may only
# touch what the operator dropped in, so these are held to the uploads folder
# (`Agent.file_root`). `mapping` is a saved mapping's name or a file.


FIND_LIMIT = 6


def general_tools(rest: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The two tools that reach the tools not sent by name."""
    names = ", ".join(t["name"] for t in rest)
    return [
        {
            "name": FIND_TOOL,
            "description": (
                "Plenum has more tools than are listed here. This finds the others and "
                "returns, for each match, its description and the arguments it takes. Give "
                "a tool's name, or a few words for what you want to do. The other tools "
                f"are: {names}."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "A tool's name, or a few words"}
                },
                "required": ["query"],
            },
        },
        {
            "name": USE_TOOL,
            "description": (
                f"Calls a tool found with {FIND_TOOL}. Read its arguments with {FIND_TOOL} "
                "first. A tool that changes something is a dry run unless its arguments "
                "hold commit: true, as with every other tool."
            ),
            "input_schema": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "The tool's name"},
                    "arguments": {
                        "type": "object",
                        "description": "The tool's own arguments",
                        "additionalProperties": True,
                    },
                },
                "required": ["name"],
            },
        },
    ]


def commit_tools(tools: list[dict[str, Any]]) -> set[str]:
    """The tools that can change the model: every one with a `commit` option.
    Read from the tools themselves, so a new tool is covered the day it is
    added — a list kept by hand here once missed thirteen of them."""
    return {
        t["name"] for t in tools if "commit" in (t.get("input_schema") or {}).get("properties", {})
    }


class Agent:
    # what the model is told before the conversation (a subclass has its own)
    system: str = INSTRUCTIONS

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
        self._offered: list[dict[str, Any]] | None = None

    async def tools(self) -> list[dict[str, Any]]:
        """The MCP server's tools in the Messages API's tool format."""
        if self._tools is None:
            self._tools = [
                {"name": t.name, "description": t.description or "", "input_schema": t.input_schema}
                for t in await self.server.list_tools()
            ]
        return self._tools

    async def offered_tools(self) -> list[dict[str, Any]]:
        """What is sent to the model. Every tool, when they fit in the
        provider's limit (`cfg.max_tools`). When they do not: as many as fit,
        the ones that read first, and two general tools that reach the rest,
        one to find a tool and read how it is called, one to call it. A tool
        reached that way is run by `run_tool` like any other, so the go rule
        and the uploads folder hold for it."""
        if self._offered is None:
            tools = await self.tools()
            limit = self.cfg.max_tools
            if not limit or len(tools) <= limit:
                self._offered = tools
            else:
                writes = commit_tools(tools)
                rank = {n: i for i, n in enumerate(FIRST_TOOLS)}
                ordered = sorted(
                    tools,
                    key=lambda t: (rank.get(t["name"], len(rank)), t["name"] in writes),
                )
                direct = ordered[: max(limit - 2, 0)]
                rest = ordered[len(direct) :]
                self._offered = [*direct, *general_tools(rest)]
        return self._offered

    async def find_tool(self, query: str) -> str:
        """The tools that match, each with how it is called."""
        tools = await self.tools()
        words = [w for w in query.lower().replace("-", "_").split() if w]
        scored = []
        for t in tools:
            name, desc = t["name"].lower(), (t.get("description") or "").lower()
            if query.strip().lower() == name:
                score = 1000
            else:
                score = sum(5 * (w in name) + (w in desc) for w in words)
                score += sum(3 for w in words if w in name.split("_"))
            if score:
                scored.append((score, t))
        scored.sort(key=lambda p: -p[0])
        found = [t for _, t in scored[:FIND_LIMIT]]
        if not found:
            return json.dumps({"found": [], "note": "No tool matches. Try other words."})
        return json.dumps(
            {
                "found": found,
                "note": f"Call one with {USE_TOOL}: its name, and its arguments as an object.",
            }
        )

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

    def instructions(self) -> str:
        return self.system

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool, dict[str, Any]]:
        """Run one tool the model asked for: (the text the model is shown,
        is_error, anything more the front is sent about it)."""
        text, is_error = await self.run_tool(name, args)
        return text, is_error, {}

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
        tools = await self.offered_tools()
        for _ in range(MAX_STEPS):
            conv.steps += 1
            resp = await anyio.to_thread.run_sync(
                lambda: self.client.messages.create(
                    model=self.cfg.model,
                    max_tokens=MAX_TOKENS,
                    system=self.instructions(),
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
                name, args = tu["name"], tu["input"] or {}
                if name == USE_TOOL and isinstance(args.get("name"), str):
                    # shown, and run, as the tool it is
                    inner = args.get("arguments")
                    name, args = args["name"], inner if isinstance(inner, dict) else {}
                yield {"type": "tool_use", "name": name, "input": args}
                more: dict[str, Any] = {}  # what the front is sent beyond the preview
                if tu.get("invalid") is not None:
                    text, is_error = (
                        "The arguments were not valid JSON, so the tool was not run. "
                        f"Send them again as one JSON object. What arrived: {tu['invalid']}",
                        True,
                    )
                elif name == FIND_TOOL:
                    text, is_error = await self.find_tool(str(args.get("query") or "")), False
                elif name in (USE_TOOL, ""):
                    text, is_error = f"{USE_TOOL} needs the name of a tool.", True
                else:
                    text, is_error, more = await self.call(name, args)
                yield {
                    "type": "tool_result",
                    "name": name,
                    "ok": not is_error,
                    "preview": text[:400],
                    **more,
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


# --- Ask: an agent that reads the analytics store (0.46.0) ---------------------


class AskAgent(Agent):
    """The agent of the Ask page: the same loop and the same model
    connection as the panel's, with its own short instructions and two tools,
    `list_store_tables` and `query_store` (plenum.ops.ask). It is not given
    the MCP server, and `call` runs those two and refuses every other name,
    so a model that names another tool (directly or through use_tool) gets a
    refusal and nothing runs."""

    def __init__(
        self,
        client: Any = None,
        cfg: AgentConfig | None = None,
        database_url: str | None = None,
    ):
        self.cfg = cfg or agent_config()
        self.client = client
        self.database_url = database_url
        self.server = None  # type: ignore[assignment]
        self.file_root = None
        self.allow_commit = False
        self._turn_allows_commit = False
        self._turn_actor = None
        self._tools = [
            {
                "name": ask_ops.LIST_TOOL,
                "description": ask_ops.LIST_DESCRIPTION,
                "input_schema": {
                    "type": "object",
                    "properties": {
                        "tables": {
                            "type": "array",
                            "items": {"type": "string"},
                            "description": "Tables whose columns to describe in full",
                        }
                    },
                },
            },
            {
                "name": ask_ops.QUERY_TOOL,
                "description": ask_ops.QUERY_DESCRIPTION,
                "input_schema": {
                    "type": "object",
                    "properties": {"sql": {"type": "string", "description": "One read-only query"}},
                    "required": ["sql"],
                },
            },
        ]
        self._offered = self._tools

    def instructions(self) -> str:
        return ask_ops.instructions()

    async def find_tool(self, query: str) -> str:
        return json.dumps({"found": [], "note": "Ask has two tools and no others."})

    async def run_tool(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        text, is_error, _ = await self.call(name, args)
        return text, is_error

    def _run(self, name: str, args: dict[str, Any]) -> tuple[str, bool, dict[str, Any]]:
        from plenum.db import connect

        conn = connect(self.database_url)
        try:
            if name == ask_ops.LIST_TOOL:
                tables = args.get("tables")
                tables = [str(t) for t in tables] if isinstance(tables, list) else None
                r = ask_ops.store_tables(conn, tables)
                return ask_ops.tables_text(r)[: ask_ops.MODEL_CHARS], not r.ok, {}
            sql = args.get("sql")
            if not isinstance(sql, str):
                return "query_store needs `sql`: one query, as text.", True, {}
            q = ask_ops.run_query(conn, sql)
            more = {
                "query": q.sql,
                "columns": q.columns,
                "types": q.types,
                "rows": q.rows,
                "truncated": q.truncated,
                "rows_read": q.rows_read,
                "elapsed_ms": q.elapsed_ms,
                "problems": q.problems,
            }
            return ask_ops.for_model(q), not q.ok, more
        finally:
            conn.close()

    async def call(self, name: str, args: dict[str, Any]) -> tuple[str, bool, dict[str, Any]]:
        if name not in ask_ops.TOOLS:
            return (
                f"refused: Ask has two tools, {ask_ops.LIST_TOOL} and {ask_ops.QUERY_TOOL}; "
                f"there is no {name or 'unnamed tool'} here.",
                True,
                {},
            )
        try:
            return await anyio.to_thread.run_sync(lambda: self._run(name, args))
        except Exception as exc:  # the database or the store failed: the model is told
            return f"{type(exc).__name__}: {exc}"[:600], True, {}


def test_connection(cfg: AgentConfig | None = None, env: dict[str, str] | None = None) -> dict:
    """One short model call; returns ok plus the model's reply or the error."""
    cfg = cfg or agent_config(env)
    if not cfg.configured:
        return {"ok": False, "error": cfg.reason}
    try:
        client = make_client(cfg, env)
        extra: dict[str, Any] = {}
        if cfg.chat:
            # The agent is nothing without tools, and over this API many models
            # cannot use them. Sending one here makes such a model fail on this
            # page, with the reason, and not later in the panel.
            extra["tools"] = [
                {
                    "name": "say_ready",
                    "description": "Say that the connection works.",
                    "input_schema": {"type": "object", "properties": {}},
                }
            ]
        resp = client.messages.create(
            model=cfg.model,
            max_tokens=20,
            messages=[{"role": "user", "content": "Reply with the single word: ready"}],
            **extra,
        )
        text = "".join(getattr(b, "text", "") or "" for b in resp.content).strip()
        if not text and any(getattr(b, "type", "") == "tool_use" for b in resp.content):
            text = "ready"
        return {"ok": True, "model": cfg.model, "reply": text[:80]}
    except Exception as exc:  # the SDK raises many types; the text is what helps
        return {"ok": False, "error": _error_text(exc)[:600]}


def _error_text(exc: Exception) -> str:
    """A provider error written for a person stands as it is; anything else
    keeps its type, which is often the only clue."""
    from plenum.chat_api import ProviderError

    return str(exc) if isinstance(exc, ProviderError) else f"{type(exc).__name__}: {exc}"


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
        return {"error": _error_text(exc)[:400], "recommendations": []}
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
