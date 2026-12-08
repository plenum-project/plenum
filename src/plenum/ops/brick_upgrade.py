"""Upgrading to a newer Brick release (0.18.10).

A release is checked before it is loaded. `brick_upgrade_check` takes the
release file, runs the model's Brick check twice — against the Brick in use
and against the new release — and says what the release itself changes:

- findings that are new, and findings that are gone;
- approved deviations Brick no longer reports (stale: nothing to deviate
  from any more), and approved deviations that still apply but whose rule
  Brick has reworded (read them again: the reason was written for the old
  wording);
- the classes the model uses that the release deprecates or drops.

Nothing of the model or of the class table changes. The file and that
summary are kept as the pending release, so `brick_upgrade_load` loads
exactly the file that was checked, without checking twice, and records who
loaded it and what it replaced. An approved deviation is never carried,
dropped or re-approved by the upgrade: every check matches approvals to
findings again (`deviations.split`), so after the load they are whatever
the new release makes them.
"""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.ops.results import Result, _plain

PACKAGED = "the copy packaged with brickschema"
MAX_RELEASE_BYTES = 64 * 1024 * 1024


@dataclass
class ClassChange:
    """A class the model uses that a release deprecates or no longer has."""

    curie: str
    label: str
    entities: int
    change: str  # deprecated | removed
    replaced_by: str | None = None  # the class Brick names in its place


@dataclass
class ReleaseInfo(Result):
    """The Brick in use, and a release that was checked and not loaded."""

    brick: str = PACKAGED  # in words, as the check reports it
    packaged: bool = True  # no release file was loaded: brickschema's copy is in use
    version: str | None = None
    source: str | None = None  # the file's name
    sha256: str | None = None
    loaded_at: dt.datetime | None = None
    loaded_by: str | None = None
    previous: str | None = None  # what it replaced
    classes: int = 0
    deprecated: int = 0
    deprecated_in_use: list[ClassChange] = field(default_factory=list)
    summary: dict[str, Any] | None = None  # what the release in use changed, as checked
    pending: dict[str, Any] | None = None  # a release checked and not loaded


@dataclass
class UpgradeResult(Result):
    action: str = ""  # check | load | discard
    committed: bool = False  # the release is in use
    summary: dict[str, Any] | None = None
    release: ReleaseInfo | None = None
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


# --- reading --------------------------------------------------------------------


def _curie(iri: str | None) -> str | None:
    from plenum.brick.load import PREFIXES

    if not iri:
        return None
    for ns, prefix in PREFIXES.items():
        if iri.startswith(ns):
            return f"{prefix}:{iri[len(ns) :]}"
    return iri


def _in_use(cur: psycopg.Cursor) -> tuple[str, str | None]:
    """-> (the Brick in use in words, its release file's sha256 or None)."""
    cur.execute("select version, source, loaded_at::date, sha256 from brick_release")
    row = cur.fetchone()
    if row is None:
        return PACKAGED, None
    return f"Brick {row[0]} ({row[1]}, loaded {row[2]})", row[3]


def _pending(cur: psycopg.Cursor) -> dict[str, Any] | None:
    cur.execute(
        "select version, source, sha256, summary, checked_by, checked_at from brick_release_pending"
    )
    row = cur.fetchone()
    if row is None:
        return None
    version, source, sha, summary, by, at = row
    return {
        "version": version,
        "source": source,
        "sha256": sha,
        "checked_by": by,
        "checked_at": at,
        "summary": summary,
    }


def brick_release(conn: psycopg.Connection) -> ReleaseInfo:
    """Which Brick the model is checked against: the release file that was
    loaded (its version, name, who loaded it and when, what it replaced) or
    the copy packaged with brickschema; how many classes it has; the classes
    the model uses that it deprecates; and a release that was checked and is
    waiting to be loaded, with what it would change."""
    info = ReleaseInfo()
    with conn.cursor() as cur:
        cur.execute(
            "select version, source, sha256, loaded_at, loaded_by, previous, summary "
            "from brick_release"
        )
        row = cur.fetchone()
        if row is not None:
            info.packaged = False
            (
                info.version,
                info.source,
                info.sha256,
                info.loaded_at,
                info.loaded_by,
                info.previous,
                info.summary,
            ) = row
            info.brick, _ = _in_use(cur)
        else:
            cur.execute("select brick_version from brick_class where curie = 'brick:Equipment'")
            row = cur.fetchone()
            info.version = row[0] if row else None
        cur.execute(
            "select count(*), count(*) filter (where deprecated) from brick_class "
            "where brick_version = %s",
            (info.version,),
        )
        info.classes, info.deprecated = cur.fetchone()
        cur.execute(
            """
            select b.curie, coalesce(b.label, b.local_name), count(*), b.replaced_by
            from entity e join brick_class b on b.iri = e.brick_class
            where b.deprecated
            group by b.curie, b.label, b.local_name, b.replaced_by
            order by count(*) desc, b.curie
            """
        )
        info.deprecated_in_use = [
            ClassChange(curie, label, n, "deprecated", _curie(replaced))
            for curie, label, n, replaced in cur.fetchall()
        ]
        info.pending = _plain(_pending(cur))
    conn.rollback()
    return info


# --- checking a release ---------------------------------------------------------


def _class_changes(
    cur: psycopg.Cursor, version: str, classes: dict[Any, dict]
) -> tuple[dict[str, int], list[ClassChange]]:
    """The new release's classes against the ones in use -> counts, and the
    classes the model uses that change."""
    cur.execute("select brick_version from brick_class where curie = 'brick:Equipment'")
    row = cur.fetchone()
    current_version = row[0] if row else None
    cur.execute(
        "select iri, curie, coalesce(label, local_name), deprecated from brick_class "
        "where brick_version = %s",
        (current_version,),
    )
    current = {iri: (curie, label, deprecated) for iri, curie, label, deprecated in cur.fetchall()}
    new = {str(iri): row for iri, row in classes.items()}
    removed = set(current) - set(new)
    newly_deprecated = {
        iri
        for iri, row in new.items()
        if row["deprecated"] and iri in current and not current[iri][2]
    }
    cur.execute("select brick_class, count(*) from entity group by brick_class")
    used = dict(cur.fetchall())
    changes = [
        ClassChange(current[iri][0], current[iri][1], used[iri], "removed")
        for iri in removed
        if iri in used
    ] + [
        ClassChange(
            current[iri][0],
            current[iri][1],
            used[iri],
            "deprecated",
            _curie(new[iri]["replaced_by"]),
        )
        for iri in newly_deprecated
        if iri in used
    ]
    changes.sort(key=lambda c: (-c.entities, c.curie))
    counts = {
        "before": len(current),
        "after": len(new),
        "added": len(set(new) - set(current)),
        "removed": len(removed),
        "newly_deprecated": len(newly_deprecated),
    }
    return counts, changes


def _tally(result: Any, approved: list[tuple[Any, Any]]) -> dict[str, int]:
    """What a check comes to, as `validate_brick` counts it: an approved
    finding is a deviation, not a violation or a warning."""
    severities = [finding.severity for finding, _ in approved]
    return {
        "violations": len(result.violations) - severities.count("violation"),
        "warnings": len(result.warnings) - severities.count("warning"),
        "approved": len(approved),
    }


def _summarize(
    conn: psycopg.Connection, raw: bytes, source: str, base: str
) -> tuple[str, dict[str, Any]]:
    """Check the model against the Brick in use and against the release in
    `raw` -> (the release's version, what it changes). Writes nothing."""
    from plenum.brick.load import parse_release, release_classes, stored_release
    from plenum.brick.validate import validate_graph
    from plenum.export.brick import export_graph
    from plenum.ops.deviations import split

    new_graph = parse_release(raw, source, validating=True)
    version, classes, _ = release_classes(new_graph)  # before the check adds the model to it
    if not version:
        raise ValueError(f"{source} is not a Brick release: it does not say its version")
    with conn.cursor() as cur:
        was, _ = _in_use(cur)
        class_counts, model_classes = _class_changes(cur, version, classes)
    kept = stored_release(conn)
    model = export_graph(conn, base)
    conn.rollback()
    before = validate_graph(model, base, kept[0] if kept is not None else None)
    after = validate_graph(model, base, new_graph)

    open_before, approved_before, stale_before = split(conn, before.findings)
    open_after, approved_after, stale_after = split(conn, after.findings)

    def key(row: Any) -> tuple[str, str, str | None, str]:
        return (row.subject.id, row.path, row.object.id if row.object else None, row.component)

    keys_before = {key(r) for r in open_before}
    keys_after = {key(r) for r in open_after}
    said_before = {f.key: f for f in before.findings}
    already_stale = {d.id for d in stale_before}
    reworded = []
    for finding, deviation in approved_after:
        earlier = said_before.get(finding.key)
        if earlier is not None and earlier.message != finding.message:

            def named(message: str, d: Any = deviation) -> str:
                # Brick names a node by its IRI: say the name a person knows
                for node in (d.subject, d.object):
                    if node is not None:
                        message = message.replace(f"<{base}{node.id}>", node.name)
                return message

            reworded.append(
                {
                    "deviation": deviation,
                    "was": named(earlier.message),
                    "now": named(finding.message),
                    "severity": finding.severity,
                }
            )
    summary = {
        "was": was,
        "version": version,
        "source": source,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "classes": class_counts,
        # classes the model uses that this release deprecates or no longer has
        "model_classes": model_classes,
        "before": _tally(before, approved_before),
        "after": _tally(after, approved_after),
        # reported under the new release and not under the one in use
        "new_findings": [r for r in open_after if key(r) not in keys_before],
        # reported under the one in use and not under the new release
        "resolved_findings": [r for r in open_before if key(r) not in keys_after],
        # approved, and the new release no longer reports them
        "stale": [d for d in stale_after if d.id not in already_stale],
        # approved and still reported, under a rule Brick has reworded
        "reworded": reworded,
        "approvals_kept": len(approved_after) - len(reworded),
    }
    return version, _plain(summary)


def brick_upgrade_check(
    conn: psycopg.Connection,
    raw: bytes,
    source: str,
    by: str,
    base: str = "urn:plenum:",
) -> UpgradeResult:
    """Check a Brick release file against the model before loading it:
    which findings it adds and removes, which approved deviations it no
    longer reports or has reworded, which classes the model uses it
    deprecates or drops. The model and the class table do not change. The
    file and what was found are kept as the pending release, for
    `brick_upgrade_load`; a release checked earlier and not loaded is
    replaced."""
    result = UpgradeResult(action="check")
    source = Path(source or "Brick.ttl").name
    if not (by or "").strip():
        result.problems.append("a release check needs the name of who ran it")
        return result
    if not raw:
        result.problems.append(f"{source} is empty")
        return result
    if len(raw) > MAX_RELEASE_BYTES:
        result.problems.append(f"{source} is larger than {MAX_RELEASE_BYTES // 2**20} MB")
        return result
    sha = hashlib.sha256(raw).hexdigest()
    with conn.cursor() as cur:
        brick, loaded_sha = _in_use(cur)
    conn.rollback()
    if loaded_sha == sha:
        result.problems.append(f"that file is the release already in use: {brick}")
        result.release = brick_release(conn)
        return result
    try:
        version, summary = _summarize(conn, raw, source, base)
    except ValueError as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    summary["checked_by"] = by
    with conn.cursor() as cur:
        cur.execute("select now()")
        checked_at = cur.fetchone()[0]
        summary["checked_at"] = checked_at.isoformat()
        cur.execute("delete from brick_release_pending")
        cur.execute(
            "insert into brick_release_pending (version, source, sha256, turtle, summary, "
            "checked_by, checked_at) values (%s, %s, %s, %s, %s::jsonb, %s, %s)",
            (version, source, sha, gzip.compress(raw), json.dumps(summary), by, checked_at),
        )
    conn.commit()
    result.summary = summary
    result.release = brick_release(conn)
    return result


def brick_upgrade_load(
    conn: psycopg.Connection, by: str, sha256: str | None = None
) -> UpgradeResult:
    """Load the pending release: the one `brick_upgrade_check` checked last.
    Its classes replace the release's in the class table (added and updated,
    never removed; an owner-added class keeps its place) and it becomes the
    Brick the model is checked against. `sha256`: refuse unless the pending
    release is that file, so what is loaded is what was read. Run the Brick
    check after: approved deviations are matched to the new findings there."""
    from plenum.brick.load import load_release

    result = UpgradeResult(action="load")
    if not (by or "").strip():
        result.problems.append("loading a release needs the name of who loads it")
        return result
    with conn.cursor() as cur:
        cur.execute(
            "select version, source, sha256, turtle, summary from brick_release_pending for update"
        )
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            result.problems.append("no release has been checked: check a Brick release file first")
            return result
        version, source, sha, turtle, summary = row
        if sha256 is not None and sha256 != sha:
            conn.rollback()
            result.problems.append(
                f"the release that was checked last is another file ({source}, Brick {version}): "
                "check this one again"
            )
            return result
        was, _ = _in_use(cur)
        if summary.get("was") != was:
            conn.rollback()
            result.problems.append(
                f"the Brick in use changed since {source} was checked "
                f"(it was {summary.get('was')}, it is {was}): check the file again"
            )
            return result
    load_release(conn, gzip.decompress(bytes(turtle)), source, by, was, json.dumps(summary))
    with conn.cursor() as cur:
        cur.execute("delete from brick_release_pending")
    conn.commit()
    result.committed = True
    result.summary = summary
    result.release = brick_release(conn)
    result.notes.append("run the Brick check: it now checks against this release")
    return result


def brick_upgrade_discard(conn: psycopg.Connection) -> UpgradeResult:
    """Drop the pending release: the file that was checked and not loaded."""
    result = UpgradeResult(action="discard")
    with conn.cursor() as cur:
        cur.execute("delete from brick_release_pending returning source, version")
        row = cur.fetchone()
    conn.commit()
    if row is None:
        result.notes.append("no release was waiting")
    else:
        result.committed = True
        result.notes.append(f"discarded {row[0]} (Brick {row[1]})")
    result.release = brick_release(conn)
    return result
