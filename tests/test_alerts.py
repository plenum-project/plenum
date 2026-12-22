"""0.25.0: Alerts (docs/alerts.md). A Diagnostics warning is told once when it
has stood, once when it is gone, to the places an admin set, and never with
a secret shown."""

from __future__ import annotations

import datetime as dt
import io
import json
import smtplib
import socket
import sys
import urllib.error
from pathlib import Path

import pytest

from plenum import settings
from plenum.ops import alerts
from plenum.ops import diagnostics as diag
from plenum.web import build_app, required_role

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TEST_URL, signed_in  # noqa: E402

NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.UTC)
GB = 2**30
OK = {
    "host": "plenum-1",
    "os": "Linux 6",
    "cores": 4,
    "cpu": 20.0,
    "mem_total": 8 * GB,
    "mem_used": 2 * GB,
    "disks": {"/": {"total": 100 * GB, "used": 40 * GB}},
}
FULL = {**OK, "disks": {"/": {"total": 100 * GB, "used": 91 * GB}}}
CFG = alerts.Config(webhook_url="https://hooks.example.org/T0/secret-part")


class Box:
    """Stands in for the webhook and the mail server."""

    def __init__(self, fail: bool = False):
        self.got: list[list[alerts.Notice]] = []
        self.fail = fail

    def __call__(self, cfg, notices):
        if self.fail:
            raise RuntimeError("the webhook answered 500 Server Error")
        self.got.append(list(notices))

    @property
    def events(self):
        return [(n.event, n.warning_id) for batch in self.got for n in batch]


def _run(db, minutes, host, start, box, cfg=CFG):
    """`minutes` minutes of collecting and checking, starting at `start`."""
    at = start
    for i in range(minutes):
        at = start + dt.timedelta(minutes=i)
        assert diag.collect(db, now=at, host=host).ok
        alerts.check(db, now=at, cfg=cfg, senders={"webhook": box, "email": box})
    return at + dt.timedelta(minutes=1)


def test_a_warning_is_told_once_when_it_has_stood_and_once_when_it_is_gone(db):
    box = Box()
    at = _run(db, 4, FULL, NOW, box)
    assert box.events == []  # held: a disk that dips over its line for a minute is not news
    at = _run(db, 6, FULL, at, box)
    assert box.events == [("started", "host/disk:/")]
    assert "91% full" in box.got[0][0].text
    at = _run(db, 30, FULL, at, box)
    assert len(box.events) == 1  # it still stands; nothing is repeated
    at = _run(db, 4, OK, at, box)
    assert len(box.events) == 1  # gone for less than the hold
    _run(db, 4, OK, at, box)
    assert box.events == [("started", "host/disk:/"), ("ended", "host/disk:/")]
    shown = alerts.alerts(db, CFG).recent
    assert [(r.state, r.told) for r in shown] == [("ended", "start and end sent")]


def test_a_warning_that_goes_away_within_the_hold_leaves_nothing(db):
    box = Box()
    at = _run(db, 3, FULL, NOW, box)
    _run(db, 8, OK, at, box)
    assert box.events == []
    assert alerts.alerts(db, CFG).recent == []


def test_a_send_that_fails_is_tried_again_then_given_up_and_shown(db):
    bad = Box(fail=True)
    at = _run(db, 7, FULL, NOW, bad)
    row = alerts.alerts(db, CFG).recent[0]
    assert row.told == "not sent yet: trying again" and "500" in row.error
    good = Box()
    at = _run(db, 1, FULL, at, good)
    assert good.events == [("started", "host/disk:/")]
    assert alerts.alerts(db, CFG).recent[0].told == "start sent"
    # and one that never gets through stops after MAX_TRIES
    at = _run(db, 14, OK, at, Box(fail=True))
    row = alerts.alerts(db, CFG).recent[0]
    assert row.state == "ended" and "gave up" in row.told
    with db.cursor() as cur:
        cur.execute("select tries from alert")
        assert cur.fetchone()[0] == alerts.MAX_TRIES
    db.rollback()


def test_with_nowhere_to_send_the_alert_is_still_kept_and_says_so(db):
    box = Box()
    _run(db, 7, FULL, NOW, box, cfg=alerts.Config())
    assert box.events == []
    row = alerts.alerts(db, alerts.Config()).recent[0]
    assert row.state == "standing" and row.told == "not sent: nowhere to send to"


def test_what_a_webhook_receives():
    n = alerts.Notice("started", "host/disk:/", "disk / on the Plenum host is 91% full", NOW)
    cfg = alerts.Config(webhook_url="https://x.example", public_url="https://plenum.example.org")
    body = alerts.payload(cfg, [n])
    assert body["text"].startswith("Started: disk / on the Plenum host is 91% full")
    assert body["url"] == "https://plenum.example.org/diagnostics"
    assert body["alerts"] == [
        {
            "event": "started",
            "id": "host/disk:/",
            "text": "disk / on the Plenum host is 91% full",
            "since": "2026-12-07T12:00:00+00:00",
        }
    ]


def test_the_config_is_read_from_the_secrets_file_and_half_set_email_is_named(tmp_path):
    env = {
        "PLENUM_ALERT_EMAIL_TO": "a@example.org, b@example.org",
        "PLENUM_SMTP_SECURITY": "ssl",
    }
    cfg = alerts.config(env)
    assert cfg.email_to == ["a@example.org", "b@example.org"] and cfg.smtp_port == 465
    assert not cfg.any
    assert cfg.problems() == ["there are people to send to, and no way to send email is picked"]
    assert alerts.test(cfg).problems == cfg.problems()
    assert "nowhere to send to" in alerts.test(alerts.Config()).problems[0]


def test_a_test_goes_to_each_place_and_says_which_failed():
    cfg = alerts.Config(
        webhook_url="https://x.example", email_to=["a@example.org"], smtp_host="mail.example.org"
    )
    good, bad = Box(), Box(fail=True)
    r = alerts.test(cfg, senders={"webhook": good, "email": bad})
    assert r.sent_to == ["webhook"] and len(r.problems) == 1 and r.problems[0].startswith("email")
    assert good.events == [("test", "test")]


def test_the_page_never_shows_the_webhooks_address_or_the_mail_password(db, tmp_path, monkeypatch):
    monkeypatch.setenv(settings.SECRETS_FILE_VAR, str(tmp_path / "secrets.env"))
    for key, _ in settings.ALERT_FIELDS:
        monkeypatch.delenv(key, raising=False)
    client = signed_in(build_app(TEST_URL), role="admin")
    typed = "hunter2-" * 2  # what an admin types as the mail password
    r = client.put(
        "/api/diagnostics/alerts",
        json={
            "PLENUM_ALERT_WEBHOOK_URL": "https://hooks.example.org/T0/secret-part",
            "PLENUM_ALERT_EMAIL_TO": "a@example.org",
            "PLENUM_SMTP_HOST": "mail.example.org",
            "PLENUM_SMTP_PASSWORD": typed,
        },
    )
    assert r.status_code == 200, r.text
    text = client.get("/api/diagnostics/alerts").text
    assert "secret-part" not in text and "hunter2" not in text
    got = client.get("/api/diagnostics/alerts").json()
    assert got["webhook"] == "hooks.example.org" and got["email_to"] == ["a@example.org"]
    assert client.put("/api/diagnostics/alerts", json={"PLENUM_LLM_MODEL": "x"}).status_code == 400
    assert required_role("GET", "/api/diagnostics/alerts") == "admin"
    assert required_role("POST", "/api/diagnostics/alerts/test") == "admin"
    viewer = signed_in(build_app(TEST_URL), role="viewer", username="vi")
    assert viewer.get("/api/diagnostics/alerts").status_code == 403


# --- the ways to send email (0.47.0) ---

M365 = alerts.Config(
    email_to=["a@example.org", "b@example.org"],
    send_by="microsoft365",
    m365_tenant="tenant-1",
    m365_client_id="app-1",
    m365_client_secret="shh",  # pragma: allowlist secret
    m365_sender="plenum@example.org",
)


class Microsoft:
    """Stands in for the sign-in and Graph: answers, or refuses as they do."""

    def __init__(self, login=None, send=None):
        self.asked, self.login, self.send = [], login, send

    def __call__(self, req, timeout=None):
        self.asked.append(req)
        refuse = self.login if "oauth2" in req.full_url else self.send
        if isinstance(refuse, Exception):
            raise refuse
        if refuse:
            code, body = refuse
            raise urllib.error.HTTPError(
                req.full_url, code, "no", {}, io.BytesIO(json.dumps(body).encode())
            )
        return io.BytesIO(b'{"access_token": "tok"}' if "oauth2" in req.full_url else b"")


def test_email_through_microsoft_365(monkeypatch):
    ms = Microsoft()
    monkeypatch.setattr(alerts.urllib.request, "urlopen", ms)
    assert M365.problems() == [] and alerts.test(M365).sent_to == ["email"]
    login, send = ms.asked
    assert login.full_url == "https://login.microsoftonline.com/tenant-1/oauth2/v2.0/token"
    assert b"client_credentials" in login.data and b"client_secret=shh" in login.data
    assert send.full_url == "https://graph.microsoft.com/v1.0/users/plenum@example.org/sendMail"
    assert send.get_header("Authorization") == "Bearer tok"
    body = json.loads(send.data)
    to = [r["emailAddress"]["address"] for r in body["message"]["toRecipients"]]
    assert to == ["a@example.org", "b@example.org"]
    assert "test alert" in body["message"]["subject"]


@pytest.mark.parametrize(
    ("login", "send", "says"),
    [
        ((401, {"error_description": "AADSTS7000215: Invalid client secret"}), None, "Value"),
        ((401, {"error_description": "AADSTS7000222: expired"}), None, "expired"),
        ((400, {"error_description": "AADSTS700016: no app"}), None, "Application ID"),
        ((400, {"error_description": "AADSTS90002: no tenant"}), None, "Tenant ID"),
        (None, (403, {"error": {"code": "ErrorAccessDenied", "message": "no"}}), "Mail.Send"),
        (None, (404, {"error": {"code": "ErrorInvalidUser", "message": "no"}}), "no mailbox"),
        (urllib.error.URLError("timed out"), None, "can't reach Microsoft 365"),
    ],
)
def test_microsoft_365_says_why_in_words(monkeypatch, login, send, says):
    monkeypatch.setattr(alerts.urllib.request, "urlopen", Microsoft(login, send))
    r = alerts.test(M365)
    assert not r.ok and says in r.problems[0] and "shh" not in r.problems[0]


@pytest.mark.parametrize(
    ("exc", "says"),
    [
        (TimeoutError("timed out"), "can't reach your mail server (mail.example.org, port 587)"),
        (socket.gaierror(-2, "unknown"), "finds no mail server named mail.example.org"),
        (smtplib.SMTPAuthenticationError(535, b"no"), "user name or password"),
        (smtplib.SMTPNotSupportedError("no"), "does not offer STARTTLS"),
        (smtplib.SMTPSenderRefused(550, b"no", "x@example.org"), "will not send from x@"),
    ],
)
def test_a_mail_server_says_why_in_words(monkeypatch, exc, says):
    def refuse(*_a, **_kw):
        raise exc

    monkeypatch.setattr(alerts.smtplib, "SMTP", refuse)
    cfg = alerts.Config(email_to=["a@example.org"], smtp_host="mail.example.org")
    assert says in alerts.test(cfg).problems[0]


def test_the_way_picked_decides_and_an_older_install_keeps_its_own():
    old = alerts.config(
        {
            "PLENUM_ALERT_EMAIL_TO": "a@example.org",
            "PLENUM_SMTP_HOST": "mail.example.org",
            "PLENUM_ALERT_WEBHOOK_URL": "https://x.example",
        }
    )
    assert old.way == "mail-server" and old.email and old.problems() == []
    # picking the webhook keeps the mail settings and sends no email
    old.send_by = "webhook"
    assert old.way == "webhook" and not old.email and old.any and old.problems() == []
    # picking Microsoft 365 names what it still needs
    old.send_by = "microsoft365"
    assert not old.email
    assert old.problems() == [
        "Microsoft 365 still needs: Tenant ID, Application ID, Client secret, Send as"
    ]
    old.send_by = "pigeon"
    assert "one of: mail-server, microsoft365, webhook" in old.problems()[0]
