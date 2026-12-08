"""0.25.0: Alerts (docs/alerts.md). A Diagnostics warning is told once when it
has stood, once when it is gone, to the places an admin set, and never with
a secret shown."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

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
    assert cfg.problems() == ["email has people to send to and no mail server"]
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
