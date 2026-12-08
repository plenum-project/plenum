"""One call from a file to a plain statement and a load, for the operator
who already knows what the file is and where it goes (2026-11-06).

    "This looks like floors. 6 rows. They go under Lakeside.
     Floor Code → level number · Floor Name → name · Area → area.
     Load → creates 6 levels under Lakeside."

`quick_load` runs the same machinery as the onboarding page's long form —
propose, decide, build, load — but accepts Plenum's own confident
classifications on the operator's behalf (recorded as decided by `load`),
builds the mapping, and dry-runs the load into the target. Only columns
Plenum could not place are left for the operator. With `commit=True` the
load is written. The decisions are still recorded and still teach the
alias dictionary, so provenance and learning are unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.ops.core import LoadLocationsResult, load_locations
from plenum.ops.results import Result
from plenum.ops.source import (
    ColumnInfo,
    _insert,
    build_mapping,
    decide,
    preset_columns,
    proposals,
    propose_mapping,
)

ACCEPT_AT = 0.7  # Plenum's own classification is taken as read from this confidence up

# what the file is, from the roles it carries (most specific first)
KINDS = (
    ("rooms", "room_code", "rec:Room"),
    ("floors", "level", "rec:Level"),
    ("buildings", "building_code", "rec:Building"),
    ("sites", "site_code", "rec:Site"),
)

ROLE_LABEL = {
    "site_code": "site code",
    "site_name": "site name",
    "building_code": "building code",
    "building_name": "building name",
    "level": "level number",
    "room_code": "room code",
    "room_name": "room name",
    "room_type": "room type",
    "area": "area",
    "attribute": "kept as a fact",
    "ignore": "ignored",
}


@dataclass
class ColumnUse:
    column: str
    role: str
    label: str
    method: str  # preset | vocabulary | shape | operator
    confidence: float


@dataclass
class Doubt:
    """A column Plenum guessed at but is not sure of: shown with the guess
    preselected, one click to confirm."""

    column: str
    role: str
    label: str
    confidence: float
    note: str | None
    samples: list[str] = field(default_factory=list)


@dataclass
class QuickLoadResult(Result):
    scope: str = ""
    file: str = ""
    source_system: str = ""
    under: str | None = None
    kind: str | None = None  # sites | buildings | floors | rooms
    rows: int = 0
    preset: str | None = None
    columns: list[ColumnUse] = field(default_factory=list)
    unplaced: list[ColumnInfo] = field(default_factory=list)  # the operator's to answer
    doubts: list[Doubt] = field(default_factory=list)  # guessed, below the bar
    all_columns: list[str] = field(default_factory=list)
    missing_role: str | None = None  # the kind asked for needs a column with this role
    pending_groups: int = 0  # anything else still waiting in Review
    mapping: str | None = None
    load: LoadLocationsResult | None = None
    committed: bool = False
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _scope_for(file: str | Path, under: str | None) -> str:
    stem = re.sub(r"[^a-z0-9]+", "-", Path(file).stem.lower()).strip("-")[:40]
    tgt = re.sub(r"[^a-z0-9]+", "-", (under or "owner").lower()).strip("-")[:24]
    return f"{tgt}-{stem}"


def quick_load(
    conn: psycopg.Connection,
    file: str | Path,
    under: str | None = None,
    source_system: str = "csv",
    scope: str | None = None,
    commit: bool = False,
    by: str | None = None,
    kind: str | None = None,
    answers: dict[str, dict[str, str]] | None = None,
    hidden: bool = False,
    partial: bool = False,
) -> QuickLoadResult:
    """`hidden` hides the buildings the load makes (see `load_locations`).

    `kind` overrules what Plenum thinks the file is (sites | buildings |
    floors | rooms). `answers` are the operator's word on columns:
    {column: {"role": ..., "key": optional attribute key}}; they are recorded
    as decided and stand on every later run."""
    scope = scope or _scope_for(file, under)
    result = QuickLoadResult(scope=scope, file=str(file), source_system=source_system)
    who = by or "load"
    if kind and kind not in {k for k, _, _ in KINDS}:
        result.problems.append(f"unknown kind {kind!r}")
        return result

    # 0. the operator's answers are decisions, taken before Plenum guesses again
    for column, ans in (answers or {}).items():
        role = (ans.get("role") or "").strip()
        if not role:
            continue
        proposed = {"role": role}
        key = (ans.get("key") or "").strip().lower().replace(" ", "_")
        if role == "attribute" and key:
            proposed["key"] = key
        with conn.cursor() as cur:
            pid = _insert(
                cur,
                scope,
                "column_role",
                {"column": column},
                proposed,
                "operator",
                {"by": who},
                0.9,
            )
        conn.commit()
        decide(conn, "accept", ids=[pid], scope=scope, by=who)

    # 1. propose (supersedes this scope's pending proposals; decisions stand)
    p = propose_mapping(conn, file, scope, source_system)
    insp = _inspect(file)
    result.rows = insp.rows if insp else 0
    result.all_columns = [c.name for c in insp.columns] if insp else []
    header = set(result.all_columns)
    result.unplaced = list(p.unclassified_columns)

    # 2. accept Plenum's confident classifications on the operator's behalf;
    #    a forced kind lifts the one column that makes it so
    want_role = next((r for k, r, _ in KINDS if k == kind), None)
    accepted_preset: str | None = None
    for g in p.groups:
        if g.kind == "mapping_preset":
            decide(conn, "accept", group_key=g.group_key, scope=scope, by=who)
            accepted_preset = g.proposed.get("preset")
        elif g.kind in ("column_role", "room_type") and (
            g.confidence >= ACCEPT_AT
            or (g.kind == "column_role" and want_role and g.proposed.get("role") == want_role)
        ):
            decide(conn, "accept", group_key=g.group_key, scope=scope, by=who)
    result.preset = accepted_preset
    if accepted_preset:
        # the preset answers the column questions; what it does not read is
        # simply not read, and the low-confidence guesses about those columns
        # are moot
        with conn.cursor() as cur:
            cur.execute(
                "update proposal set status = 'superseded' where scope = %s and status = 'pending' "
                "and kind in ('column_role', 'room_type')",
                (scope,),
            )
        conn.commit()
    # what is still pending about a column is a doubt, shown with the guess
    samples = {c.name: c.samples for c in insp.columns} if insp else {}
    with conn.cursor() as cur:
        cur.execute(
            "select subject->>'column', proposed->>'role', confidence, evidence->>'note' "
            "from proposal where scope = %s and kind = 'column_role' and status = 'pending' "
            "order by id",
            (scope,),
        )
        for col, role, conf, note in cur.fetchall():
            result.doubts.append(
                Doubt(col, role, ROLE_LABEL.get(role, role), conf, note, samples.get(col, [])[:3])
            )
    conn.rollback()
    result.pending_groups = len(
        [g for g in proposals(conn, scope).groups if g.kind != "column_role"]
    )

    # 3. the columns, as decided (preset or proposals)
    result.columns = _columns_used(conn, scope, accepted_preset, header)
    if accepted_preset:
        read = {c.column for c in result.columns}
        result.unplaced = [c for c in result.unplaced if c.name not in read]
    roles = {c.role for c in result.columns}
    for k, role, _ in KINDS:
        if role in roles:
            result.kind = k
            break
    if kind:
        result.kind = kind
        if want_role not in roles:
            result.missing_role = want_role
            result.problems.append(
                f"for {kind}, say which column is the {ROLE_LABEL.get(want_role, want_role)}"
            )
            conn.rollback()
            return result

    if result.unplaced and not result.columns:
        result.problems.append("no column could be placed; say what the columns are")
        conn.rollback()
        return result
    if result.doubts:
        result.problems.append(
            f"{len(result.doubts)} column(s) I am not sure of; confirm or change them"
        )
        conn.rollback()
        return result

    # 4. build the mapping (saved under the scope's name so the load can use it)
    b = build_mapping(conn, scope, name=scope, source_system=source_system, file=file, commit=True)
    if b.problems:
        result.problems.extend(b.problems)
        return result
    result.mapping = b.name

    # 5. the load — dry unless commit
    r = load_locations(
        conn,
        file,
        mapping=scope,
        source=source_system,
        commit=commit,
        under=under,
        hidden=hidden,
        partial=partial,
    )
    result.load = r
    result.under = r.under or under
    result.committed = r.committed
    result.problems.extend(r.problems)
    result.notes.extend(r.notes)
    return result


def _inspect(file: str | Path):
    try:
        from plenum.ops.source import inspect_source

        return inspect_source(file)
    except Exception:
        return None


def _columns_used(
    conn: psycopg.Connection, scope: str, preset: str | None, header: set[str] | None = None
) -> list[ColumnUse]:
    """What each column is, from the accepted decisions (or the preset)."""
    out: list[ColumnUse] = []
    with conn.cursor() as cur:
        if preset:
            from plenum.ops.source import _preset_text

            text = _preset_text(preset, conn) or ""
            for col, role in preset_columns(text).items():
                if header is not None and col not in header:
                    continue  # the preset knows this column; this file does not carry it
                out.append(ColumnUse(col, role, ROLE_LABEL.get(role, role), "preset", 1.0))
            return out
        cur.execute(
            """
            select subject->>'column', coalesce(decided, proposed)->>'role', method,
                   confidence
            from proposal
            where scope = %s and kind = 'column_role' and status in ('accepted', 'corrected')
            order by id
            """,
            (scope,),
        )
        for col, role, method, conf in cur.fetchall():
            if role:
                out.append(ColumnUse(col, role, ROLE_LABEL.get(role, role), method, conf))
    conn.rollback()
    return out


def summary(result: QuickLoadResult) -> dict[str, Any]:
    """The plain statement, for the CLI and the agent."""
    return {
        "statement": _statement(result),
        "columns": [f"{c.column} → {c.label}" for c in result.columns],
        "unplaced": [c.name for c in result.unplaced],
    }


def _statement(r: QuickLoadResult) -> str:
    what = r.kind or "locations"
    where = f" under {r.under}" if r.under else ""
    if r.load is None:
        return f"{r.rows} rows of {what}{where}; nothing loaded yet"
    verb = "created" if r.committed else "would create"
    return (
        f"{what}: {r.rows} rows{where}; {verb} {r.load.created}, "
        f"updated {r.load.updated}, unchanged {r.load.unchanged}"
        + (f", {r.load.skipped_other} for other locations left out" if r.load.skipped_other else "")
    )
