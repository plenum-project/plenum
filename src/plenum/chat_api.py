"""A model reached over the chat-completions API (0.38.0).

Many model providers, and most programs that run an open model on your own
machine, answer the same request: `POST <base url>/chat/completions` with a
list of messages and a list of tools. This module speaks it, so the agent
is not tied to one provider.

The agent keeps its conversation in one shape (text, `tool_use` and
`tool_result` blocks; see `agent.py`). `ChatClient` has the one call the
agent makes, `client.messages.create(...)`, takes that shape, translates it
on the way out and translates the answer on the way back. Nothing else in
the agent knows which kind of provider it is talking to.

It asks for the whole answer at once, as the agent always has: the panel is
sent a step at a time, not a word at a time.

No output limit is sent. Providers disagree on the name of that field, and
with a model that thinks before it answers a small limit is spent on the
thinking and the answer comes back empty.
"""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

import httpx

# A model on a small machine can take minutes over a long tool list.
TIMEOUT = httpx.Timeout(600.0, connect=15.0)


class ProviderError(RuntimeError):
    """The provider refused the request or could not be reached. The text is
    written for the person at the Settings page."""


class Block:
    """One piece of a model's answer: text, or a tool it wants run."""

    def __init__(self, **fields: Any):
        self._fields = fields
        self.type = fields.get("type")
        self.text = fields.get("text", "")

    def model_dump(self) -> dict[str, Any]:
        return dict(self._fields)


class Reply:
    def __init__(self, content: list[Block], stop_reason: str):
        self.content = content
        self.stop_reason = stop_reason


# --- out: the agent's shape to chat-completions ---------------------------------


def to_chat_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "type": "function",
            "function": {
                "name": t["name"],
                "description": t.get("description") or "",
                "parameters": t.get("input_schema") or {"type": "object", "properties": {}},
            },
        }
        for t in tools
    ]


def _tool_call(block: dict[str, Any]) -> dict[str, Any]:
    # What the provider sent is handed back as it came: some put a field of
    # their own on a tool call and refuse the next request without it.
    wire = block.get("wire")
    if isinstance(wire, dict) and not block.get("invalid"):
        return {**wire, "id": block["id"], "type": "function"}
    return {
        "id": block["id"],
        "type": "function",
        "function": {"name": block["name"], "arguments": json.dumps(block.get("input") or {})},
    }


def to_chat_messages(system: str | None, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if system:
        out.append({"role": "system", "content": system})
    for m in messages:
        content = m.get("content")
        if isinstance(content, str):
            out.append({"role": m["role"], "content": content})
            continue
        blocks = content or []
        if m["role"] == "assistant":
            text = "".join(b.get("text") or "" for b in blocks if b.get("type") == "text")
            calls = [_tool_call(b) for b in blocks if b.get("type") == "tool_use"]
            msg: dict[str, Any] = {"role": "assistant", "content": text or None}
            if calls:
                msg["tool_calls"] = calls
            out.append(msg)
            continue
        text_parts = []
        for b in blocks:
            if b.get("type") == "tool_result":
                body = b.get("content")
                if not isinstance(body, str):
                    body = json.dumps(body)
                # this API has no flag for a failed tool: say it in words
                if b.get("is_error"):
                    body = f"ERROR: {body}"
                out.append({"role": "tool", "tool_call_id": b["tool_use_id"], "content": body})
            elif b.get("type") == "text" and b.get("text"):
                text_parts.append(b["text"])
        if text_parts:
            out.append({"role": "user", "content": "\n".join(text_parts)})
    return out


# --- back: a chat-completions answer to the agent's shape ------------------------

_STOP = {"stop": "end_turn", "length": "max_tokens", "tool_calls": "tool_use"}


def _text_of(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):  # some servers answer in parts
        return "".join(
            p.get("text") or "" for p in content if isinstance(p, dict) and p.get("type") == "text"
        )
    return ""


def from_chat_reply(data: dict[str, Any]) -> Reply:
    choices = data.get("choices") or []
    if not choices:
        raise ProviderError("The provider answered without a reply. Its answer: " + _short(data))
    choice = choices[0]
    msg = choice.get("message") or {}
    blocks: list[Block] = []
    text = _text_of(msg.get("content"))
    if text:
        blocks.append(Block(type="text", text=text))
    for n, call in enumerate(msg.get("tool_calls") or []):
        fn = call.get("function") or {}
        raw = fn.get("arguments")
        invalid = None
        if isinstance(raw, dict):  # a few servers send the object itself
            args = raw
        else:
            try:
                args = json.loads(raw) if raw else {}
                if not isinstance(args, dict):
                    raise ValueError("not an object")
            except ValueError:
                args, invalid = {}, str(raw)[:500]
        fields: dict[str, Any] = {
            "type": "tool_use",
            # a server that leaves the id out still needs its result matched
            "id": call.get("id") or f"call_{len(blocks)}_{n}",
            "name": fn.get("name") or "",
            "input": args,
            "wire": call,
        }
        if invalid is not None:
            fields["invalid"] = invalid
        blocks.append(Block(**fields))
    wants_tools = any(b.type == "tool_use" for b in blocks)
    finish = choice.get("finish_reason") or "stop"
    stop = "tool_use" if wants_tools else _STOP.get(finish, finish)
    if stop == "tool_use" and not wants_tools:
        stop = "end_turn"
    return Reply(blocks, stop)


# --- the call ----------------------------------------------------------------------


def _short(obj: Any) -> str:
    text = obj if isinstance(obj, str) else json.dumps(obj)
    return text[:400]


def _provider_message(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return resp.text.strip()[:400]
    if isinstance(data, list) and data:
        data = data[0]
    if isinstance(data, dict):
        err = data.get("error", data)
        if isinstance(err, dict):
            return str(err.get("message") or _short(err))[:400]
        return str(err)[:400]
    return _short(data)


def explain(status: int, said: str, host: str, with_tools: bool) -> str:
    """One line a person can act on, then what the provider itself said."""
    low = said.lower()
    if status in (401, 403):
        lead = f"{host} refused the API key."
    elif status == 404:
        lead = (
            f"{host} has no such model or address. Check Model, and that Base URL ends "
            "where the provider's documentation says (usually /v1)."
        )
    elif status == 429:
        lead = f"{host} is limiting requests, or the account has no credit."
    elif with_tools and status == 400 and "tool" in low and "support" in low:
        lead = "This model cannot use tools, which the agent needs. Choose a model that can."
    elif with_tools and status == 400 and "tool" in low:
        lead = f"{host} did not accept the agent's tools."
    elif status == 400 and ("context" in low or "too long" in low or "too many tokens" in low):
        lead = "The request is larger than this model can read."
    elif status >= 500:
        lead = f"{host} failed while answering."
    else:
        lead = f"{host} did not accept the request."
    return f"{lead} ({status}) {said}".strip()


class _Messages:
    def __init__(self, client: ChatClient):
        self._client = client

    def create(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        system: str | None = None,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int | None = None,  # accepted and not sent: see the module's note
        **_: Any,
    ) -> Reply:
        body: dict[str, Any] = {"model": model, "messages": to_chat_messages(system, messages)}
        if tools:
            body["tools"] = to_chat_tools(tools)
        return self._client.post(body)


class ChatClient:
    """`client.messages.create(...)` against a chat-completions address."""

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.host = urlsplit(self.base_url).netloc or self.base_url
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._http = httpx.Client(headers=headers, timeout=TIMEOUT, transport=transport)
        self.messages = _Messages(self)

    def post(self, body: dict[str, Any]) -> Reply:
        url = f"{self.base_url}/chat/completions"
        try:
            resp = self._http.post(url, json=body)
        except httpx.TimeoutException as exc:
            raise ProviderError(f"{self.host} did not answer in time.") from exc
        except httpx.HTTPError as exc:
            raise ProviderError(f"Could not reach {self.host}: {exc}") from exc
        if resp.status_code >= 400:
            raise ProviderError(
                explain(resp.status_code, _provider_message(resp), self.host, "tools" in body)
            )
        try:
            data = resp.json()
        except ValueError as exc:
            raise ProviderError(
                f"{self.host} answered with something that is not this API. "
                "Check Base URL. It said: " + resp.text.strip()[:200]
            ) from exc
        if not isinstance(data, dict):
            raise ProviderError(f"{self.host} answered with something that is not this API.")
        if data.get("error"):  # an error sent with a 200
            raise ProviderError(explain(200, _provider_message(resp), self.host, "tools" in body))
        return from_chat_reply(data)
