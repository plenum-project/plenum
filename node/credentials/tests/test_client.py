"""Against a stand-in for Plenum's node route on loopback."""

from __future__ import annotations

import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from plenum_node_credentials import (
    CredentialClient,
    CredentialDenied,
    CredentialError,
    CredentialUnavailable,
    parse_ref,
)

TOKEN = "pln_test-token"


class FakePlenum:
    def __init__(self):
        self.secret = "pw-1"
        self.calls: list[str] = []
        self.fail_next = 0  # answer 503 this many times
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                outer.calls.append(self.path)
                if outer.fail_next:
                    outer.fail_next -= 1
                    return self._send(503, {"detail": "starting"})
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(403, {"detail": "not allowed"})
                name = self.path.rsplit("/", 1)[-1]
                if name != "lakeside":
                    return self._send(403, {"detail": "not allowed"})
                self._send(
                    200,
                    {"name": name, "kind": "login", "username": "ops", "secret": outer.secret},
                )

            def _send(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def plenum():
    p = FakePlenum()
    yield p
    p.server.shutdown()


def test_get_fetches_once_and_keeps_it_in_memory(plenum):
    c = CredentialClient(plenum.url, TOKEN)
    a = c.get("secret://plenum/lakeside")
    b = c.get("lakeside")
    assert (a.username, a.secret) == ("ops", "pw-1") and a is b
    assert plenum.calls == ["/api/node/credentials/lakeside"]


def test_the_secret_never_shows_in_a_repr(plenum):
    cred = CredentialClient(plenum.url, TOKEN).get("lakeside")
    assert "pw-1" not in repr(cred) and "pw-1" not in str(cred)


def test_refresh_picks_up_a_replaced_secret_but_not_in_a_burst(plenum):
    c = CredentialClient(plenum.url, TOKEN, min_refresh_s=0)
    c.get("lakeside")
    plenum.secret = "pw-2"
    assert c.refresh("lakeside").secret == "pw-2"
    slow = CredentialClient(plenum.url, TOKEN, min_refresh_s=3600)
    slow.get("lakeside")
    plenum.secret = "pw-3"
    assert slow.refresh("lakeside").secret == "pw-2"  # throttled: cached


def test_denied_is_final(plenum):
    with pytest.raises(CredentialDenied):
        CredentialClient(plenum.url, "pln_wrong").get("lakeside")
    with pytest.raises(CredentialDenied):
        CredentialClient(plenum.url, TOKEN).get("someone-elses")
    assert len(plenum.calls) == 2  # no retries on a refusal


def test_unavailable_is_retried_then_reported(plenum):
    plenum.fail_next = 1
    assert CredentialClient(plenum.url, TOKEN, attempts=2).get("lakeside").secret == "pw-1"
    plenum.fail_next = 5
    with pytest.raises(CredentialUnavailable):
        CredentialClient(plenum.url, TOKEN, attempts=2).get("lakeside")


def test_unreachable_is_unavailable():
    with pytest.raises(CredentialUnavailable):
        CredentialClient("http://127.0.0.1:9", TOKEN, attempts=1, timeout=1).get("lakeside")


def test_plain_http_only_to_loopback():
    with pytest.raises(ValueError, match="https"):
        CredentialClient("http://10.0.0.5", TOKEN)
    CredentialClient("http://localhost:8420", TOKEN)
    CredentialClient("https://10.0.0.5", TOKEN)


def test_token_file_must_be_private(tmp_path, plenum):
    f = tmp_path / "plenum-node-token"
    f.write_text(TOKEN + "\n")
    os.chmod(f, 0o644)
    with pytest.raises(CredentialError, match="readable by others"):
        CredentialClient(plenum.url, token_file=f)
    os.chmod(f, 0o600)
    assert CredentialClient(plenum.url, token_file=f).get("lakeside").secret == "pw-1"


def test_from_environment_finds_the_token(tmp_path, monkeypatch, plenum):
    home = tmp_path / "volttron"
    home.mkdir()
    tok = home / "plenum-node-token"
    tok.write_text(TOKEN)
    os.chmod(tok, 0o600)
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    monkeypatch.delenv("PLENUM_NODE_TOKEN_FILE", raising=False)
    monkeypatch.setenv("VOLTTRON_HOME", str(home))
    monkeypatch.setenv("PLENUM_URL", plenum.url)
    assert CredentialClient.from_environment().get("lakeside").username == "ops"

    sysd = tmp_path / "creds"
    sysd.mkdir()
    (sysd / "plenum-node-token").write_text(TOKEN)  # systemd's copy: no mode check
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(sysd))
    assert CredentialClient.from_environment().get("lakeside").secret == "pw-1"


def test_parse_ref():
    assert parse_ref("secret://plenum/lakeside") == "lakeside"
    assert parse_ref(" lakeside ") == "lakeside"
    for bad in ("vault://kv/x", "", "secret://plenum/a/b"):
        with pytest.raises(ValueError):
            parse_ref(bad)
