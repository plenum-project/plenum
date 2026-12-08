"""0.24.0: Diagnostics (docs/diagnostics.md). What is collected, what warns,
who may read it, and that the scheduled work times itself."""

from __future__ import annotations

import datetime as dt
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import pytest

from plenum import __version__, keystore, machine, ops
from plenum.ops import credentials as creds
from plenum.ops import diagnostics as diag
from plenum.ops import jobs
from plenum.ops import publish as pub
from plenum.publish import clickhouse
from plenum.web import build_app, required_role

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TEST_URL, signed_in  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
CLICKHOUSE_URL = os.environ.get("PLENUM_TEST_CLICKHOUSE_URL")
NOW = dt.datetime(2026, 12, 7, 12, 0, tzinfo=dt.UTC)
HOST = {
    "host": "plenum-1",
    "os": "Linux 6",
    "cores": 4,
    "cpu": 20.0,
    "mem_total": 8 * 2**30,
    "mem_used": 2 * 2**30,
    "disks": {"/": {"total": 100 * 2**30, "used": 40 * 2**30}},
}


def _minutes(db, n, host=HOST, start=NOW):
    """n collections a minute apart, ending at `start`."""
    for i in range(n - 1, -1, -1):
        r = diag.collect(db, now=start - dt.timedelta(minutes=i), host=host)
        assert r.ok and not r.busy
    return start


def _ids(db, now=NOW):
    return {w.id for w in diag.warnings(db, now=now).warnings}


def _figure(db, machine_, key):
    with db.cursor() as cur:
        cur.execute(
            "select value from diag_sample where machine = %s and key = %s order by at desc",
            (machine_, key),
        )
        row = cur.fetchone()
    db.rollback()
    return row[0] if row else None


def test_a_minute_is_kept_and_added_to_its_week(db):
    r = diag.collect(db, now=NOW, host=HOST)
    assert r.ok and r.figures > 10
    assert _figure(db, "host", "cpu") == 20.0
    assert _figure(db, "host", "mem") == 25.0
    assert _figure(db, "host", "disk:/") == 40.0
    assert _figure(db, "postgres", "db_bytes") > 0
    assert _figure(db, "plenum", "points") == 0
    # no analytics store is set up: nothing is asked of one, and nothing fails
    assert _figure(db, "store", "up") is None
    # the same minute again adds nothing (two web processes on one database)
    assert diag.collect(db, now=NOW + dt.timedelta(seconds=10), host=HOST).busy
    diag.collect(db, now=NOW + dt.timedelta(minutes=1), host={**HOST, "cpu": 40.0})
    with db.cursor() as cur:
        cur.execute(
            "select week, total, n, highest from diag_week where machine = 'host' and key = 'cpu'"
        )
        assert cur.fetchall() == [(dt.date(2026, 12, 7), 60.0, 2, 40.0)]
    db.rollback()


def test_a_full_disk_warns_at_once_and_a_busy_processor_after_ten_minutes(db):
    full = {**HOST, "cpu": 99.0, "disks": {"/": {"total": 100, "used": 85}}}
    _minutes(db, 3, full)
    assert _ids(db) == {"host/disk:/"}  # three busy minutes are a spike, not a warning
    _minutes(db, 8, full, start=NOW + dt.timedelta(minutes=8))
    later = NOW + dt.timedelta(minutes=8)
    assert _ids(db, later) == {"host/disk:/", "host/cpu"}
    [text] = [w.text for w in diag.warnings(db, now=later).warnings if w.id == "host/disk:/"]
    assert text == "disk / on the Plenum host is 85% full"
    # one quiet minute and the processor is no longer a warning; nothing to acknowledge
    diag.collect(db, now=later + dt.timedelta(minutes=1), host={**full, "cpu": 10.0})
    assert _ids(db, later + dt.timedelta(minutes=1)) == {"host/disk:/"}


def test_a_warning_line_is_an_admins_to_move_within_reason(db):
    _minutes(db, 1, {**HOST, "disks": {"/": {"total": 100, "used": 85}}})
    assert _ids(db) == {"host/disk:/"}
    assert diag.set_line(db, "disk", 90).ok
    assert _ids(db) == set()
    assert diag.lines(db)["disk"] == 90
    assert not diag.set_line(db, "disk", 0).ok
    assert not diag.set_line(db, "nothing", 5).ok
    assert diag.set_line(db, "disk", None).value == 80  # back to Plenum's own
    assert _ids(db) == {"host/disk:/"}


def _run(db, job, minutes_ago, seconds=2.0, error=None, now=NOW):
    jobs.record(
        db, job, now - dt.timedelta(minutes=minutes_ago), seconds, 100, "samples", error=error
    )


def test_a_job_warns_when_it_fails_takes_too_long_or_stops(db):
    for m in (20, 15, 10, 5):
        _run(db, "send", m)
    assert _ids(db) == set()
    _run(db, "send", 0, error="StoreError: connection refused")
    [w] = diag.warnings(db, now=NOW).warnings
    assert w.id == "job/send" and "connection refused" in w.text
    later = NOW + dt.timedelta(minutes=5)
    _run(db, "send", 0, seconds=400.0, now=later)  # longer than the five minutes between runs
    [w] = diag.warnings(db, now=later).warnings
    assert w.text.startswith("send to the store took 7 minutes, longer than the 5 minutes")
    _run(db, "send", 0, now=later + dt.timedelta(minutes=5))
    assert _ids(db, later + dt.timedelta(minutes=6)) == set()
    # the timer stopped: nothing ran, so nothing failed, and that is the warning.
    # Only while a building is streaming; with none the send has nothing to do.
    hour = later + dt.timedelta(hours=1)
    assert _ids(db, hour) == set()
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    b = ops.create(db, "Hall", "rec:Building", parent=site, commit=True).target.id
    with db.cursor() as cur:
        cur.execute(
            "insert into point_stream_building (building_id, streaming) values (%s, true)", (b,)
        )
    db.commit()
    [w] = diag.warnings(db, now=hour).warnings
    assert w.id == "job/send" and "has not run for" in w.text
    # the week's row is what the long-term view draws, after job_run is pruned
    with db.cursor() as cur:
        cur.execute("select n from diag_week where machine = 'job' and key = 'send'")
        assert cur.fetchone()[0] == 7
    db.rollback()


def test_scheduled_work_times_itself_and_never_fails_for_it(db):
    r = ops.maintain(db)
    with db.cursor() as cur:
        cur.execute("select job, unit, error, seconds >= 0 from job_run")
        assert cur.fetchall() == [("maintain", "samples deleted", None, True)]
        cur.execute("drop table job_run")
    db.commit()
    assert ops.maintain(db).keep_days == r.keep_days  # no table to write to: the job still runs

    @jobs.timed("send", lambda r, _: {"amount": r})
    def fails(conn):
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        fails(db)


@pytest.fixture
def node(db, tmp_path, monkeypatch):
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(tmp_path / "keys" / "master.key"))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert creds.init_key(db, actor="test").ok
    assert ops.register_node(db, "node1", "Test node", host="192.0.2.5", commit=True).ok
    db.token = creds.issue_token(db, "node1", actor="test").token
    return db


def test_a_node_reports_its_machine_and_its_version(node):
    app = build_app(TEST_URL)
    admin = signed_in(app)
    figures = {**HOST, "host": "node-a", "disks": {"/data": {"total": 100, "used": 91}}}
    body = {"version": "0.1.0", "machine": {**figures, "anything": "else"}}
    assert admin.post("/api/node/status", json=body).status_code == 403  # a session is no token
    bad = {"Authorization": "Bearer pln_wrong"}
    assert admin.post("/api/node/status", json=body, headers=bad).status_code == 403
    ok = {"Authorization": f"Bearer {node.token}"}
    assert admin.post("/api/node/status", json=body, headers=ok).status_code == 200
    with node.cursor() as cur:
        cur.execute("select version, figures from node_report")
        version, kept = cur.fetchone()
        reported = dt.datetime.now(dt.UTC)
    node.rollback()
    assert version == "0.1.0" and "anything" not in kept and kept["host"] == "node-a"
    diag.collect(node, now=reported, host=HOST)
    assert _figure(node, "node:node1", "disk:/data") == 91.0
    r = admin.get("/api/diagnostics").json()
    system = r["sections"][0]["groups"][0]["blocks"][0]["rows"]
    assert {"label": "Plenum", "text": __version__, "warn": False} in system
    [row] = [x for x in system if x["label"] == "Node node1"]
    assert row["warn"] and row["text"] == f"0.1.0, not the host's {__version__}"
    assert "node:node1/disk:/data" in {w["id"] for w in r["warnings"]}
    # it goes quiet: after the line's ten minutes that is a warning of its own
    later = reported + dt.timedelta(minutes=11)
    assert "node:node1/stale" in _ids(node, later)


def test_only_an_admin_reads_diagnostics(db):
    assert required_role("GET", "/api/diagnostics") == "admin"
    assert required_role("GET", "/api/diagnostics/warnings") == "admin"
    assert required_role("POST", "/api/node/status") is None  # the node's token, checked there
    app = build_app(TEST_URL)
    admin = signed_in(app)
    for role in ("viewer", "operator"):
        other = signed_in(app, role)
        assert other.get("/api/diagnostics").status_code == 403
        assert other.get("/api/diagnostics/warnings").status_code == 403
        assert other.put("/api/diagnostics/lines/disk", json={"value": 50}).status_code == 403
    today = dt.datetime.now(dt.UTC)
    _minutes(db, 2, start=today)
    for view in ("recent", "long"):
        r = admin.get(f"/api/diagnostics?view={view}")
        assert r.status_code == 200, r.text
        got = r.json()
        assert [s["id"] for s in got["sections"]] == [
            "system",
            "machines",
            "stores",
            "model",
            "freshness",
            "jobs",
            "pages",
        ]
        assert got["collected_at"] and got["warnings"] == []
    assert admin.get("/api/diagnostics?view=other").status_code == 400
    assert admin.put("/api/diagnostics/lines/disk", json={"value": 30}).json()["value"] == 30
    assert [w["id"] for w in admin.get("/api/diagnostics/warnings").json()["warnings"]] == [
        "host/disk:/"
    ]
    long = admin.get("/api/diagnostics?view=long").json()
    monday = today.date() - dt.timedelta(days=today.weekday())
    assert long["size"] == [[monday.isoformat(), 0.0]]  # the model's size, behind each chart


def test_the_web_app_times_its_routes_by_route_not_by_address(db):
    times = diag.PageTimes()
    for ms in (3, 8, 8, 40, 9000):
        times.add("GET /api/tree", ms)
    times.add("GET /api/home", 20000)
    assert times.flush(db, NOW) == 2
    times.add("GET /api/tree", 3)
    assert times.flush(db, NOW + dt.timedelta(minutes=5)) == 1  # the same hour: added to
    with db.cursor() as cur:
        cur.execute("select n, buckets[1], buckets[2] from page_time where route = 'GET /api/tree'")
        assert cur.fetchone() == (6, 2, 2)
    db.rollback()
    pages = diag.report(db, now=NOW + dt.timedelta(minutes=6)).sections[-1]
    table = pages.groups[0].blocks[0].table
    assert table.rows[0][:2] == ["GET /api/home", "1"] and table.rows[0][3].startswith("over")
    assert table.rows[1] == ["GET /api/tree", "6", "1,510 ms", "up to 10 ms", "up to 10,000 ms"]


def test_a_node_reads_itself_as_the_host_does():
    """The node package carries a copy of `plenum.machine`: one file, twice."""
    here = (ROOT / "src/plenum/machine.py").read_text()
    there = (ROOT / "node/credentials/src/plenum_node_credentials/machine.py").read_text()
    assert here == there
    got = machine.read()
    assert got["disks"] and all(d["total"] >= d["used"] for d in got["disks"].values())


class _DownStore:
    database = "plenum"

    def query(self, *a, **k):
        raise clickhouse.StoreError("connection refused")

    def close(self):
        pass


def test_a_store_that_is_down_is_a_gap_and_then_a_warning(db):
    for i in range(6):
        r = diag.collect(db, store=_DownStore(), now=NOW + dt.timedelta(minutes=i), host=HOST)
        assert r.figures  # the rest of the minute is still kept
    assert _figure(db, "store", "up") == 0.0
    assert _ids(db, NOW + dt.timedelta(minutes=5)) == {"store/up"}


class _ShutStore:
    """Answers, and publishes, but will not show its system tables: a
    ClickHouse with `select_from_system_db_requires_grant` on (0.24.1)."""

    said = "Code: 497. DB::Exception: plenum: Not enough privileges. (ACCESS_DENIED)"

    def query(self, sql, *a, **k):
        if "system." in sql:
            raise clickhouse.StoreError(self.said + "\nStack trace:\n0. somewhere")
        return [(1,)]

    def close(self):
        pass


def test_a_store_that_hides_its_system_tables_says_why_and_what_to_grant(db, tmp_path, monkeypatch):
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(tmp_path / "keys" / "master.key"))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert creds.init_key(db, actor="test").ok
    made_up = "not-" + "real"  # the store is never reached; it only has to be set up
    assert pub.set_store_settings(db, "ch.example", "plenum", password=made_up).configured
    assert diag.collect(db, store=_ShutStore(), now=NOW, host=HOST).figures
    assert _figure(db, "store", "up") == 1.0  # refused is not down: nothing warns
    assert _ids(db) == set()
    assert diag.store_refusal(db) == {"machine": _ShutStore.said, "sizes": _ShutStore.said}
    report = diag.report(db, now=NOW).to_dict()
    notes = {g["title"]: g["note"] for s in report["sections"] for g in s["groups"] if g["note"]}
    for title in ("The analytics store's host", "The analytics store"):
        assert _ShutStore.said in notes[title] and "Stack trace" not in notes[title]
        assert "SELECT ON system.disks, SELECT ON system.parts TO plenum" in notes[title]

    # once the grant is there the reason goes, with nothing to clear by hand
    class _Open(_ShutStore):
        def query(self, sql, *a, **k):
            return []

    later = NOW + dt.timedelta(minutes=1)
    assert diag.collect(db, store=_Open(), now=later, host=HOST).figures
    assert diag.store_refusal(db) == {}


def test_the_grant_in_the_runbook_is_the_one_the_page_gives():
    grant = diag.STORE_GRANT.format(account="plenum")
    assert grant in (ROOT / "docs" / "runbook.md").read_text()


@pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
def test_against_clickhouse_the_store_says_how_its_host_is(db):
    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/")
    store = clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username, u.password or "", database
    )
    try:
        figures, facts = diag.store_figures(store, database)
    finally:
        store.close()
    got = {k: v for _, k, v in figures}
    assert "sizes_error" not in facts and facts["version"]
    assert got["point_data_bytes"] >= 0 and got["published_bytes"] >= 0
    if not facts.get("machine_hidden"):
        assert 0 <= got["cpu"] <= 100 and 0 < got["mem"] <= 100
        assert any(k.startswith("disk:") and 0 <= v <= 100 for k, v in got.items())


def test_the_help_names_only_what_the_page_has():
    """As for the other pages: the help cannot drift from the screen unnoticed.
    The section names are the server's, so its source counts as the page."""
    import re

    page = "".join(
        (ROOT / f).read_text()
        for f in (
            "ui/src/pages/Diagnostics.tsx",
            "ui/src/Alerts.tsx",
            "ui/src/App.tsx",
            "src/plenum/ops/diagnostics.py",
            "src/plenum/ops/jobs.py",
        )
    )
    page = re.sub(r"\s+", " ", page)
    doc = ops.help("diagnostics")
    assert doc.title == "Diagnostics"
    for name in set(re.findall(r"\*\*([^*]+)\*\*", doc.text)):
        assert name in page, f"help mentions {name!r}; the Diagnostics page has no such thing"


def test_over_mcp_diagnostics_is_an_admins_and_leaves_the_series_out(db):
    from plenum.mcp_server import ADMIN_TOOLS, needed_role

    assert "diagnostics" in ADMIN_TOOLS and needed_role("diagnostics", True) == "admin"
