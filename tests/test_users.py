"""Sign-in: accounts, roles, sessions, throttling."""

from __future__ import annotations

import pytest

from plenum.ops import users

PW = "correct horse battery"


@pytest.fixture
def admin(db):
    assert users.add_user(db, "sam", PW, "admin", actor="test").ok
    return db


def test_password_is_hashed_with_argon2id(admin):
    with admin.cursor() as cur:
        cur.execute("select password_hash from app_user where username = 'sam'")
        h = cur.fetchone()[0]
    admin.rollback()
    assert h.startswith("$argon2id$") and PW not in h


def test_weak_or_duplicate_accounts_are_refused(admin):
    assert "at least" in users.add_user(admin, "x", "short", "viewer").problems[0]
    assert not users.add_user(admin, "pat", "pat", "viewer").ok
    assert "already exists" in users.add_user(admin, "SAM", PW, "viewer").problems[0]
    assert not users.add_user(admin, "pat", PW, "superuser").ok
    assert not users.add_user(admin, "Bad Name", PW, "viewer").ok


def test_sign_in_gives_a_session_stored_only_as_a_hash(admin):
    token, who = users.sign_in(admin, "Sam", PW, ip="10.0.0.1")
    assert who.username == "sam" and who.role == "admin" and who.can("operator")
    with admin.cursor() as cur:
        cur.execute("select token_hash from user_session")
        (h,) = cur.fetchone()
    admin.rollback()
    assert token.encode() not in bytes(h)
    assert users.session_user(admin, token).username == "sam"
    assert users.session_user(admin, "forged") is None
    users.sign_out(admin, token)
    assert users.session_user(admin, token) is None


def test_wrong_password_and_unknown_user_look_the_same(admin):
    with pytest.raises(users.SignInRefused) as a:
        users.sign_in(admin, "sam", "wrong password!!")
    with pytest.raises(users.SignInRefused) as b:
        users.sign_in(admin, "nobody", "wrong password!!")
    assert str(a.value) == str(b.value)


def test_repeated_failures_are_throttled(admin):
    for _ in range(users.MAX_FAILS_USER):
        with pytest.raises(users.SignInRefused):
            users.sign_in(admin, "sam", "nope nope nope", ip="10.0.0.9")
    with pytest.raises(users.Throttled):
        users.sign_in(admin, "sam", PW, ip="10.0.0.9")  # even the right password
    actions = [e.action for e in users.auth_events(admin, "sam").events]
    assert actions[0] == "login-throttled"


def test_disabled_users_cannot_sign_in_and_lose_sessions(admin):
    users.add_user(admin, "pat", PW, "operator")
    token, _ = users.sign_in(admin, "pat", PW)
    assert users.set_user(admin, "pat", disabled=True, actor="sam").ok
    assert users.session_user(admin, token) is None
    with pytest.raises(users.SignInRefused):
        users.sign_in(admin, "pat", PW)
    assert users.set_user(admin, "pat", disabled=False).ok
    users.sign_in(admin, "pat", PW)


def test_role_change_ends_sessions(admin):
    users.add_user(admin, "pat", PW, "operator")
    token, _ = users.sign_in(admin, "pat", PW)
    users.set_user(admin, "pat", role="viewer")
    assert users.session_user(admin, token) is None
    _, who = users.sign_in(admin, "pat", PW)
    assert who.role == "viewer" and not who.can("operator")


def test_the_last_admin_is_kept(admin):
    assert "last admin" in users.set_user(admin, "sam", role="viewer").problems[0]
    assert "last admin" in users.set_user(admin, "sam", disabled=True).problems[0]
    users.add_user(admin, "pat", PW, "admin")
    assert users.set_user(admin, "sam", role="operator").ok


def test_password_change_needs_the_current_one_and_ends_other_sessions(admin):
    t1, who = users.sign_in(admin, "sam", PW)
    t2, _ = users.sign_in(admin, "sam", PW)
    new = "another long passphrase"
    assert not users.set_password(admin, "sam", new, current_password="wrong one!!").ok
    assert users.set_password(
        admin, "sam", new, current_password=PW, keep_session=who.session_id
    ).ok
    assert users.session_user(admin, t1) is not None  # the one that changed it
    assert users.session_user(admin, t2) is None
    with pytest.raises(users.SignInRefused):
        users.sign_in(admin, "sam", PW)
    users.sign_in(admin, "sam", new)


def test_listing_shows_no_hashes(admin):
    listed = users.users(admin).to_dict()
    assert listed["users"][0]["username"] == "sam" and "argon2" not in repr(listed)
