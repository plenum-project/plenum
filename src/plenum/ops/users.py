"""Sign-in: accounts, roles, sessions (0.5.6; decisions 2026-11-09).

Plenum's own accounts, so any owner has sign-in with nothing else to run.

- Passwords are hashed with Argon2id (`argon2-cffi`, its default
  parameters, which follow RFC 9106's recommendations); a hash made with
  older parameters is upgraded at the next sign-in.
- A session is a random 256-bit token in an HttpOnly, SameSite cookie;
  Plenum stores only its SHA-256, so a database dump holds no usable
  session. Sessions end after `IDLE` without use or `ABSOLUTE` after
  sign-in, on sign-out, and when the user's password, role or status
  changes.
- Repeated failures slow sign-in down: after `MAX_FAILS_USER` failures for
  one username, or `MAX_FAILS_IP` from one address, within `WINDOW`,
  sign-in is refused until the window passes. An unknown username costs the
  same hash time as a known one, so timing does not reveal which exist.
- The first admin is made on the host (`plenum user add NAME --role
  admin`); no account or password ships with Plenum.

Roles: admin (Settings: users, credentials, nodes, the model connection),
operator (builds the model and data sources, runs the agent), viewer
(reads).
"""

from __future__ import annotations

import hashlib
import secrets as _random
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from plenum.ops.results import Result

ROLES = ("admin", "operator", "viewer")
RANK = {"viewer": 0, "operator": 1, "admin": 2}
IDLE = timedelta(hours=12)
ABSOLUTE = timedelta(days=7)
WINDOW = timedelta(minutes=15)
# Access tokens (0.13.0): how long one may last, and how many a user may hold.
TOKEN_PREFIX = "plm_"  # noqa: S105 - how a token starts, not a secret
TOKEN_DAYS = (30, 90, 365)
TOKEN_DAYS_DEFAULT = 90
MAX_TOKENS = 20

MAX_FAILS_USER = 5
MAX_FAILS_IP = 20
MIN_PASSWORD = 12

_ph = PasswordHasher()
_DUMMY = _ph.hash("plenum-timing-equalizer")


# --- results --------------------------------------------------------------------


@dataclass
class User:
    username: str
    display_name: str | None
    role: str
    created_at: datetime
    last_login_at: datetime | None
    disabled: bool
    sessions: int = 0


@dataclass
class UsersResult(Result):
    users: list[User] = field(default_factory=list)


@dataclass
class UserWrite(Result):
    action: str = ""
    username: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass(frozen=True)
class SessionUser:
    """Who a request is: what routes see. No secrets here."""

    username: str
    role: str
    session_id: str

    def can(self, role: str) -> bool:
        return RANK[self.role] >= RANK[role]


@dataclass
class AuthEvent:
    at: datetime
    action: str
    username: str | None
    actor: str | None
    ip: str | None
    detail: str | None


@dataclass
class AuthEventsResult(Result):
    events: list[AuthEvent] = field(default_factory=list)


@dataclass
class Token:
    """An access token, without the token: that is shown once, when made."""

    id: str
    username: str
    name: str
    prefix: str
    created_at: datetime
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    revoked_by: str | None
    active: bool  # not revoked, not expired, and its user is not disabled


@dataclass
class TokensResult(Result):
    tokens: list[Token] = field(default_factory=list)


@dataclass
class TokenWrite(Result):
    action: str = ""
    committed: bool = False
    token: Token | None = None
    secret: str | None = None  # the token itself: only in the answer that made it
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict:
        return {**super().to_dict(), "ok": self.ok}


@dataclass(frozen=True)
class TokenUser:
    """Who a call with an access token is: the token's user, with the role
    the account has now."""

    username: str
    role: str
    token_id: str
    token_name: str

    def can(self, role: str) -> bool:
        return RANK[self.role] >= RANK[role]


class SignInRefused(Exception):
    """Wrong username or password (deliberately not saying which), or the
    account is disabled."""


class Throttled(Exception):
    """Too many recent failures; try again after the window."""


# --- helpers ----------------------------------------------------------------------


def _hash_token(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def _event(cur, action, username=None, actor=None, ip=None, detail=None) -> None:
    cur.execute(
        "insert into auth_event (action, username, actor, ip, detail) values (%s,%s,%s,%s,%s)",
        (action, username, actor, ip, detail),
    )


def _check_password(password: str, username: str) -> list[str]:
    problems = []
    if len(password) < MIN_PASSWORD:
        problems.append(f"the password must be at least {MIN_PASSWORD} characters")
    if password.strip().lower() == username.lower():
        problems.append("the password cannot be the username")
    return problems


def _norm(username: str) -> str:
    return username.strip().lower()


def _finish(conn: psycopg.Connection, r: UserWrite, commit: bool = True) -> UserWrite:
    if commit and r.ok:
        conn.commit()
        r.committed = True
    else:
        conn.rollback()
    return r


# --- accounts -----------------------------------------------------------------------


def users(conn: psycopg.Connection) -> UsersResult:
    with conn.cursor() as cur:
        cur.execute(
            """select u.username, u.display_name, u.role, u.created_at, u.last_login_at,
                      u.disabled_at is not null,
                      (select count(*) from user_session s where s.user_id = u.id
                        and s.expires_at > now() and s.last_seen_at > now() - %s)::int
               from app_user u order by u.username""",
            (IDLE,),
        )
        out = UsersResult(users=[User(*row) for row in cur.fetchall()])
    conn.rollback()
    return out


def user_count(conn: psycopg.Connection) -> int:
    with conn.cursor() as cur:
        cur.execute("select count(*) from app_user where disabled_at is null")
        n = cur.fetchone()[0]
    conn.rollback()
    return n


def add_user(
    conn: psycopg.Connection,
    username: str,
    password: str,
    role: str,
    display_name: str | None = None,
    actor: str | None = None,
) -> UserWrite:
    username = _norm(username)
    r = UserWrite(action="user-add", username=username)
    if role not in ROLES:
        r.problems.append(f"role must be one of {', '.join(ROLES)}")
    r.problems += _check_password(password, username)
    if r.problems:
        return r
    with conn.cursor() as cur:
        try:
            cur.execute(
                "insert into app_user (username, display_name, role, password_hash, created_by) "
                "values (%s, %s, %s, %s, %s)",
                (username, display_name, role, _ph.hash(password), actor),
            )
        except psycopg.errors.UniqueViolation:
            conn.rollback()
            r.problems.append(f"user {username!r} already exists")
            return r
        except psycopg.errors.CheckViolation:
            conn.rollback()
            r.problems.append("username: lowercase letters, digits, '.', '_' and '-'")
            return r
        _event(cur, "user-add", username, actor, detail=f"role {role}")
    return _finish(conn, r)


def _admins_left(cur, excluding: str) -> int:
    cur.execute(
        "select count(*) from app_user where role = 'admin' and disabled_at is null "
        "and username <> %s",
        (excluding,),
    )
    return cur.fetchone()[0]


def set_user(
    conn: psycopg.Connection,
    username: str,
    role: str | None = None,
    disabled: bool | None = None,
    display_name: str | None = None,
    actor: str | None = None,
) -> UserWrite:
    """Change role, enable/disable, display name. A change of role or status
    ends the user's sessions. The last enabled admin cannot be demoted or
    disabled."""
    username = _norm(username)
    r = UserWrite(action="user-change", username=username)
    if role is not None and role not in ROLES:
        r.problems.append(f"role must be one of {', '.join(ROLES)}")
        return r
    with conn.cursor() as cur:
        cur.execute(
            "select id, role, disabled_at is not null from app_user where username = %s",
            (username,),
        )
        row = cur.fetchone()
        if not row:
            r.problems.append(f"no user {username!r}")
            return _finish(conn, r)
        uid, cur_role, cur_disabled = row
        losing_admin = cur_role == "admin" and (
            (role is not None and role != "admin") or disabled is True
        )
        if losing_admin and not cur_disabled and _admins_left(cur, username) == 0:
            r.problems.append("this is the last admin; make another admin first")
            return _finish(conn, r)
        cur.execute(
            """update app_user set role = coalesce(%s, role),
               display_name = coalesce(%s, display_name),
               disabled_at = case when %s::boolean is null then disabled_at
                                  when %s::boolean then coalesce(disabled_at, now())
                                  else null end
               where id = %s""",
            (role, display_name, disabled, disabled, uid),
        )
        changes = []
        if role is not None and role != cur_role:
            changes.append(f"role {cur_role} -> {role}")
        if disabled is not None and disabled != cur_disabled:
            changes.append("disabled" if disabled else "enabled")
        if changes:
            cur.execute("delete from user_session where user_id = %s", (uid,))
        _event(cur, "user-change", username, actor, detail=", ".join(changes) or None)
    return _finish(conn, r)


def set_password(
    conn: psycopg.Connection,
    username: str,
    new_password: str,
    current_password: str | None = None,
    actor: str | None = None,
    keep_session: str | None = None,
) -> UserWrite:
    """A user changing their own password gives the current one; an admin
    resetting someone's does not. Either way the user's other sessions end;
    a reset also revokes the user's access tokens."""
    username = _norm(username)
    r = UserWrite(
        action="password-change" if current_password is not None else "password-reset",
        username=username,
    )
    r.problems += _check_password(new_password, username)
    if r.problems:
        return r
    with conn.cursor() as cur:
        cur.execute("select id, password_hash from app_user where username = %s", (username,))
        row = cur.fetchone()
        if not row:
            r.problems.append(f"no user {username!r}")
            return _finish(conn, r)
        uid, h = row
        if current_password is not None:
            try:
                _ph.verify(h, current_password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                r.problems.append("the current password is wrong")
                return _finish(conn, r)
        cur.execute(
            "update app_user set password_hash = %s, password_changed_at = now() where id = %s",
            (_ph.hash(new_password), uid),
        )
        cur.execute(
            "delete from user_session where user_id = %s and (%s::uuid is null or id <> %s::uuid)",
            (uid, keep_session, keep_session),
        )
        if current_password is None:
            # a reset answers a lost or stolen password: the account's access
            # tokens go too (a change of one's own password leaves them)
            cur.execute(
                "update access_token set revoked_at = now(), revoked_by = %s "
                "where user_id = %s and revoked_at is null",
                (actor or "password reset", uid),
            )
        _event(cur, r.action, username, actor)
    return _finish(conn, r)


def revoke_sessions(conn: psycopg.Connection, username: str, actor: str | None = None) -> UserWrite:
    username = _norm(username)
    r = UserWrite(action="sessions-revoked", username=username)
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_session s using app_user u where u.id = s.user_id "
            "and u.username = %s",
            (username,),
        )
        _event(cur, "sessions-revoked", username, actor, detail=f"{cur.rowcount} ended")
    return _finish(conn, r)


# --- sign-in and sessions ----------------------------------------------------------------


def sign_in(
    conn: psycopg.Connection,
    username: str,
    password: str,
    ip: str | None = None,
    user_agent: str | None = None,
) -> tuple[str, SessionUser]:
    """-> (cookie value, who). Raises SignInRefused or Throttled; every
    outcome is recorded."""
    username = _norm(username)
    with conn.cursor() as cur:
        cur.execute(
            """select count(*) filter (where username = %(u)s),
                      count(*) filter (where ip = %(ip)s)
               from auth_event where action = 'login-failed' and at > now() - %(w)s""",
            {"u": username, "ip": ip, "w": WINDOW},
        )
        by_user, by_ip = cur.fetchone()
        if by_user >= MAX_FAILS_USER or (ip and by_ip >= MAX_FAILS_IP):
            _event(cur, "login-throttled", username, ip=ip)
            conn.commit()
            raise Throttled(
                f"too many failed sign-ins; try again in {WINDOW.seconds // 60} minutes"
            )
        cur.execute(
            "select id, password_hash, role, disabled_at is not null from app_user "
            "where username = %s",
            (username,),
        )
        row = cur.fetchone()
        ok = False
        if row is None:
            try:
                _ph.verify(_DUMMY, password + "x")  # same cost as a real check
            except VerifyMismatchError:
                pass
        else:
            try:
                ok = _ph.verify(row[1], password)
            except (VerifyMismatchError, VerificationError, InvalidHashError):
                ok = False
        if not ok or row is None or row[3]:
            detail = "disabled" if (ok and row is not None and row[3]) else None
            _event(cur, "login-failed", username, ip=ip, detail=detail)
            conn.commit()
            raise SignInRefused("wrong username or password")
        uid, h, role, _ = row
        if _ph.check_needs_rehash(h):
            cur.execute(
                "update app_user set password_hash = %s where id = %s", (_ph.hash(password), uid)
            )
        cur.execute(
            "delete from user_session where expires_at < now() or last_seen_at < now() - %s",
            (IDLE,),
        )
        token = _random.token_urlsafe(32)
        cur.execute(
            """insert into user_session (user_id, token_hash, expires_at, ip, user_agent)
               values (%s, %s, now() + %s, %s, %s) returning id::text""",
            (uid, _hash_token(token), ABSOLUTE, ip, (user_agent or "")[:200]),
        )
        sid = cur.fetchone()[0]
        cur.execute("update app_user set last_login_at = now() where id = %s", (uid,))
        _event(cur, "login", username, ip=ip)
    conn.commit()
    return token, SessionUser(username=username, role=role, session_id=sid)


def session_user(conn: psycopg.Connection, token: str | None) -> SessionUser | None:
    """The signed-in user for a cookie value, or None. Slides the idle
    timeout forward (at most once a minute, to spare writes)."""
    if not token:
        return None
    with conn.cursor() as cur:
        cur.execute(
            """select s.id::text, u.username, u.role, s.last_seen_at < now() - interval '1 minute'
               from user_session s join app_user u on u.id = s.user_id
               where s.token_hash = %s and s.expires_at > now()
                 and s.last_seen_at > now() - %s and u.disabled_at is null""",
            (_hash_token(token), IDLE),
        )
        row = cur.fetchone()
        if row and row[3]:
            cur.execute("update user_session set last_seen_at = now() where id = %s", (row[0],))
    conn.commit()
    return SessionUser(username=row[1], role=row[2], session_id=row[0]) if row else None


def sign_out(conn: psycopg.Connection, token: str | None, ip: str | None = None) -> None:
    if not token:
        return
    with conn.cursor() as cur:
        cur.execute(
            "delete from user_session s using app_user u where u.id = s.user_id "
            "and s.token_hash = %s returning u.username",
            (_hash_token(token),),
        )
        row = cur.fetchone()
        if row:
            _event(cur, "logout", row[0], ip=ip)
    conn.commit()


def auth_events(
    conn: psycopg.Connection, username: str | None = None, limit: int = 100
) -> AuthEventsResult:
    with conn.cursor() as cur:
        cur.execute(
            """select at, action, username, actor, ip, detail from auth_event
               where %(u)s::text is null or username = %(u)s
               order by at desc, id desc limit %(l)s""",
            {"u": username, "l": max(1, min(limit, 1000))},
        )
        out = AuthEventsResult(events=[AuthEvent(*row) for row in cur.fetchall()])
    conn.rollback()
    return out


# --- access tokens (0.13.0) -----------------------------------------------------
#
# The sign-in for the MCP endpoint over HTTP. A token stands for its user:
# the role is read from the account on every call, so a demoted or disabled
# user's tokens follow at once. Only the hash is stored.

_ACCESS_COLS = (
    "t.id::text, u.username, t.name, t.prefix, t.created_at, t.expires_at, t.last_used_at, "
    "t.revoked_at, t.revoked_by, "
    "(t.revoked_at is null and t.expires_at > now() and u.disabled_at is null)"
)


def _token(row) -> Token:
    return Token(*row)


def tokens(conn: psycopg.Connection, username: str | None = None) -> TokensResult:
    """A user's access tokens, or everyone's (an admin's view), newest first."""
    with conn.cursor() as cur:
        cur.execute(
            f"select {_ACCESS_COLS} from access_token t join app_user u on u.id = t.user_id "  # noqa: S608
            "where %s::text is null or u.username = %s order by t.created_at desc",
            (username, _norm(username) if username else None),
        )
        found = [_token(r) for r in cur.fetchall()]
    conn.rollback()
    return TokensResult(tokens=found)


def create_token(
    conn: psycopg.Connection,
    username: str,
    name: str,
    days: int = TOKEN_DAYS_DEFAULT,
    actor: str | None = None,
    ip: str | None = None,
) -> TokenWrite:
    """Make an access token for `username`. The answer carries the token
    itself (`secret`) — the only time it is seen."""
    r = TokenWrite(action="token-create")
    username = _norm(username)
    name = (name or "").strip()
    if not name:
        r.problems.append('a token needs a name: what it is for ("Claude Desktop on my Mac")')
    if len(name) > 80:
        r.problems.append("a token's name is at most 80 characters")
    if days not in TOKEN_DAYS:
        r.problems.append(f"a token lasts {', '.join(str(d) for d in TOKEN_DAYS)} days")
    if r.problems:
        return r
    secret = TOKEN_PREFIX + _random.token_urlsafe(32)
    with conn.cursor() as cur:
        cur.execute(
            "select id, disabled_at is not null from app_user where username = %s", (username,)
        )
        row = cur.fetchone()
        if row is None or row[1]:
            conn.rollback()
            r.problems.append(f"no active user {username!r}")
            return r
        cur.execute(
            "select count(*) from access_token where user_id = %s and revoked_at is null "
            "and expires_at > now()",
            (row[0],),
        )
        if cur.fetchone()[0] >= MAX_TOKENS:
            conn.rollback()
            r.problems.append(f"{username} already has {MAX_TOKENS} tokens: revoke one first")
            return r
        cur.execute(
            "insert into access_token (user_id, name, token_hash, prefix, expires_at) "
            "values (%s, %s, %s, %s, now() + %s) returning id::text",
            (row[0], name, _hash_token(secret), secret[:8], timedelta(days=days)),
        )
        tid = cur.fetchone()[0]
        _event(cur, "token-create", username, actor or username, ip, f"{name} ({days} days)")
        cur.execute(
            f"select {_ACCESS_COLS} from access_token t join app_user u on u.id = t.user_id "  # noqa: S608
            "where t.id::text = %s",
            (tid,),
        )
        r.token = _token(cur.fetchone())
    conn.commit()
    r.committed = True
    r.secret = secret
    return r


def revoke_token(
    conn: psycopg.Connection,
    token_id: str,
    actor: str,
    owner: str | None = None,
    ip: str | None = None,
) -> TokenWrite:
    """Revoke a token by its id. `owner` limits it to that user's own tokens
    (what anyone but an admin may do)."""
    r = TokenWrite(action="token-revoke")
    with conn.cursor() as cur:
        cur.execute(
            "update access_token t set revoked_at = now(), revoked_by = %s from app_user u "
            "where u.id = t.user_id and t.id::text = %s and t.revoked_at is null "
            "and (%s::text is null or u.username = %s) returning u.username, t.name",
            (actor, token_id, owner, _norm(owner) if owner else None),
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            r.problems.append("no such token, or it is already revoked")
            return r
        _event(cur, "token-revoke", row[0], actor, ip, row[1])
        cur.execute(
            f"select {_ACCESS_COLS} from access_token t join app_user u on u.id = t.user_id "  # noqa: S608
            "where t.id::text = %s",
            (token_id,),
        )
        r.token = _token(cur.fetchone())
    conn.commit()
    r.committed = True
    return r


def token_user(
    conn: psycopg.Connection, secret: str | None, ip: str | None = None
) -> TokenUser | None:
    """The user a token stands for, or None. A token that was real but no
    longer works (revoked, expired, its user disabled) is written to the
    sign-in trail; a string that never was a token is not, so the trail
    cannot be flooded from outside."""
    if not secret or not secret.startswith(TOKEN_PREFIX):
        return None
    with conn.cursor() as cur:
        cur.execute(
            "select t.id::text, t.name, u.username, u.role, "
            "(t.revoked_at is null and t.expires_at > now() and u.disabled_at is null), "
            "t.last_used_at is null or t.last_used_at < now() - interval '1 minute' "
            "from access_token t join app_user u on u.id = t.user_id where t.token_hash = %s",
            (_hash_token(secret),),
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            return None
        tid, name, username, role, active, stale = row
        if not active:
            cur.execute(
                "select 1 from auth_event where action = 'token-refused' and username = %s "
                "and detail = %s and at > now() - interval '1 minute'",
                (username, name),
            )
            if cur.fetchone() is None:  # once a minute is enough to see it
                _event(cur, "token-refused", username, ip=ip, detail=name)
            conn.commit()
            return None
        if stale:
            cur.execute(
                "update access_token set last_used_at = now(), last_used_ip = %s "
                "where id::text = %s",
                (ip, tid),
            )
    conn.commit()
    return TokenUser(username=username, role=role, token_id=tid, token_name=name)
