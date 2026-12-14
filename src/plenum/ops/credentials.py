"""The credential store (0.5.5; decisions 2026-11-09).

One store for every connector kind. A credential is a name, a kind, a
username and an encrypted secret; connections reference it by name
(`secret://plenum/<name>`), so many devices share one login.

Write-only by design: nothing here returns a secret except `resolve`,
which Plenum itself calls when it must log in (Learn), and
`fetch_for_node`, which serves a node holding a valid token for a node
whose connections use that credential. Every set, replace, remove, use and
fetch — allowed or denied — is recorded in `credential_event`.
"""

from __future__ import annotations

import hashlib
import os
import secrets as _random
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import psycopg

from plenum import keystore
from plenum.keystore import MasterKey, MasterKeyError
from plenum.ops.results import Result

KINDS = ("login", "token", "certificate")
REF_SCHEME = "secret://plenum/"
TOKEN_PREFIX = "pln_"  # noqa: S105 - the prefix every token starts with, not a secret

# --- results ------------------------------------------------------------------


@dataclass
class Credential:
    name: str
    kind: str
    username: str | None
    description: str | None
    set_by: str | None
    updated_at: datetime | None
    used_by: int  # connections that reference it
    nodes: list[str] = field(default_factory=list)  # the nodes those connections are on
    last_used_at: datetime | None = None
    source_kind: str = "distech-rest"  # the kind of data source it logs in to
    ref: str = ""


@dataclass
class CredentialsResult(Result):
    credentials: list[Credential] = field(default_factory=list)
    key: dict[str, Any] = field(default_factory=dict)


@dataclass
class CredentialWrite(Result):
    action: str = ""
    name: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class Secret:
    """A decrypted credential. Its repr and to_dict never show the secret."""

    name: str
    kind: str
    username: str | None
    secret: str = field(repr=False)

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "username": self.username, "secret": "***"}


@dataclass
class TokenInfo:
    id: str
    node: str
    prefix: str
    created_by: str | None
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


@dataclass
class TokensResult(Result):
    tokens: list[TokenInfo] = field(default_factory=list)


@dataclass
class TokenIssued(Result):
    node: str = ""
    token: str = ""  # shown once; Plenum keeps only its hash
    prefix: str = ""
    revoked: int = 0  # earlier tokens of the node, revoked by this one
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class Event:
    at: datetime
    action: str
    credential: str | None
    node: str | None
    actor: str | None
    detail: str | None


@dataclass
class EventsResult(Result):
    events: list[Event] = field(default_factory=list)


@dataclass
class KeyResult(Result):
    action: str = ""
    kid: str | None = None
    path: str | None = None
    sealed: bool = False
    rewrapped: int = 0
    retired_path: str | None = None
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


# --- helpers ------------------------------------------------------------------


def parse_ref(ref: str) -> str:
    """'secret://plenum/lakeside' or 'lakeside' -> 'lakeside'."""
    ref = ref.strip()
    if ref.startswith(REF_SCHEME):
        ref = ref[len(REF_SCHEME) :]
    elif "://" in ref:
        raise ValueError(f"not a Plenum credential reference: {ref!r} (want {REF_SCHEME}<name>)")
    return ref


def _event(cur, action, credential=None, node=None, actor=None, detail=None) -> None:
    cur.execute(
        "insert into credential_event (action, credential, node, actor, detail, source_kind) "
        "values (%s, %s, %s, %s, %s, (select source_kind from credential where name = %s))",
        (action, credential, node, actor, detail, credential),
    )


def _hash(token: str) -> bytes:
    # Tokens are 256 bits of randomness, so a fast hash is the right one
    # (as for API tokens generally); a password hash would only add latency.
    return hashlib.sha256(token.encode()).digest()


def _store_kek(cur) -> tuple[str, bytes] | None:
    cur.execute("select kid, check_blob from credential_kek")
    rows = cur.fetchall()
    if len(rows) > 1:
        raise MasterKeyError("more than one master key row; a rotation did not finish")
    return rows[0] if rows else None


def _finish_pending_rotation(path: Path, store_kid: str) -> MasterKey | None:
    """A rotation commits the database, then swaps the key files. If it was
    interrupted between the two, the new key is still `<file>.next`."""
    nxt = path.with_name(path.name + ".next")
    if not nxt.is_file():
        return None
    mk = keystore.load(nxt)
    if mk.kid != store_kid:
        return None
    old = keystore.load(path) if path.is_file() else None
    if old is not None:
        os.replace(path, path.with_name(f"{path.name}.{old.kid}.retired"))
    os.replace(nxt, path)
    return keystore.load(path)


def master_key(cur) -> MasterKey:
    """The master key, checked against the one the store was encrypted with."""
    row = _store_kek(cur)
    if row is None:
        raise MasterKeyError(
            "the credential store has no master key yet: run `plenum secrets init`"
        )
    kid, blob = row
    path, sealed = keystore.key_path()
    try:
        mk = keystore.load(path)
    except MasterKeyError:
        mk = None if sealed else _finish_pending_rotation(path, kid)
        if mk is None:
            raise
    if mk.kid != kid and not sealed:
        mk = _finish_pending_rotation(path, kid) or mk
    keystore.verify(mk, kid, blob)
    return mk


def key_status(conn: psycopg.Connection) -> dict[str, Any]:
    path, sealed = keystore.key_path()
    out: dict[str, Any] = {"path": str(path), "sealed": sealed, "store_kid": None, "ok": False}
    with conn.cursor() as cur:
        row = _store_kek(cur)
        out["store_kid"] = row[0] if row else None
        try:
            if row is None:
                out["problem"] = "no master key yet: run `plenum secrets init` on the host"
            else:
                out["kid"] = master_key(cur).kid
                out["ok"] = True
        except MasterKeyError as exc:
            out["problem"] = str(exc)
    conn.rollback()
    return out


# --- the master key -------------------------------------------------------------


def init_key(conn: psycopg.Connection, actor: str | None = None) -> KeyResult:
    """Create the master key file and register it with the store. If the key
    file already exists (a database restored onto a host that still has its
    key) it is adopted instead."""
    path, sealed = keystore.key_path()
    r = KeyResult(action="init-key", path=str(path), sealed=sealed)
    with conn.cursor() as cur:
        row = _store_kek(cur)
        if row is not None:
            r.kid = row[0]
            r.problems.append(f"the store already has master key {row[0]!r}")
            conn.rollback()
            return r
        if path.is_file():
            mk = keystore.load(path)
            r.notes.append(f"adopted the existing key file {path}")
        elif sealed:
            r.problems.append("systemd provided no master key")
            conn.rollback()
            return r
        else:
            kid, key = keystore.new_key()
            keystore.write_key_file(path, kid, key)
            mk = keystore.load(path)
            r.notes.append(
                f"wrote {path} (mode 600). Back it up now, separately from database backups: "
                "without it no stored secret can be read."
            )
        cur.execute(
            "insert into credential_kek (kid, check_blob) values (%s, %s)",
            (mk.kid, keystore.check_blob(mk)),
        )
        _event(cur, "init-key", actor=actor, detail=f"kid {mk.kid}")
        r.kid = mk.kid
    conn.commit()
    return r


def rotate_key(
    conn: psycopg.Connection, actor: str | None = None, out: Path | None = None
) -> KeyResult:
    """Make a new master key and re-wrap every data key with it in one
    transaction. The secrets themselves are not re-encrypted.

    Order, so a crash at any point loses nothing: the new key is written to
    `<file>.next` first; the database is committed; then the files swap and
    the old key is kept as `<file>.<kid>.retired` for the operator to delete
    once the new one is backed up. With a sealed (systemd) key Plenum cannot
    replace the sealed file: the new key goes to `out`, to be sealed and the
    service restarted."""
    path, sealed = keystore.key_path()
    r = KeyResult(action="rotate-key", sealed=sealed)
    with conn.cursor() as cur:
        old = master_key(cur)
        kid, key = keystore.new_key()
        if sealed:
            if out is None:
                r.problems.append(
                    "the master key is sealed by systemd; give --out PATH for the new key, "
                    "then seal it with systemd-creds and restart"
                )
                conn.rollback()
                return r
            target = out
        else:
            target = path.with_name(path.name + ".next")
        keystore.write_key_file(target, kid, key, overwrite=not sealed)
        new = keystore.load(target)
        cur.execute(
            "insert into credential_kek (kid, check_blob) values (%s, %s)",
            (new.kid, keystore.check_blob(new)),
        )
        cur.execute("select id::text, dek_wrapped from credential where kid = %s", (old.kid,))
        rows = cur.fetchall()
        for cid, wrapped in rows:
            cur.execute(
                "update credential set dek_wrapped = %s, kid = %s where id = %s",
                (keystore.rewrap(old, new, cid, bytes(wrapped)), new.kid, cid),
            )
        cur.execute("delete from credential_kek where kid = %s", (old.kid,))
        _event(
            cur, "rotate-key", actor=actor, detail=f"{old.kid} -> {new.kid}, {len(rows)} rewrapped"
        )
    conn.commit()
    r.kid, r.rewrapped = new.kid, len(rows)
    if sealed:
        r.path = str(target)
        r.notes.append(
            f"new key written to {target}. Seal it (systemd-creds encrypt --name=plenum-master-key "
            f"{target} <sealed file>), point the unit's LoadCredentialEncrypted= at it, restart "
            "Plenum, back it up, then shred the plain file. Until the restart, secrets cannot "
            "be read."
        )
    else:
        retired = path.with_name(f"{path.name}.{old.kid}.retired")
        os.replace(path, retired)
        os.replace(target, path)
        r.path, r.retired_path = str(path), str(retired)
        r.notes.append(
            f"back up the new {path} now; then delete {retired} (it decrypts only old backups)"
        )
    return r


# --- credentials ------------------------------------------------------------------


def credentials(conn: psycopg.Connection, source_kind: str | None = None) -> CredentialsResult:
    """The stored credentials — names and who uses them, never a secret —
    optionally those of one kind of data source."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select c.name, c.kind, c.username, c.description, c.set_by, c.updated_at,
                   count(distinct k.id)::int,
                   coalesce(array_agg(distinct n.code) filter (where n.code is not null), '{}'),
                   (select max(e.at) from credential_event e
                     where e.credential = c.name and e.action in ('use', 'fetch')),
                   c.source_kind
            from credential c
            left join connection k on k.credential_id = c.id
            left join acquisition_node n on n.id = k.node_id
            where (%(s)s::text is null or c.source_kind = %(s)s)
            group by c.id order by c.name
            """,
            {"s": source_kind},
        )
        creds = [Credential(*row, ref=REF_SCHEME + row[0]) for row in cur.fetchall()]
    conn.rollback()
    return CredentialsResult(credentials=creds, key=key_status(conn))


def set_credential(
    conn: psycopg.Connection,
    name: str,
    secret: str,
    kind: str = "login",
    username: str | None = None,
    description: str | None = None,
    actor: str | None = None,
    commit: bool = True,
    source_kind: str = "distech-rest",
) -> CredentialWrite:
    """Create a credential, or replace the secret (and given fields) of an
    existing one. A replaced secret is picked up by nodes the next time a
    device refuses the old one. `source_kind` is the kind of data source it
    logs in to; it is set when the credential is made and does not change."""
    name = parse_ref(name).lower()
    r = CredentialWrite(action="set", name=name)
    if kind not in KINDS:
        r.problems.append(f"kind must be one of {', '.join(KINDS)}")
    if not secret:
        r.problems.append("the secret is empty")
    if r.problems:
        return r
    with conn.cursor() as cur:
        try:
            mk = master_key(cur)
        except MasterKeyError as exc:
            r.problems.append(str(exc))
            conn.rollback()
            return r
        cur.execute("select id::text from credential where name = %s", (name,))
        row = cur.fetchone()
        cid = row[0] if row else str(uuid.uuid4())
        wrapped, ct = keystore.encrypt_secret(mk, cid, secret)
        try:
            if row:
                r.action = "replace"
                cur.execute(
                    """update credential set kind = %s, username = coalesce(%s, username),
                       description = coalesce(%s, description), kid = %s, dek_wrapped = %s,
                       secret_ct = %s, set_by = %s, updated_at = now() where id = %s""",
                    (kind, username, description, mk.kid, wrapped, ct, actor, cid),
                )
            else:
                cur.execute(
                    """insert into credential (id, name, kind, username, description, kid,
                       dek_wrapped, secret_ct, set_by, source_kind)
                       values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (
                        cid,
                        name,
                        kind,
                        username,
                        description,
                        mk.kid,
                        wrapped,
                        ct,
                        actor,
                        source_kind,
                    ),
                )
        except psycopg.errors.CheckViolation:
            conn.rollback()
            r.problems.append("name must be lowercase letters, digits, - and _")
            return r
        _event(cur, r.action, credential=name, actor=actor)
    return _finish(conn, r, commit)


def update_credential(
    conn: psycopg.Connection,
    name: str,
    username: str | None = None,
    description: str | None = None,
    actor: str | None = None,
    commit: bool = True,
) -> CredentialWrite:
    """Change what is not secret: the username, the description."""
    name = parse_ref(name)
    r = CredentialWrite(action="update", name=name)
    with conn.cursor() as cur:
        cur.execute(
            "update credential set username = coalesce(%s, username), "
            "description = coalesce(%s, description), set_by = %s, updated_at = now() "
            "where name = %s",
            (username, description, actor, name),
        )
        if cur.rowcount == 0:
            r.problems.append(f"no credential {name!r}")
        else:
            _event(cur, "update", credential=name, actor=actor)
    return _finish(conn, r, commit)


def remove_credential(
    conn: psycopg.Connection, name: str, actor: str | None = None, commit: bool = True
) -> CredentialWrite:
    name = parse_ref(name)
    r = CredentialWrite(action="remove", name=name)
    used: list[str] = []
    with conn.cursor() as cur:
        cur.execute(
            "select c.id, count(k.id) from credential c left join connection k "
            "on k.credential_id = c.id where c.name = %s group by c.id",
            (name,),
        )
        row = cur.fetchone()
        if not row:
            r.problems.append(f"no credential {name!r}")
        elif row[1]:
            r.problems.append(f"{row[1]} connection(s) use {name!r}; point them elsewhere first")
        else:
            cur.execute(
                "select n.code from mqtt_source m join acquisition_node n on n.id = m.node_id "
                "where m.credential_id = %s order by n.code",
                (row[0],),
            )
            used = [code for (code,) in cur.fetchall()]
            cur.execute(
                "select n.code from haystack_source h join acquisition_node n "
                "on n.id = h.node_id where h.credential_id = %s order by n.code",
                (row[0],),
            )
            reads = [code for (code,) in cur.fetchall()]
        if not r.problems and used:
            r.problems.append(
                f"the MQTT source {', '.join(used)} logs in with {name!r}; give it another first"
            )
        elif not r.problems and reads:
            r.problems.append(
                f"the Haystack source {', '.join(reads)} signs in with {name!r}; "
                "give it another first"
            )
        elif not r.problems:
            _event(cur, "remove", credential=name, actor=actor)  # before: it reads the source
            cur.execute("delete from credential where id = %s", (row[0],))
    return _finish(conn, r, commit)


def _decrypt(cur, name: str) -> Secret:
    cur.execute(
        "select id::text, kind, username, kid, dek_wrapped, secret_ct from credential "
        "where name = %s",
        (name,),
    )
    row = cur.fetchone()
    if not row:
        raise LookupError(f"no credential {name!r}")
    cid, kind, username, kid, wrapped, ct = row
    secret = keystore.decrypt_secret(master_key(cur), cid, kid, bytes(wrapped), bytes(ct))
    return Secret(name=name, kind=kind, username=username, secret=secret)


def resolve(conn: psycopg.Connection, ref: str, purpose: str, actor: str | None = None) -> Secret:
    """Decrypt a credential for Plenum's own use (Learn logging in to a
    controller). Never call this to show a secret to anyone."""
    name = parse_ref(ref)
    with conn.cursor() as cur:
        s = _decrypt(cur, name)
        _event(cur, "use", credential=name, actor=actor, detail=purpose)
    conn.commit()
    return s


def credential_events(
    conn: psycopg.Connection,
    credential: str | None = None,
    node: str | None = None,
    limit: int = 100,
    source_kind: str | None = None,
) -> EventsResult:
    with conn.cursor() as cur:
        cur.execute(
            """select at, action, credential, node, actor, detail from credential_event
               where (%(c)s::text is null or credential = %(c)s)
                 and (%(n)s::text is null or node = %(n)s)
                 and (%(s)s::text is null or source_kind = %(s)s)
               order by at desc, id desc limit %(l)s""",
            {"c": credential, "n": node, "s": source_kind, "l": max(1, min(limit, 1000))},
        )
        out = EventsResult(events=[Event(*row) for row in cur.fetchall()])
    conn.rollback()
    return out


# --- node tokens ------------------------------------------------------------------


def _node_row(cur, node: str) -> tuple[str, str]:
    cur.execute(
        "select id::text, code from acquisition_node where id::text = %(s)s or code = %(s)s",
        {"s": node.strip().lower()},
    )
    row = cur.fetchone()
    if not row:
        raise LookupError(f"no node {node!r}")
    return row


def issue_token(
    conn: psycopg.Connection, node: str, actor: str | None = None, commit: bool = True
) -> TokenIssued:
    """A new token for a node, revoking its earlier ones. The token is in the
    result once and nowhere else; Plenum keeps its SHA-256."""
    r = TokenIssued()
    with conn.cursor() as cur:
        try:
            nid, code = _node_row(cur, node)
        except LookupError as exc:
            r.problems.append(str(exc))
            conn.rollback()
            return r
        cur.execute(
            "update node_token set revoked_at = now() where node_id = %s and revoked_at is null",
            (nid,),
        )
        r.revoked = cur.rowcount
        token = TOKEN_PREFIX + _random.token_urlsafe(32)
        r.node, r.token, r.prefix = code, token, token[:12]
        cur.execute(
            "insert into node_token (node_id, token_hash, prefix, created_by) values (%s,%s,%s,%s)",
            (nid, _hash(token), r.prefix, actor),
        )
        _event(
            cur, "token-issue", node=code, actor=actor, detail=f"{r.prefix}…, revoked {r.revoked}"
        )
    if commit:
        conn.commit()
        r.committed = True
    else:
        conn.rollback()
        r.token = ""
    return r


def revoke_tokens(
    conn: psycopg.Connection, node: str, actor: str | None = None, commit: bool = True
) -> CredentialWrite:
    r = CredentialWrite(action="token-revoke", name=node)
    with conn.cursor() as cur:
        try:
            nid, code = _node_row(cur, node)
        except LookupError as exc:
            r.problems.append(str(exc))
            conn.rollback()
            return r
        cur.execute(
            "update node_token set revoked_at = now() where node_id = %s and revoked_at is null",
            (nid,),
        )
        n = cur.rowcount
        _event(cur, "token-revoke", node=code, actor=actor, detail=f"{n} revoked")
    return _finish(conn, r, commit)


def tokens(conn: psycopg.Connection, node: str | None = None) -> TokensResult:
    with conn.cursor() as cur:
        cur.execute(
            """select t.id::text, n.code, t.prefix, t.created_by, t.created_at, t.last_used_at,
                      t.revoked_at
               from node_token t join acquisition_node n on n.id = t.node_id
               where %(n)s::text is null or n.code = %(n)s
               order by n.code, t.created_at desc""",
            {"n": node},
        )
        out = TokensResult(tokens=[TokenInfo(*row) for row in cur.fetchall()])
    conn.rollback()
    return out


class Denied(PermissionError):
    """The token is unknown or revoked, or its node has no use for the credential."""


def node_for_token(cur: psycopg.Cursor, token: str) -> tuple[str, str, str]:
    """An active node token -> (token id, node id, node code); `Denied` when
    the token is unknown or revoked. Marks the token used. The caller commits."""
    cur.execute(
        """select t.id::text, n.id::text, n.code from node_token t join acquisition_node n
           on n.id = t.node_id where t.token_hash = %s and t.revoked_at is null""",
        (_hash(token or ""),),
    )
    row = cur.fetchone()
    if row is None:
        raise Denied("not allowed")
    cur.execute("update node_token set last_used_at = now() where id = %s", (row[0],))
    return row


def fetch_for_node(
    conn: psycopg.Connection, token: str, ref: str, peer: str | None = None
) -> Secret:
    """What a node calls to get a login. Allowed only for an active token
    whose node has a connection that uses the credential. Every call is
    recorded; a denial does not say which check failed."""
    name = parse_ref(ref) if ref else ""
    with conn.cursor() as cur:
        cur.execute(
            """select t.id, n.id, n.code from node_token t join acquisition_node n
               on n.id = t.node_id where t.token_hash = %s and t.revoked_at is null""",
            (_hash(token or ""),),
        )
        row = cur.fetchone()
        if row is None:
            _event(
                cur,
                "denied",
                credential=name or None,
                actor=peer,
                detail="unknown or revoked token",
            )
            conn.commit()
            raise Denied("not allowed")
        tid, nid, code = row
        cur.execute(
            "select 1 from connection k join credential c on c.id = k.credential_id "
            "where k.node_id = %s and c.name = %s limit 1",
            (nid, name),
        )
        if cur.fetchone() is None:
            _event(
                cur,
                "denied",
                credential=name,
                node=code,
                actor=peer,
                detail="not used on this node",
            )
            conn.commit()
            raise Denied("not allowed")
        s = _decrypt(cur, name)
        cur.execute("update node_token set last_used_at = now() where id = %s", (tid,))
        _event(cur, "fetch", credential=name, node=code, actor=peer)
    conn.commit()
    return s


def _finish(conn: psycopg.Connection, r: CredentialWrite, commit: bool) -> CredentialWrite:
    if commit and r.ok:
        conn.commit()
        r.committed = True
    else:
        conn.rollback()
    return r
