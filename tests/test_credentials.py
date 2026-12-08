"""The credential store: envelope encryption, write-only, node tokens, audit."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from plenum import keystore, ops
from plenum.keystore import MasterKeyError
from plenum.ops import credentials as creds


@pytest.fixture
def key_file(tmp_path, monkeypatch):
    path = tmp_path / "keys" / "master.key"
    monkeypatch.setenv(keystore.KEY_FILE_VAR, str(path))
    monkeypatch.delenv("CREDENTIALS_DIRECTORY", raising=False)
    return path


@pytest.fixture
def store(db, key_file):
    r = creds.init_key(db, actor="test")
    assert r.ok, r.problems
    return db


def _node_with_connection(conn, code="n1", label="VAV-1", address="10.0.0.9"):
    assert ops.register_node(conn, code, host="10.0.0.5/24", commit=True).ok
    r = ops.add_connection(conn, code, "distech-rest", label, address, f"site/{label}", commit=True)
    assert r.ok, r.problems
    return r.id


def test_init_writes_a_private_key_file_once(db, key_file):
    r = creds.init_key(db)
    assert r.ok and key_file.is_file()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    again = creds.init_key(db)
    assert not again.ok and "already has master key" in again.problems[0]


def test_a_readable_key_file_is_refused(store, key_file):
    os.chmod(key_file, 0o644)
    with pytest.raises(MasterKeyError, match="readable by others"):
        keystore.load(key_file)


def test_the_database_holds_ciphertext_only(store):
    assert creds.set_credential(store, "lakeside", "s3cret-pw!", username="ops").ok
    with store.cursor() as cur:
        cur.execute("select secret_ct, dek_wrapped from credential where name = 'lakeside'")
        ct, wrapped = cur.fetchone()
    store.rollback()
    assert b"s3cret-pw!" not in bytes(ct) and b"s3cret-pw!" not in bytes(wrapped)


def test_listing_and_results_never_carry_the_secret(store):
    assert creds.set_credential(store, "lakeside", "s3cret-pw!", username="ops").ok
    listed = creds.credentials(store).to_dict()
    assert "s3cret-pw!" not in repr(listed)
    c = listed["credentials"][0]
    assert c["name"] == "lakeside" and c["username"] == "ops"
    assert c["ref"] == "secret://plenum/lakeside"
    assert listed["key"]["ok"]
    s = creds.resolve(store, "secret://plenum/lakeside", purpose="learn")
    assert s.secret == "s3cret-pw!"
    assert "s3cret" not in repr(s) and "s3cret" not in repr(s.to_dict())


def test_replace_keeps_the_username_and_is_audited(store):
    creds.set_credential(store, "bf", "one", username="ops", actor="sam")
    r = creds.set_credential(store, "bf", "two", actor="sam")
    assert r.action == "replace"
    s = creds.resolve(store, "bf", purpose="test")
    assert (s.username, s.secret) == ("ops", "two")
    actions = [e.action for e in creds.credential_events(store, credential="bf").events]
    assert actions == ["use", "replace", "set"]


def test_ciphertext_moved_to_another_row_does_not_decrypt(store):
    creds.set_credential(store, "a", "alpha")
    creds.set_credential(store, "b", "bravo")
    with store.cursor() as cur:
        cur.execute(
            "update credential set dek_wrapped = x.dek_wrapped, secret_ct = x.secret_ct "
            "from (select dek_wrapped, secret_ct from credential where name = 'a') x "
            "where name = 'b'"
        )
    store.commit()
    with pytest.raises(MasterKeyError, match="decryption failed"):
        creds.resolve(store, "b", purpose="test")


def test_a_different_key_is_named_not_mistaken(store, key_file):
    creds.set_credential(store, "bf", "pw")
    kid, key = keystore.new_key()
    keystore.write_key_file(key_file, kid, key, overwrite=True)
    with pytest.raises(MasterKeyError, match="store was encrypted with"):
        creds.resolve(store, "bf", purpose="test")


def test_rotate_key_rewraps_and_keeps_every_secret(store, key_file):
    creds.set_credential(store, "a", "alpha")
    creds.set_credential(store, "b", "bravo")
    old_kid = keystore.load(key_file).kid
    r = creds.rotate_key(store, actor="test")
    assert r.ok and r.rewrapped == 2 and r.kid != old_kid
    assert keystore.load(key_file).kid == r.kid
    assert (key_file.parent / f"master.key.{old_kid}.retired").is_file()
    assert creds.resolve(store, "a", "t").secret == "alpha"
    assert creds.resolve(store, "b", "t").secret == "bravo"


def test_an_interrupted_rotation_finishes_on_next_use(store, key_file):
    creds.set_credential(store, "a", "alpha")
    r = creds.rotate_key(store)
    # simulate a crash after the commit, before the file swap
    retired = Path(r.retired_path)
    os.replace(key_file, key_file.with_name("master.key.next"))
    os.replace(retired, key_file)
    assert creds.resolve(store, "a", "t").secret == "alpha"
    assert keystore.load(key_file).kid == r.kid


def test_remove_is_refused_while_a_connection_uses_it(store):
    cid = _node_with_connection(store)
    creds.set_credential(store, "bf", "pw")
    assert ops.set_connection(store, cid, credential="secret://plenum/bf", commit=True).ok
    r = creds.remove_credential(store, "bf")
    assert not r.ok and "use" in r.problems[0]
    assert ops.set_connection(store, cid, credential="", commit=True).ok
    assert creds.remove_credential(store, "bf").ok


def test_attaching_an_unknown_credential_is_a_problem(store):
    cid = _node_with_connection(store)
    r = ops.set_connection(store, cid, credential="nope", commit=True)
    assert not r.ok and "no credential" in r.problems[0]


def test_node_fetch_is_scoped_to_its_own_connections(store):
    cid = _node_with_connection(store, "n1")
    _node_with_connection(store, "n2", "VAV-2", "10.0.0.10")
    creds.set_credential(store, "bf", "pw", username="ops")
    creds.set_credential(store, "other", "nope")
    ops.set_connection(store, cid, credential="bf", commit=True)
    t1 = creds.issue_token(store, "n1", actor="test").token
    t2 = creds.issue_token(store, "n2", actor="test").token
    assert t1.startswith("pln_")

    s = creds.fetch_for_node(store, t1, "secret://plenum/bf", peer="10.0.0.5")
    assert (s.username, s.secret) == ("ops", "pw")
    with pytest.raises(creds.Denied):
        creds.fetch_for_node(store, t1, "other")  # exists, but n1 does not use it
    with pytest.raises(creds.Denied):
        creds.fetch_for_node(store, t2, "bf")  # n2's devices do not use it
    with pytest.raises(creds.Denied):
        creds.fetch_for_node(store, "pln_forged", "bf")

    actions = [(e.action, e.node) for e in creds.credential_events(store).events[:4]]
    assert actions == [("denied", None), ("denied", "n2"), ("denied", "n1"), ("fetch", "n1")]
    assert creds.tokens(store, "n1").tokens[0].last_used_at is not None


def test_only_the_hash_of_a_token_is_kept_and_reissue_revokes(store):
    _node_with_connection(store, "n1")
    first = creds.issue_token(store, "n1")
    with store.cursor() as cur:
        cur.execute("select token_hash, prefix from node_token")
        h, prefix = cur.fetchone()
    store.rollback()
    assert first.token.encode() not in bytes(h) and first.token.startswith(prefix)
    second = creds.issue_token(store, "n1")
    assert second.revoked == 1
    with pytest.raises(creds.Denied):
        creds.fetch_for_node(store, first.token, "x")
    assert creds.revoke_tokens(store, "n1").ok
    assert all(t.revoked_at for t in creds.tokens(store, "n1").tokens)


def test_setting_without_a_key_says_how_to_fix_it(db, key_file):
    r = creds.set_credential(db, "bf", "pw")
    assert not r.ok and "plenum secrets init" in r.problems[0]


def test_bad_names_and_kinds(store):
    assert not creds.set_credential(store, "Bad Name", "pw").ok
    assert not creds.set_credential(store, "ok", "pw", kind="magic").ok
    assert not creds.set_credential(store, "ok", "").ok
    with pytest.raises(ValueError):
        creds.parse_ref("vault://kv/bf")


# --- over HTTP ---------------------------------------------------------------------


def test_http_is_write_only_and_the_node_route_needs_a_token(store):

    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    cid = _node_with_connection(store, "n1")
    c = signed_in(build_app(TEST_URL))
    r = c.post("/api/credentials", json={"name": "bf", "secret": "pw-xyz", "username": "ops"})
    assert r.status_code == 200 and r.json()["committed"], r.text
    assert "pw-xyz" not in r.text
    listed = c.get("/api/credentials")
    assert "pw-xyz" not in listed.text and listed.json()["credentials"][0]["username"] == "ops"
    assert c.put("/api/credentials/bf", json={"secret": "pw-2"}).json()["action"] == "replace"
    put = c.put(f"/api/connections/{cid}", json={"credential": "bf"}).json()
    assert put["committed"] and put["after"]["credential"] == "bf"

    # no route issues a token: that is done on the host
    assert c.post("/api/nodes/n1/tokens").status_code in (404, 405)
    token = creds.issue_token(store, "n1").token

    assert c.get("/api/node/credentials/bf").status_code == 403
    bad = c.get("/api/node/credentials/bf", headers={"authorization": "Bearer pln_nope"})
    assert bad.status_code == 403
    ok = c.get("/api/node/credentials/bf", headers={"authorization": f"Bearer {token}"})
    assert ok.status_code == 200 and ok.headers["cache-control"] == "no-store"
    assert ok.json() == {"name": "bf", "kind": "login", "username": "ops", "secret": "pw-2"}

    assert c.delete("/api/nodes/n1/tokens").json()["committed"]
    gone = c.get("/api/node/credentials/bf", headers={"authorization": f"Bearer {token}"})
    assert gone.status_code == 403
    events = c.get("/api/credentials/events").json()["events"]
    assert events[0]["action"] == "denied" and "pw" not in str(events)
