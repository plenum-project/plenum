"""0.13.0: access tokens — the sign-in for the MCP endpoint over HTTP (/mcp).

A token stands for its user; the role is the account's at the moment of the
call. Viewers read; operators build (when builds over MCP are on); the
host's own setup is an admin's. Without a token nothing answers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plenum import ops
from plenum.cli import main
from plenum.ops import users
from plenum.web import build_app
from tests.conftest import TEST_PASSWORD, TEST_URL, signed_in

HEADERS = {
    "accept": "application/json, text/event-stream",
    "content-type": "application/json",
    "mcp-protocol-version": "2025-06-18",
}


def _token(db, username, role, name="desk", days=90):
    users.add_user(db, username, TEST_PASSWORD, role, actor="test")
    made = users.create_token(db, username, name, days)
    assert made.ok and made.secret.startswith(users.TOKEN_PREFIX), made.problems
    return made


def _call(client, secret, tool, arguments=None, path="/mcp"):
    """One tools/call -> (http status, the tool's answer or None, error text or None)."""
    headers = dict(HEADERS)
    if secret is not None:
        headers["authorization"] = f"Bearer {secret}"
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": tool, "arguments": arguments or {}},
    }
    r = client.post(path, json=body, headers=headers)
    if r.status_code != 200:
        return r.status_code, None, r.text
    result = r.json()["result"]
    text = result["content"][0]["text"]
    if result.get("isError"):
        return 200, None, text
    return 200, json.loads(text), None


@pytest.fixture
def served(db):
    with TestClient(build_app(TEST_URL)) as client:
        yield client


# --- the tokens themselves ------------------------------------------------------


def test_a_token_is_shown_once_and_only_its_hash_is_kept(db):
    made = _token(db, "sam", "operator")
    assert made.token.prefix == made.secret[:8] and made.token.active
    with db.cursor() as cur:
        cur.execute("select token_hash, prefix, name from access_token")
        token_hash, prefix, name = cur.fetchone()
    db.rollback()
    assert made.secret.encode() not in bytes(token_hash) and prefix == made.secret[:8]
    listed = users.tokens(db, "sam").to_dict()
    assert made.secret not in json.dumps(listed, default=str)
    assert listed["tokens"][0]["name"] == name == "desk"

    who = users.token_user(db, made.secret)
    assert (who.username, who.role, who.token_name) == ("sam", "operator", "desk")
    assert users.token_user(db, made.secret + "x") is None
    assert users.token_user(db, "not-a-token") is None and users.token_user(db, None) is None


def test_what_a_token_must_have(db):
    users.add_user(db, "sam", TEST_PASSWORD, "operator", actor="test")
    assert not users.create_token(db, "sam", "  ").ok
    assert not users.create_token(db, "sam", "x" * 81).ok
    assert not users.create_token(db, "sam", "desk", days=10_000).ok  # every token expires
    assert not users.create_token(db, "nobody", "desk").ok
    for i in range(users.MAX_TOKENS):
        assert users.create_token(db, "sam", f"t{i}").ok
    assert "revoke one first" in users.create_token(db, "sam", "one more").problems[0]


def test_a_token_follows_its_user_and_can_be_revoked(db):
    made = _token(db, "sam", "operator")
    assert users.set_user(db, "sam", "viewer", None, None, "admin").ok
    assert users.token_user(db, made.secret).role == "viewer"  # the role now, not then
    assert users.set_user(db, "sam", None, True, None, "admin").ok
    assert users.token_user(db, made.secret) is None  # a disabled user's tokens stop
    assert users.set_user(db, "sam", None, False, None, "admin").ok
    assert users.token_user(db, made.secret) is not None

    other = _token(db, "vera", "viewer")
    # someone else's token is not theirs to revoke; an admin's call has no owner limit
    assert not users.revoke_token(db, other.token.id, actor="sam", owner="sam").ok
    assert users.revoke_token(db, made.token.id, actor="sam", owner="sam").committed
    assert users.token_user(db, made.secret) is None
    assert not users.revoke_token(db, made.token.id, actor="sam").ok  # once
    assert users.revoke_token(db, other.token.id, actor="root").committed

    events = [e.action for e in users.auth_events(db).events]
    assert events.count("token-create") == 2 and events.count("token-revoke") == 2
    assert "token-refused" in events  # the revoked token that was tried


def test_an_expired_token_stops_and_a_reset_revokes(db):
    made = _token(db, "sam", "operator", days=30)
    with db.cursor() as cur:
        cur.execute("update access_token set expires_at = now() - interval '1 second'")
    db.commit()
    assert users.token_user(db, made.secret) is None
    assert not users.tokens(db, "sam").tokens[0].active

    fresh = users.create_token(db, "sam", "laptop")
    # changing one's own password leaves the tokens; an admin's reset revokes them
    new = TEST_PASSWORD + " 2"
    assert users.set_password(db, "sam", new, current_password=TEST_PASSWORD).ok
    assert users.token_user(db, fresh.secret) is not None
    assert users.set_password(db, "sam", new + " 3", actor="admin").ok
    assert users.token_user(db, fresh.secret) is None


# --- /mcp -----------------------------------------------------------------------


def test_mcp_over_http_needs_a_token(served, db):
    status, _, said = _call(served, None, "status")
    assert status == 401 and "access token" in said
    assert _call(served, "plm_never-issued", "status")[0] == 401
    assert _call(served, "", "status")[0] == 401
    # a session cookie is not a way in: /mcp takes a token only
    app_client = signed_in(build_app(TEST_URL), "admin")
    cookie = app_client.cookies.get("plenum_session")
    served.cookies.set("plenum_session", cookie)
    assert served.post("/mcp", json={}, headers=HEADERS).status_code == 401
    served.cookies.clear()
    assert served.get("/mcp").status_code == 401
    # initialize is behind the gate too
    init = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    assert served.post("/mcp", json=init, headers=HEADERS).status_code == 401
    token = _token(db, "vera", "viewer").secret
    ok = served.post("/mcp", json=init, headers={**HEADERS, "authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.json()["result"]["serverInfo"]["name"] == "plenum"


def test_roles_over_http(served, db):
    viewer = _token(db, "vera", "viewer").secret
    operator = _token(db, "sam", "operator").secret
    admin = _token(db, "root", "admin").secret
    ahu = {"name": "AHU-1", "brick_class": "brick:Equipment"}

    status, answer, _ = _call(served, viewer, "status")
    assert status == 200 and "by_class" in answer
    assert _call(served, viewer, "status", path="/mcp/")[1] is not None  # with a slash too
    # a viewer reads: not even a dry run of a change
    _, answer, said = _call(served, viewer, "add_equipment", ahu)
    assert answer is None and "your role (viewer) cannot use add_equipment" in said
    register = {"connection": "x", "table": "holding", "address": 1, "data_type": "uint16"}
    assert "needs operator" in _call(served, viewer, "read_modbus", register)[2]

    # an operator dry-runs; committing waits on the master switch
    _, answer, _ = _call(served, operator, "add_equipment", ahu)
    assert answer["committed"] is False
    assert (
        "builds over MCP are turned off"
        in _call(served, operator, "add_equipment", {**ahu, "commit": True})[2]
    )
    ops.set_mcp_builds(db, True)
    _, answer, _ = _call(served, operator, "add_equipment", {**ahu, "commit": True})
    assert answer["committed"] is True
    # the switch does not lift a viewer
    assert "needs operator" in _call(served, viewer, "add_equipment", {**ahu, "commit": True})[2]

    # the host's own setup is an admin's
    assert "needs admin" in _call(served, operator, "migrate")[2]
    assert _call(served, admin, "migrate")[1] is not None

    # the change is recorded under the person's name
    with db.cursor() as cur:
        cur.execute("select edited_by from operator_edit where action = 'create'")
        assert [r[0] for r in cur.fetchall()] == ["sam (MCP)"]
    db.rollback()


def test_a_network_caller_names_no_path_on_the_host(db, tmp_path, monkeypatch):
    """Over stdio a path is one the person at the host can already read. Over
    HTTP the caller is elsewhere: a file argument is held to the uploads
    folder, whatever the role."""
    uploads = tmp_path / "uploads"
    uploads.mkdir()
    (uploads / "rooms.csv").write_text("Building,Room\nA,101\n")
    secret_file = tmp_path / "plenum.env"
    secret_file.write_text("PLENUM_MASTER_KEY=do-not-read\n")
    monkeypatch.setenv("PLENUM_UPLOAD_DIR", str(uploads))
    admin = _token(db, "root", "admin").secret
    with TestClient(build_app(TEST_URL)) as client:
        for tool, args in (
            ("inspect_source", {"file": str(secret_file)}),
            ("inspect_source", {"file": "../plenum.env"}),
            ("validate_brick", {"file": "/etc/passwd"}),
            ("export_brick", {"out": str(tmp_path / "model.ttl")}),
        ):
            _, answer, said = _call(client, admin, tool, args)
            assert answer is None and "uploads folder" in said, (tool, said)
        assert not (tmp_path / "model.ttl").exists()
        _, answer, said = _call(client, admin, "inspect_source", {"file": "rooms.csv"})
        assert said is None and answer is not None


def test_a_table_is_uploaded_as_text_and_read_back(db, tmp_path, monkeypatch):
    """A table an assistant built needs no person to drop it in (0.18.9): it
    goes in by name and text, lands in the uploads folder and nowhere else,
    and the path it gets is the one the reading tools take."""
    uploads = tmp_path / "uploads"
    monkeypatch.setenv("PLENUM_UPLOAD_DIR", str(uploads))
    viewer = _token(db, "vera", "viewer").secret
    operator = _token(db, "sam", "operator").secret
    table = "Building,Room\nA,101\n"
    assert not ops.mcp_builds_allowed(db)  # it writes no model: the switch does not hold it
    with TestClient(build_app(TEST_URL)) as client:
        assert (
            "needs operator"
            in _call(client, viewer, "upload_table", {"name": "rooms.csv", "text": table})[2]
        )
        _, first, said = _call(
            client, operator, "upload_table", {"name": "rooms.csv", "text": table}
        )
        assert said is None and first["name"] == "rooms.csv" and first["bytes"] == len(table)
        assert Path(first["path"]).read_text() == table
        # the same name again: a new file, the first one untouched
        _, second, _ = _call(
            client, operator, "upload_table", {"name": "rooms.csv", "text": "Building,Room\nB,1\n"}
        )
        assert second["name"] == "rooms-2.csv" and Path(first["path"]).read_text() == table
        # a name is a name, never a path out of the folder
        _, sneaky, _ = _call(
            client, operator, "upload_table", {"name": "../../etc/cron.d/x.csv", "text": table}
        )
        assert Path(sneaky["path"]).parent == uploads.resolve() and sneaky["name"] == "x.csv"
        for name, text, why in (
            ("run.sh", table, "ends in one of"),
            (".csv", table, "ends in one of"),
            ("empty.csv", "  \n", "no text"),
        ):
            _, answer, said = _call(client, operator, "upload_table", {"name": name, "text": text})
            assert answer is None and why in said, (name, said)
        assert sorted(p.name for p in uploads.iterdir()) == ["rooms-2.csv", "rooms.csv", "x.csv"]
        _, answer, said = _call(client, operator, "inspect_source", {"file": first["path"]})
        assert said is None and answer is not None


def test_each_call_is_signed_in_anew(served, db):
    made = _token(db, "sam", "operator")
    assert _call(served, made.secret, "status")[0] == 200
    assert users.tokens(db, "sam").tokens[0].last_used_at is not None
    assert users.revoke_token(db, made.token.id, actor="sam").committed
    assert _call(served, made.secret, "status")[0] == 401


def test_who_approved_is_the_tokens_user(served, db):
    pytest.importorskip("brickschema")
    ops.brick_load(db)
    ops.set_mcp_builds(db, True)
    hx = ops.add_equipment(db, "HX-2", "brick:Heat_Exchanger", commit=True).target.id
    tank = ops.add_equipment(db, "DHW1", "brick:Storage_Tank", commit=True).target.id
    assert ops.relate(db, hx, "feeds", tank, commit=True).ok
    operator = _token(db, "sam", "operator").secret
    _, answer, said = _call(
        served,
        operator,
        "approve_brick_deviations",
        {
            "findings": [{"subject": hx, "path": "feeds", "object": tank}],
            "reason": "real flow",
            "approved_by": "someone else",
            "commit": True,
        },
    )
    assert said is None and answer["committed"]
    assert ops.deviations(db).deviations[0].approved_by == "sam"


def test_stdio_is_unchanged(db):
    """`plenum serve` has no caller: no role is asked of it."""
    import asyncio

    from mcp import Client

    from plenum.mcp_server import CALLER, build_server

    async def go():
        async with Client(build_server(TEST_URL, gate_builds=True)) as c:
            return await c.call_tool("add_equipment", {"name": "AHU-1"})

    assert CALLER.get() is None
    assert not asyncio.run(go()).is_error
    assert main(["--database-url", TEST_URL, "serve", "--transport", "streamable-http"]) == 2


# --- the screens' routes and the host's command ----------------------------------


def test_everyone_manages_their_own_tokens(db):
    app = build_app(TEST_URL)
    vera = signed_in(app, "viewer", "vera")
    sam = signed_in(app, "operator", "sam")
    root = signed_in(app, "admin", "root")

    made = vera.post("/api/auth/tokens", json={"name": "desk", "days": 30}).json()
    assert made["ok"] and made["secret"].startswith("plm_") and made["token"]["username"] == "vera"
    assert sam.post("/api/auth/tokens", json={"name": "laptop"}).json()["ok"]
    assert not vera.post("/api/auth/tokens", json={"name": "x", "days": 9999}).json()["ok"]

    mine = vera.get("/api/auth/tokens").json()["tokens"]
    assert [t["name"] for t in mine] == ["desk"] and "secret" not in mine[0]
    assert vera.get("/api/auth/tokens?everyone=true").status_code == 403
    everyone = root.get("/api/auth/tokens?everyone=true").json()["tokens"]
    assert {t["username"] for t in everyone} == {"vera", "sam"}

    # not someone else's; an admin, anyone's
    token_id = made["token"]["id"]
    assert not sam.post(f"/api/auth/tokens/{token_id}/revoke").json()["ok"]
    assert root.post(f"/api/auth/tokens/{token_id}/revoke").json()["ok"]
    assert users.token_user(db, made["secret"]) is None
    assert TestClient(app).get("/api/auth/tokens").status_code == 401


def test_cli(db, capsys):
    users.add_user(db, "sam", TEST_PASSWORD, "operator", actor="test")
    base = ["--database-url", TEST_URL, "token"]
    assert main([*base, "add", "sam", "Claude Desktop", "--days", "30"]) == 0
    out = capsys.readouterr().out
    secret = next(line for line in out.splitlines() if line.startswith("plm_"))
    assert users.token_user(db, secret).username == "sam"
    assert main([*base, "add", "nobody", "x"]) == 1
    capsys.readouterr()
    assert main([*base, "list"]) == 0
    listed = capsys.readouterr().out
    assert "Claude Desktop" in listed and secret not in listed
    token_id = users.tokens(db, "sam").tokens[0].id
    assert main([*base, "revoke", token_id]) == 0
    assert users.token_user(db, secret) is None


def test_the_light_address_is_held_to_the_same_sign_in_and_roles(served, db):
    """0.48.0: /mcp/lite reaches every tool through three; the token, the
    role, the switch for builds and whose name a change is under are the
    tool's own, as on /mcp."""
    lite = "/mcp/lite"
    assert served.post(lite, json={}).status_code == 401
    viewer = _token(db, "vera", "viewer").secret
    operator = _token(db, "sam", "operator").secret
    ahu = {"name": "AHU-1", "brick_class": "brick:Equipment"}

    status, answer, _ = _call(served, viewer, "read_tool", {"name": "status"}, path=lite)
    assert status == 200 and "by_class" in answer
    _, answer, _ = _call(served, viewer, "find_tool", {"query": "add_equipment"}, path=lite)
    assert answer["found"][0]["name"] == "add_equipment"
    add = {"name": "add_equipment", "arguments": ahu}
    assert "cannot use add_equipment" in _call(served, viewer, "use_tool", add, path=lite)[2]
    assert "needs admin" in _call(served, operator, "use_tool", {"name": "migrate"}, path=lite)[2]

    assert _call(served, operator, "use_tool", add, path=lite)[1]["committed"] is False
    go = {"name": "add_equipment", "arguments": {**ahu, "commit": True}}
    assert "builds over MCP are turned off" in _call(served, operator, "use_tool", go, path=lite)[2]
    ops.set_mcp_builds(db, True)
    assert _call(served, operator, "use_tool", go, path=lite)[1]["committed"] is True
    with db.cursor() as cur:
        cur.execute("select edited_by from operator_edit where action = 'create'")
        assert [r[0] for r in cur.fetchall()] == ["sam (MCP)"]
    db.rollback()
    # a path on the host is refused through the light address too
    load = {"name": "load_locations", "arguments": {"file": "/etc/passwd"}}
    assert "refused" in _call(served, operator, "use_tool", load, path=lite)[2]
