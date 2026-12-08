"""Approved deviations from Brick (0.12.1).

Plenum follows Brick. Where Brick's shapes refuse something that is true of
the building, the model stays as built and a person approves that one
finding, with a reason: a documented, approved deviation. The Brick check
(`validate_brick`) then lists it under `deviations` and it no longer fails
the model. Nothing is approved by rule: each finding is its own decision.

A deviation is recorded against the finding — the entity Brick named, the
link (`feeds`, `rec:includes`; '' when the rule is about the entity itself),
the entity at the other end when there is one, and the kind of rule — so it
can only be approved while the check reports it. Revoking keeps the row (who
and when) and the finding is a violation again. Removing the link, or either
entity, removes the deviation with it.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.brick.validate import Finding
from plenum.ops.results import Result


@dataclass
class Node:
    id: str
    name: str
    curie: str
    building: str | None = None


@dataclass
class FindingRow:
    """One finding of the Brick check that is not approved."""

    severity: str
    subject: Node
    path: str
    object: Node | None
    component: str
    message: str
    said: str  # one line a person can read: HX-2 feeds DHW1


@dataclass
class Deviation:
    id: str
    subject: Node
    path: str
    object: Node | None
    component: str
    message: str
    said: str
    reason: str
    approved_by: str
    approved_at: dt.datetime
    revoked_by: str | None = None
    revoked_at: dt.datetime | None = None


@dataclass
class DeviationsResult(Result):
    """The deviations in force (and, when asked, the revoked ones)."""

    deviations: list[Deviation] = field(default_factory=list)
    revoked: list[Deviation] = field(default_factory=list)


@dataclass
class DeviationEdit(Result):
    action: str = ""  # approve | revoke
    committed: bool = False
    deviations: list[Deviation] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


# --- reading --------------------------------------------------------------------


def _nodes(cur: psycopg.Cursor, ids: set[str]) -> dict[str, Node]:
    """Entities by id, each with the building it is in (to tell two VAV-101s
    apart)."""
    from plenum.ops.mechanical import _buildings

    if not ids:
        return {}
    cur.execute(
        "select e.id::text, e.name, coalesce(b.curie, e.brick_class), "
        "coalesce(q.location_id, c.location_id, l.id)::text "
        "from entity e left join brick_class b on b.iri = e.brick_class "
        "left join equipment q on q.id = e.id left join collection c on c.id = e.id "
        "left join location l on l.id = e.id where e.id::text = any(%s)",
        (list(ids),),
    )
    rows = cur.fetchall()
    buildings = _buildings(cur, {loc for *_, loc in rows if loc})
    return {
        eid: Node(eid, name, curie, buildings[loc].name if loc in buildings else None)
        for eid, name, curie, loc in rows
    }


def _said(subject: Node, path: str, obj: Node | None, message: str) -> str:
    if path and obj is not None:
        return f"{subject.name} {path} {obj.name}"
    if path:
        return f"{subject.name}, {path}: {message}"
    return f"{subject.name}: {message}"


_COLUMNS = (
    "d.id::text, d.subject_id::text, d.path, d.object_id::text, d.component, d.message, "
    "d.reason, d.approved_by, d.approved_at, d.revoked_by, d.revoked_at"
)


def _rows(cur: psycopg.Cursor, where: str, params: tuple[Any, ...] = ()) -> list[Deviation]:
    cur.execute(
        f"select {_COLUMNS} from brick_deviation d where {where} "  # noqa: S608
        "order by d.approved_at, d.id",
        params,
    )
    rows = cur.fetchall()
    nodes = _nodes(cur, {r[1] for r in rows} | {r[3] for r in rows if r[3]})
    out = []
    for did, sid, path, oid, component, message, reason, by, at, rby, rat in rows:
        subject = nodes[sid]
        obj = nodes.get(oid) if oid else None
        out.append(
            Deviation(
                id=did,
                subject=subject,
                path=path,
                object=obj,
                component=component,
                message=message,
                said=_said(subject, path, obj, message),
                reason=reason,
                approved_by=by,
                approved_at=at,
                revoked_by=rby,
                revoked_at=rat,
            )
        )
    return out


def deviations(conn: psycopg.Connection, revoked: bool = False) -> DeviationsResult:
    """The approved deviations from Brick, each with its reason, who approved
    it and when. `revoked=True` adds the ones that were withdrawn."""
    result = DeviationsResult()
    with conn.cursor() as cur:
        result.deviations = _rows(cur, "d.revoked_at is null")
        if revoked:
            result.revoked = _rows(cur, "d.revoked_at is not null")
    conn.rollback()
    return result


def split(
    conn: psycopg.Connection, findings: list[Finding]
) -> tuple[list[FindingRow], list[tuple[Finding, Deviation]], list[Deviation]]:
    """A check's findings against the deviations in force -> the findings not
    approved, the approved ones each with its deviation, and the deviations
    the check no longer reports (stale: the model or Brick has changed)."""
    with conn.cursor() as cur:
        active = _rows(cur, "d.revoked_at is null")
        by_key = {
            (d.subject.id, d.path, d.object.id if d.object else None, d.component): d
            for d in active
        }
        ids = {f.subject for f in findings} | {f.obj for f in findings if f.obj}
        nodes = _nodes(cur, ids)
    conn.rollback()
    open_rows: list[FindingRow] = []
    approved: list[tuple[Finding, Deviation]] = []
    met: set[str] = set()
    for f in findings:
        d = by_key.get(f.key)
        if d is not None:
            approved.append((f, d))
            met.add(d.id)
            continue
        subject = nodes.get(f.subject)
        if subject is None:
            continue  # not an entity (a node of the export only)
        obj = nodes.get(f.obj) if f.obj else None
        open_rows.append(
            FindingRow(
                severity=f.severity,
                subject=subject,
                path=f.path,
                object=obj,
                component=f.component,
                message=f.message,
                said=_said(subject, f.path, obj, f.message),
            )
        )
    stale = [d for d in active if d.id not in met]
    return open_rows, approved, stale


# --- approving and revoking -----------------------------------------------------


def _entity(cur: psycopg.Cursor, ref: str) -> str:
    """An entity by id, or by a name only one entity has."""
    cur.execute("select id::text from entity where id::text = %s", (ref,))
    row = cur.fetchone()
    if row:
        return row[0]
    cur.execute("select id::text from entity where name = %s", (ref,))
    rows = cur.fetchall()
    if not rows:
        raise ValueError(f"nothing is named {ref!r}")
    if len(rows) > 1:
        raise ValueError(f"{len(rows)} things are named {ref!r}: use the id from the Brick check")
    return rows[0][0]


def approve_deviations(
    conn: psycopg.Connection,
    findings: list[dict[str, Any]],
    reason: str,
    by: str,
    commit: bool = False,
) -> DeviationEdit:
    """Approve findings of the Brick check as deviations, with one reason.

    Each of `findings` is {subject, path?, object?, component?}: ids as the
    check's `findings` give them (a name works when only one entity has it).
    A finding is approved only while the check reports it — the check is run
    here — so nothing is approved ahead of time or by rule. Dry run unless
    `commit`."""
    from plenum.ops.core import run_brick_check

    result = DeviationEdit(action="approve")
    reason = (reason or "").strip()
    by = (by or "").strip()
    if not reason:
        result.problems.append(
            "a deviation needs a reason: why the model is right and Brick is not"
        )
    if not by:
        result.problems.append("a deviation needs the name of who approved it")
    if not findings:
        result.problems.append("no finding was named")
    if result.problems:
        conn.rollback()
        return result

    wanted: list[tuple[str, str, str | None, str | None]] = []
    with conn.cursor() as cur:
        for f in findings:
            try:
                sid = _entity(cur, str(f.get("subject") or ""))
                oid = _entity(cur, str(f["object"])) if f.get("object") else None
            except ValueError as e:
                result.problems.append(str(e))
                continue
            wanted.append((sid, str(f.get("path") or ""), oid, f.get("component") or None))
    conn.rollback()
    if result.problems:
        return result

    current = run_brick_check(conn).findings
    made: list[str] = []
    with conn.cursor() as cur:
        for sid, path, oid, component in wanted:
            hits = [
                f
                for f in current
                if (f.subject, f.path, f.obj) == (sid, path, oid)
                and (component is None or f.component == component)
            ]
            if not hits:
                nodes = _nodes(cur, {sid} | ({oid} if oid else set()))
                name = _said(nodes[sid], path, nodes.get(oid) if oid else None, "")
                result.problems.append(
                    f"the Brick check does not report {name.rstrip(': ')}: "
                    "there is nothing to approve"
                )
                continue
            for f in hits:
                cur.execute(
                    "select 1 from brick_deviation where subject_id = %s and path = %s "
                    "and object_id is not distinct from %s and component = %s "
                    "and revoked_at is null",
                    (f.subject, f.path, f.obj, f.component),
                )
                if cur.fetchone():
                    continue  # already approved: said once is enough
                cur.execute(
                    "insert into brick_deviation "
                    "(subject_id, path, object_id, component, message, reason, approved_by) "
                    "values (%s, %s, %s, %s, %s, %s, %s) returning id::text",
                    (f.subject, f.path, f.obj, f.component, f.message, reason, by),
                )
                made.append(cur.fetchone()[0])
        if made:
            result.deviations = _rows(cur, "d.id::text = any(%s)", (made,))
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


def revoke_deviation(
    conn: psycopg.Connection, deviation: str, by: str, commit: bool = False
) -> DeviationEdit:
    """Withdraw an approval: the finding is a violation again. The row stays,
    with who revoked it and when. Dry run unless `commit`."""
    result = DeviationEdit(action="revoke")
    by = (by or "").strip()
    if not by:
        result.problems.append("revoking needs the name of who revoked it")
        conn.rollback()
        return result
    with conn.cursor() as cur:
        cur.execute(
            "update brick_deviation set revoked_by = %s, revoked_at = now() "
            "where id::text = %s and revoked_at is null returning id::text",
            (by, deviation),
        )
        row = cur.fetchone()
        if row is None:
            result.problems.append(f"no approved deviation has the id {deviation!r}")
        else:
            result.deviations = _rows(cur, "d.id::text = %s", (row[0],))
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
