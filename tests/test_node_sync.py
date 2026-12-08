"""0.18.0: a node fetches its own driver configs and reports what it applied."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from plenum import keystore, ops
from plenum.ops import credentials as creds
from plenum.ops import node_sync

sys.path.insert(0, str(Path(__file__).parent))
from test_acquisition import LEARNED, _imported  # noqa: E402


@pytest.fixture
def bound(db, tmp_path, monkeypatch):
    """node1 with VAV_201 learned and bound, and a token for the node."""
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(tmp_path / "keys" / "master.key"))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    assert creds.init_key(db, actor="test").ok
    _imported(db)
    ops.learn(db, "VAV_201", LEARNED, commit=True)
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    eq = ops.create_equipment(db, "VAV-201", location=site, connection="VAV_201", commit=True)
    ops.bind_connection(db, "VAV_201", eq.target.id, commit=True)
    db.token = creds.issue_token(db, "node1", actor="test").token
    db.equipment = eq.target.id
    return db


def _node(db):
    return next(n for n in ops.nodes(db).nodes if n.code == "node1")


def test_a_node_gets_its_bound_devices_and_nothing_when_current(bound):
    assert _node(bound).config == "never"  # no node has asked yet
    doc = node_sync.config_for_node(bound, bound.token).to_dict()
    assert [d["path"] for d in doc["devices"]] == ["campus/bldg/VAV_201"]
    d = doc["devices"][0]
    assert d["config"]["driver_type"] == "bacnet"
    assert d["config"]["registry_config"] == "config://registry/campus/bldg/VAV_201.csv"
    assert "ZN-T" in d["registry_csv"]
    again = node_sync.config_for_node(bound, bound.token, have=doc["revision"]).to_dict()
    assert again == {"node": "node1", "revision": doc["revision"], "unchanged": True}
    assert _node(bound).config == "behind"  # it asked, and has not applied


def test_the_revision_follows_the_configs(bound):
    first = node_sync.wanted_revision(bound, "node1")
    assert first == node_sync.wanted_revision(bound, "node1")  # same configs, same revision
    ops.add_tuning(bound, "bacnet", "5 min", 300, commit=True)
    ops.set_connection(bound, "VAV_201", tuning="5 min", commit=True)
    assert node_sync.wanted_revision(bound, "node1") != first


def test_a_clean_report_marks_the_device_pushed_and_the_node_current(bound):
    doc = node_sync.config_for_node(bound, bound.token).to_dict()
    r = node_sync.report_from_node(
        bound,
        bound.token,
        {"revision": doc["revision"], "stored": ["campus/bldg/VAV_201"], "deleted": []},
    )
    assert r == {"node": "node1", "recorded": True}
    conns = {c.label: c for c in ops.connections(bound, "node1").connections}
    assert conns["VAV_201"].pushed_at is not None and conns["VAV_202"].pushed_at is None
    n = _node(bound)
    assert n.config == "current" and n.config_applied_at is not None and n.config_error is None
    # the model changes: the node is behind until it applies again
    ops.remove(bound, bound.equipment, commit=True)
    assert _node(bound).config == "behind"
    doc2 = node_sync.config_for_node(bound, bound.token, have=doc["revision"]).to_dict()
    assert doc2["devices"] == [] and not doc2["unchanged"]
    node_sync.report_from_node(
        bound, bound.token, {"revision": doc2["revision"], "deleted": ["campus/bldg/VAV_201"]}
    )
    conns = {c.label: c for c in ops.connections(bound, "node1").connections}
    assert conns["VAV_201"].pushed_at is None and _node(bound).config == "current"


def test_a_failed_apply_is_shown_and_not_taken_as_current(bound):
    doc = node_sync.config_for_node(bound, bound.token).to_dict()
    node_sync.report_from_node(
        bound, bound.token, {"revision": doc["revision"], "stored": [], "error": "vctl: boom" * 500}
    )
    n = _node(bound)
    assert n.config == "error" and n.config_error.startswith("vctl: boom")
    assert len(n.config_error) <= node_sync.MAX_ERROR
    home = ops.home(bound)
    assert any("could not apply its device configs" in a.text for a in home.attention)


def test_a_node_reads_and_reports_only_as_itself(bound):
    assert ops.register_node(bound, "node2", host="192.0.2.6", commit=True).ok
    other = creds.issue_token(bound, "node2", actor="test").token
    assert node_sync.config_for_node(bound, other).to_dict()["devices"] == []
    doc = node_sync.config_for_node(bound, bound.token).to_dict()
    # node2 claiming node1's device changes nothing on it
    node_sync.report_from_node(
        bound, other, {"revision": doc["revision"], "stored": ["campus/bldg/VAV_201"]}
    )
    conns = {c.label: c for c in ops.connections(bound, "node1").connections}
    assert conns["VAV_201"].pushed_at is None and _node(bound).config == "behind"
    for bad in ("", "pln_forged"):
        with pytest.raises(creds.Denied):
            node_sync.config_for_node(bound, bad)
        with pytest.raises(creds.Denied):
            node_sync.report_from_node(bound, bad, {"revision": doc["revision"]})
    for report in ({}, {"revision": "not-a-revision"}, {"revision": 7}, []):
        with pytest.raises(ValueError):
            node_sync.report_from_node(bound, bound.token, report)


def test_over_http_the_routes_take_the_node_token_and_no_session(bound):
    from fastapi.testclient import TestClient

    from plenum.web import build_app
    from tests.conftest import TEST_URL

    c = TestClient(build_app(TEST_URL))  # not signed in
    assert c.get("/api/node/config").status_code == 403
    assert c.get("/api/nodes").status_code == 401  # the other routes still need a session
    auth = {"authorization": f"Bearer {bound.token}"}
    got = c.get("/api/node/config", headers=auth)
    assert got.status_code == 200 and got.headers["cache-control"] == "no-store"
    doc = got.json()
    assert [d["path"] for d in doc["devices"]] == ["campus/bldg/VAV_201"]
    assert c.get(f"/api/node/config?have={doc['revision']}", headers=auth).json()["unchanged"]
    ok = c.post(
        "/api/node/config",
        headers=auth,
        json={"revision": doc["revision"], "stored": ["campus/bldg/VAV_201"]},
    )
    assert ok.status_code == 200 and ok.json()["recorded"]
    assert c.post("/api/node/config", headers=auth, json={"revision": "x"}).status_code == 400
    assert c.post("/api/node/config", json={"revision": doc["revision"]}).status_code == 403
    creds.revoke_tokens(bound, "node1", "test")
    assert c.get("/api/node/config", headers=auth).status_code == 403
    # a refused ask is on the same trail as a refused login fetch
    last = creds.credential_events(bound, None, None, 5).events[0]
    assert last.action == "denied" and "device configs" in last.detail


def test_the_node_client_and_plenum_agree_end_to_end(bound, tmp_path, monkeypatch):
    """The node package's own planner against Plenum's real answer."""
    pytest.importorskip("plenum_node_credentials")
    from plenum_node_credentials.sync import State, plan

    doc = node_sync.config_for_node(bound, bound.token).to_dict()
    p = plan(doc, State())
    assert [d["path"] for d in p.store] == ["campus/bldg/VAV_201"] and not p.refused
    assert p.routes == {}
