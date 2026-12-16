"""Sign-in over HTTP: every API route needs a session; roles are enforced."""

from __future__ import annotations

import re

from fastapi.testclient import TestClient

from plenum.ops import users
from plenum.web import SESSION_COOKIE, build_app, required_role
from tests.conftest import TEST_PASSWORD, TEST_URL, signed_in

# /api/ping (0.17.1) answers "is Plenum reachable?" and nothing else: it reads
# nothing and touches no session (tests/test_states_and_session.py).
# /api/node/config (0.18.0) is a node's, by its node token: without one it
# answers 403 (tests/test_node_sync.py), as the node's login route does.
# /api/node/status (0.24.0) is the same: a node's, by its node token, 403
# without one (tests/test_diagnostics.py).
PUBLIC = {
    "/api/auth/login",
    "/api/node/credentials/{name}",
    "/api/node/config",
    "/api/node/status",
    # a sync source's sender: these check its token (tests/test_sync.py)
    "/api/sync/wanted",
    "/api/sync/points",
    "/api/sync/samples",
    "/api/sync/past",
    "/api/ping",
}


def test_every_api_route_refuses_without_a_session(db):
    app = build_app(TEST_URL)
    c = TestClient(app)
    checked = 0
    for route in app.routes:
        path = getattr(route, "path", "")
        if not path.startswith("/api/") or path in PUBLIC:
            continue
        url = re.sub(r"\{[^}]+\}", "x", path)
        for method in getattr(route, "methods", set()) - {"HEAD", "OPTIONS"}:
            r = c.request(method, url, json={})
            assert r.status_code == 401, f"{method} {path} answered {r.status_code}"
            checked += 1
    assert checked > 60


def test_sign_in_sets_a_strict_httponly_cookie(db):
    users.add_user(db, "sam", TEST_PASSWORD, "admin")
    c = TestClient(build_app(TEST_URL), base_url="https://plenum.test")
    r = c.post("/api/auth/login", json={"username": "sam", "password": TEST_PASSWORD})
    assert r.status_code == 200
    assert r.json() == {"username": "sam", "role": "admin", "idle_hours": 12}
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie and "secure" in cookie
    assert c.get("/api/auth/me").json()["username"] == "sam"
    assert c.post("/api/auth/logout").status_code == 200
    assert c.get("/api/status").status_code == 401


def test_wrong_password_401_then_throttled_429(db):
    users.add_user(db, "sam", TEST_PASSWORD, "admin")
    c = TestClient(build_app(TEST_URL))
    for _ in range(users.MAX_FAILS_USER):
        assert (
            c.post("/api/auth/login", json={"username": "sam", "password": "nope"}).status_code
            == 401
        )
    r = c.post("/api/auth/login", json={"username": "sam", "password": TEST_PASSWORD})
    assert r.status_code == 429
    assert SESSION_COOKIE not in c.cookies


def test_roles(db):
    app = build_app(TEST_URL)
    viewer = signed_in(app, "viewer")
    assert viewer.get("/api/status").status_code == 200
    assert viewer.get("/api/credentials").status_code == 200
    assert (
        viewer.post("/api/edit", json={"action": "rename", "target": "x", "name": "y"}).status_code
        == 403
    )
    assert (
        viewer.post(
            "/api/auth/password", json={"current_password": "x", "new_password": "y"}
        ).status_code
        == 200
    )

    operator = signed_in(app, "operator")
    r = operator.post("/api/edit", json={"action": "rename", "target": "x", "name": "y"})
    assert r.status_code in (200, 400)  # allowed; 400 only because "x" does not exist
    for method, url in [
        ("POST", "/api/nodes"),
        ("PUT", "/api/settings/agent"),
        ("GET", "/api/users"),
        ("POST", "/api/users"),
    ]:
        assert operator.request(method, url, json={}).status_code == 403, url
    # credentials are a data source's (0.6.2): an operator manages them and
    # reads their activity; a viewer sees names only
    assert operator.get("/api/credentials/events").status_code == 200
    assert operator.post("/api/credentials", json={}).status_code == 422  # allowed; empty body
    assert viewer.get("/api/credentials/events").status_code == 403
    assert viewer.post("/api/credentials", json={}).status_code == 403

    admin = signed_in(app, "admin")
    assert admin.get("/api/users").status_code == 200
    r = admin.post(
        "/api/users", json={"username": "pat", "password": "a long enough one", "role": "viewer"}
    )
    assert r.json()["committed"]
    assert admin.put("/api/users/pat", json={"role": "operator"}).json()["committed"]
    assert "pat" in {u["username"] for u in admin.get("/api/users").json()["users"]}


def test_cross_origin_writes_are_refused(db):
    c = signed_in(build_app(TEST_URL))
    evil = c.post("/api/auth/logout", headers={"origin": "https://evil.example"})
    assert evil.status_code == 403
    same = c.post("/api/auth/logout", headers={"origin": "http://testserver"})
    assert same.status_code == 200


def test_policy_table():
    assert required_role("GET", "/") is None and required_role("GET", "/assets/x.js") is None
    assert required_role("POST", "/api/auth/login") is None
    assert required_role("GET", "/api/node/credentials/bf") is None
    assert required_role("GET", "/api/tree") == "viewer"
    assert required_role("POST", "/api/agent/chat") == "operator"
    assert required_role("POST", "/api/connections/import") == "operator"
    assert required_role("PUT", "/api/connections/1") == "operator"
    assert required_role("POST", "/api/credentials") == "operator"
    assert required_role("GET", "/api/credentials/events") == "operator"
    assert required_role("GET", "/api/credentials") == "viewer"
    assert required_role("DELETE", "/api/nodes/node1/tokens") == "admin"
    assert required_role("POST", "/api/nodes/node1/export-config") == "admin"
    assert required_role("POST", "/api/settings/agent/test") == "admin"
    assert required_role("GET", "/api/auth/events") == "admin"
    assert required_role("GET", "/api/docs") == "viewer"
