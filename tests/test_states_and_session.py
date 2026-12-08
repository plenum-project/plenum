"""0.17.1: the app can tell "signed out" from "cannot reach Plenum", the
Settings help matches its screen, and a list of types nobody has typed into
is in alphabetical order."""

import re
from pathlib import Path

from fastapi.testclient import TestClient

from plenum import ops
from plenum.db import connect
from plenum.ops import users
from plenum.web import build_app, required_role
from tests.conftest import TEST_URL, signed_in


def _last_seen(username: str):
    conn = connect(TEST_URL)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "select s.last_seen_at from plenum.user_session s "
                "join plenum.app_user u on u.id = s.user_id where u.username = %s",
                (username,),
            )
            return cur.fetchone()[0]
    finally:
        conn.close()


def test_ping_needs_no_session_and_says_nothing(db):
    assert required_role("GET", "/api/ping") is None
    anyone = TestClient(build_app(TEST_URL))
    assert anyone.get("/api/ping").json() == {"ok": True}
    assert anyone.get("/api/auth/me").status_code == 401  # everything else still needs one


def test_ping_does_not_keep_a_session_alive_and_me_does(db):
    """An open tab asks /api/ping while Plenum is unreachable. If that counted
    as activity, a forgotten tab would never be signed out."""
    c = signed_in(build_app(TEST_URL), username="idle")
    conn = connect(TEST_URL)
    try:
        with conn.cursor() as cur:
            cur.execute(
                "update plenum.user_session set last_seen_at = now() - interval '5 minutes'"
            )
        conn.commit()
    finally:
        conn.close()
    before = _last_seen("idle")
    assert c.get("/api/ping").status_code == 200
    assert _last_seen("idle") == before
    assert c.get("/api/auth/me").status_code == 200
    assert _last_seen("idle") > before


def test_me_says_how_long_a_session_lasts_without_activity(db):
    c = signed_in(build_app(TEST_URL), role="viewer")
    me = c.get("/api/auth/me").json()
    assert me["role"] == "viewer"
    assert me["idle_hours"] == int(users.IDLE.total_seconds() // 3600) == 12


def test_types_are_alphabetical_until_something_is_typed(db):
    untyped = [c.label for c in ops.brick_classes(db, "Location", None, 200).classes]
    assert len(untyped) > 10
    firsts = [label[0].casefold() for label in untyped]
    assert firsts == sorted(firsts)  # A to Z, whatever the database's collation
    assert [len(x) for x in untyped] != sorted(len(x) for x in untyped)  # not by length
    typed = [c.label for c in ops.brick_classes(db, "Location", "room", 40).classes]
    assert typed and [len(x) for x in typed] == sorted(len(x) for x in typed)  # shortest first


def test_the_settings_help_names_only_controls_the_screen_has():
    """As for the other pages: the help cannot drift from the screen unnoticed."""
    root = Path(__file__).resolve().parents[1]
    page = "".join((root / "ui/src" / f).read_text() for f in ("pages/Settings.tsx", "App.tsx"))
    page = re.sub(r"\s+", " ", page)
    doc = ops.help("settings")
    assert doc.title == "Settings"
    for name in set(re.findall(r"\*\*([^*]+)\*\*", doc.text)):
        assert name in page, f"help mentions {name!r}; the Settings page has no such control"
    assert ("settings", "Settings") in [(t.topic, t.title) for t in ops.help().topics]


def test_settings_and_publish_carry_no_paragraph_of_instructions():
    """The explaining is in Help (and the agent reads it there): the screens
    stay controls and state."""
    root = Path(__file__).resolve().parents[1] / "ui/src/pages"
    for f in ("Settings.tsx", "Publish.tsx"):
        assert 'className="sub"' not in (root / f).read_text(), f


# --- 0.17.3: connecting a client -------------------------------------------------


def _mcp(client, headers=None):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}, headers=headers)


def test_a_refused_connection_says_why_and_is_kept_in_memory_only(db):
    from plenum.mcp_server import REFUSAL_REASONS, REFUSALS

    REFUSALS.clear()
    app = build_app(TEST_URL)
    anyone = TestClient(app)
    cases = [
        (None, "no-header"),
        ({"authorization": "plm_abc"}, "not-bearer"),
        ({"authorization": "Bearer sk-not-ours"}, "not-a-token"),
        ({"authorization": "Bearer plm_never-was-a-token"}, "refused"),
    ]
    for headers, why in cases:
        r = _mcp(anyone, headers)
        assert r.status_code == 401
        assert REFUSAL_REASONS[why] in r.json()["detail"]  # the client can show the reason
    assert [x["why"] for x in REFUSALS] == [why for _, why in cases]
    assert all(set(x) == {"at", "ip", "why"} for x in REFUSALS)  # never what was sent
    with db.cursor() as cur:  # and nothing in the database to fill up
        cur.execute("select count(*) from auth_event where action = 'token-refused'")
        assert cur.fetchone()[0] == 0
    for _ in range(300):
        _mcp(anyone)
    assert len(REFUSALS) == REFUSALS.maxlen


def test_the_tokens_card_shows_refusals_from_your_own_address_and_an_admin_all(db):
    from datetime import UTC, datetime

    from plenum.mcp_server import REFUSALS

    REFUSALS.clear()
    now = datetime.now(UTC)
    REFUSALS.append({"at": now, "ip": "testclient", "why": "no-header"})
    REFUSALS.append({"at": now, "ip": "203.0.113.9", "why": "refused"})
    app = build_app(TEST_URL)
    mine = signed_in(app, role="viewer").get("/api/auth/connect").json()
    assert [r["reason"] for r in mine["refused"]] == ["no token was sent"]
    everything = signed_in(app, role="admin").get("/api/auth/connect").json()
    assert len(everything["refused"]) == 2
    assert TestClient(app).get("/api/auth/connect").status_code == 401
    REFUSALS.clear()


def test_the_certificate_authority_is_served_only_if_it_is_only_certificates(
    db, tmp_path, monkeypatch
):
    import plenum.web as web

    monkeypatch.setattr(web, "CADDY_LOCAL_CA", tmp_path / "absent.crt")
    cert = "-----BEGIN CERTIFICATE-----\nMIIB\n-----END CERTIFICATE-----\n"
    good = tmp_path / "ca.crt"
    good.write_text(cert)
    with_key = tmp_path / "bundle.pem"
    key = "PRIVATE " + "KEY"  # spelled in two parts: this file holds no key
    with_key.write_text(cert + f"-----BEGIN {key}-----\nMIIE\n-----END {key}-----\n")
    c = signed_in(build_app(TEST_URL), role="viewer")

    monkeypatch.delenv("PLENUM_CA_FILE", raising=False)
    assert c.get("/api/auth/connect").json()["ca"] is False
    assert c.get("/api/auth/ca.crt").status_code == 404

    monkeypatch.setenv("PLENUM_CA_FILE", str(with_key))
    assert c.get("/api/auth/connect").json()["ca"] is False  # a key is never handed out
    assert c.get("/api/auth/ca.crt").status_code == 404

    monkeypatch.setenv("PLENUM_CA_FILE", str(good))
    assert c.get("/api/auth/connect").json()["ca"] is True
    r = c.get("/api/auth/ca.crt")
    assert r.status_code == 200 and r.text == cert
    assert "plenum-ca.crt" in r.headers["content-disposition"]
    assert TestClient(build_app(TEST_URL)).get("/api/auth/ca.crt").status_code == 401


def test_the_help_quotes_the_refusal_reasons_as_plenum_words_them():
    from plenum.mcp_server import REFUSAL_REASONS

    text = ops.help("settings").text
    for phrase in (
        "no token was sent",
        "does not start with the word Bearer",
        "not a Plenum token",
        "not recognised, or is revoked or expired",
    ):
        assert phrase in text
        assert any(phrase in reason for reason in REFUSAL_REASONS.values()), phrase
    # the steps a person follows come before anything about what can go wrong
    assert text.index("1. On the Access tokens card") < text.index("If it does not connect")
