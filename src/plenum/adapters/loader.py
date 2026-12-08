"""Load `LocationRecord`s from any adapter into the model.

Matching is by (source_system, external_id) in `identifier`. A record that
matches updates the existing entity; one that doesn't creates a new one.
Parents are resolved in a second pass so record order doesn't matter.

Every load is a `load_run`. Afterwards, identifiers from this source that the
run did not touch are flagged `missing_since` — the source stopped listing
them — and reported for review. Nothing is deleted. A flagged identifier
that reappears in a later run is reinstated.

A run can only report missing what it was capable of listing: entities whose
class the run emitted, inside the subtrees the run covered (descendants of the
run's top-level records). A per-building room export therefore flags levels
and rooms of that building, never other buildings; a building export flags
buildings under the sites it listed, never rooms.

Operator edits survive a reload (decisions 2026-11-04). A location the
operator removed is left alone (its identifier is still marked seen, so it
is never "missing"). A name or a placement the operator set is kept; when
the source's value differs from what the source said last time AND from the
operator's, the disagreement becomes a proposal in the source's scope —
"the source now calls it X / puts it under Y; keep yours or take the
source's" — decided in Review like any other. The identifier row always
records what the source said last (`source_name`,
`source_parent_external_id`), so the proposal can be made and the detail
pane can say "named by operator; Archibus says PN".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import psycopg

from plenum.adapters.base import CollectionRecord, LocationAdapter, LocationRecord


@dataclass
class Missing:
    external_id: str
    name: str
    curie: str
    missing_since: object


@dataclass
class Disagreement:
    """The source says one thing, the operator set another; a proposal was raised."""

    external_id: str
    name: str
    field: str  # name | parent
    operator_value: str | None
    source_value: str | None
    proposal_id: int | None = None


@dataclass
class LoadResult:
    run_id: int | None = None
    created: int = 0
    updated: int = 0  # existing, and something changed
    unchanged: int = 0
    attributes: int = 0
    reinstated: int = 0
    collections: int = 0
    memberships: int = 0
    skipped_removed: int = 0  # listed by the source, removed by the operator: left alone
    under: str | None = None  # the target's name, when loading into one location
    linked: str | None = None  # the target was linked to this external id on the way in
    skipped_other: int = 0  # rows for other top-level locations, left out
    missing: list[Missing] = field(default_factory=list)
    flagged: list[Missing] = field(default_factory=list)  # of `missing`, set by this run
    unresolved_parents: list[str] = field(default_factory=list)
    unknown_classes: list[str] = field(default_factory=list)
    disagreements: list[Disagreement] = field(default_factory=list)


def _brick_iri(cur: psycopg.Cursor, name: str) -> str | None:
    """Resolve a CURIE (`rec:Room`) or a bare local name (`Room`) to a class IRI.

    A bare name resolves only when exactly one non-deprecated class has it.
    """
    cur.execute("select resolve_brick_class(%s)", (name,))
    return cur.fetchone()[0]


def _ensure_source(cur: psycopg.Cursor, code: str) -> None:
    cur.execute(
        "insert into source_system (code, label, kind) values (%s, %s, 'spatial') "
        "on conflict (code) do nothing",
        (code, code),
    )


def _upsert_attributes(
    cur: psycopg.Cursor, entity_id: str, source: str, rec: LocationRecord
) -> bool:
    """Write the record's attributes. True if any value changed or was new."""
    changed = False
    for attr in rec.attributes:
        cur.execute(
            """
            insert into attribute
                (entity_id, key, value, unit, source_system, source_ref, confidence, observed_at)
            values (%s, %s, %s::jsonb, %s, %s, %s, %s, now())
            on conflict (entity_id, key, source_system) do update set
                value = excluded.value, unit = excluded.unit, source_ref = excluded.source_ref,
                confidence = excluded.confidence, observed_at = excluded.observed_at
            where attribute.value is distinct from excluded.value
               or attribute.unit is distinct from excluded.unit
            returning 1
            """,
            (
                entity_id,
                attr.key,
                json.dumps(attr.value),
                attr.unit,
                source,
                rec.source_ref,
                attr.confidence,
            ),
        )
        if cur.fetchone() is not None:  # a row came back only if inserted or updated
            changed = True
    return changed


def _upsert_location(
    cur: psycopg.Cursor, run_id: int, source: str, rec: LocationRecord, result: LoadResult
) -> str | None:
    iri = _brick_iri(cur, rec.brick_class)
    if iri is None:
        result.unknown_classes.append(f"{rec.external_id}: {rec.brick_class}")
        return None

    cur.execute(
        """
        select i.entity_id, e.name, e.brick_class, l.space_type, i.missing_since,
               e.origin, e.name_origin, i.source_name
        from identifier i
        join entity e on e.id = i.entity_id
        join location l on l.id = e.id
        where i.source_system = %s and i.external_id = %s
        """,
        (source, rec.external_id),
    )
    row = cur.fetchone()
    if row:
        entity_id, old_name, old_iri, old_space_type, missing_since, origin, name_origin, last = row
        if origin == "operator-removed":
            # the operator took it out; the source still lists it. Leave it,
            # but mark it seen so it is never reported missing.
            cur.execute(
                "update identifier set last_seen_run = %s, last_seen_at = now(), "
                "missing_since = null, missing_run = null, source_name = %s "
                "where source_system = %s and external_id = %s",
                (run_id, rec.name, source, rec.external_id),
            )
            result.skipped_removed += 1
            return entity_id
        new_space_type = rec.space_type or old_space_type
        if name_origin == "operator":
            # keep the operator's name; a changed source name is a proposal
            if rec.name != old_name and rec.name != last:
                pid = _propose_disagreement(
                    cur, source, entity_id, rec.external_id, "name", old_name, rec.name
                )
                result.disagreements.append(
                    Disagreement(rec.external_id, old_name, "name", old_name, rec.name, pid)
                )
            name_to_write = old_name
        else:
            name_to_write = rec.name
        # a hand-made location keeps the class the operator gave it; the
        # source's generic class (a Building for a Hospital) is not an upgrade
        iri_to_write = old_iri if origin == "operator" else iri
        changed = (old_name, old_iri, old_space_type) != (
            name_to_write,
            iri_to_write,
            new_space_type,
        )
        if changed:
            cur.execute(
                "update entity set name = %s, brick_class = %s where id = %s",
                (name_to_write, iri_to_write, entity_id),
            )
            cur.execute(
                "update location set space_type = %s where id = %s", (new_space_type, entity_id)
            )
        if _upsert_attributes(cur, entity_id, source, rec):
            changed = True
        if missing_since is not None:
            result.reinstated += 1
        if changed:
            result.updated += 1
        else:
            result.unchanged += 1
    else:
        cur.execute(
            "insert into entity (kind, brick_class, name) values ('location', %s, %s) returning id",
            (iri, rec.name),
        )
        entity_id = cur.fetchone()[0]
        cur.execute(
            "insert into location (id, space_type) values (%s, %s)", (entity_id, rec.space_type)
        )
        cur.execute(
            "insert into identifier (entity_id, source_system, external_id) values (%s, %s, %s)",
            (entity_id, source, rec.external_id),
        )
        _upsert_attributes(cur, entity_id, source, rec)
        result.created += 1

    cur.execute(
        "update identifier set last_seen_run = %s, last_seen_at = now(), missing_since = null, "
        "missing_run = null, source_name = %s where source_system = %s and external_id = %s",
        (run_id, rec.name, source, rec.external_id),
    )
    result.attributes += len(rec.attributes)
    return entity_id


def _propose_disagreement(
    cur: psycopg.Cursor,
    source: str,
    entity_id: str,
    external_id: str,
    what: str,
    operator_value: str | None,
    source_value: str | None,
) -> int:
    """One proposal per (source, entity, field); a rerun supersedes the pending one."""
    kind = {"name": "source_name", "parent": "source_parent"}[what]
    subject = {"external_id": external_id}
    proposed = {what: source_value}
    cur.execute(
        "update proposal set status = 'superseded' "
        "where scope = %s and kind = %s and subject = %s::jsonb and status = 'pending'",
        (source, kind, json.dumps(subject)),
    )
    cur.execute(
        """
        insert into proposal
            (scope, kind, subject, subject_id, proposed, method, evidence, group_key, confidence)
        values (%s, %s, %s::jsonb, %s, %s::jsonb, 'reload', %s::jsonb, %s, 0.5) returning id
        """,
        (
            source,
            kind,
            json.dumps(subject),
            entity_id,
            json.dumps(proposed),
            json.dumps({"operator": operator_value, "source": source_value}),
            f"{kind}:reload:{external_id}",
        ),
    )
    return cur.fetchone()[0]


def _flag_missing(
    cur: psycopg.Cursor,
    run_id: int,
    source: str,
    records: list[LocationRecord],
    ids: dict[str, str],
    result: LoadResult,
) -> None:
    """Identifiers from this source the run did not touch: flag, don't delete.

    Scoped to the subtrees under the run's roots, down to the depth the run
    itself reached: a building export (site -> building) reaches depth 1
    below its roots and cannot see rooms; a room export (building -> level
    -> room) reaches depth 2 below the building it covers and cannot see
    other buildings.
    """
    by_id = {rec.external_id: rec for rec in records if rec.external_id in ids}
    roots = [
        ids[x]
        for x, rec in by_id.items()
        if not rec.parent_external_id or rec.parent_external_id not in by_id
    ]

    def depth(x: str) -> int:
        d = 0
        while by_id[x].parent_external_id in by_id:
            x = by_id[x].parent_external_id
            d += 1
        return d

    max_depth = max((depth(x) for x in by_id), default=0)
    if not roots or max_depth == 0:
        result.missing = []
        return
    cur.execute(
        """
        update identifier i set missing_since = coalesce(i.missing_since, now()),
               missing_run = case when i.missing_since is null then %s else i.missing_run end
        where i.source_system = %s
          and i.last_seen_run is distinct from %s
          and exists (
              select 1 from location_ancestor la
              where la.location_id = i.entity_id
                and la.ancestor_id = any(%s::uuid[])
                and la.depth <= %s)
        """,
        (run_id, source, run_id, roots, max_depth),
    )
    # the ones this run flagged, apart from any an earlier load left flagged
    cur.execute(
        "select external_id, name, curie, missing_since from missing_from_source "
        "where source_system = %s and missing_run = %s order by external_id",
        (source, run_id),
    )
    result.flagged = [Missing(*r) for r in cur.fetchall()]
    cur.execute(
        "select external_id, name, curie, missing_since from missing_from_source "
        "where source_system = %s order by external_id",
        (source,),
    )
    result.missing = [Missing(*r) for r in cur.fetchall()]


def _upsert_collection(
    cur: psycopg.Cursor, run_id: int, source: str, col: CollectionRecord, result: LoadResult
) -> None:
    iri = _brick_iri(cur, col.brick_class)
    if iri is None:
        result.unknown_classes.append(f"{col.external_id}: {col.brick_class}")
        return
    cur.execute(
        "select entity_id from identifier where source_system = %s and external_id = %s",
        (source, col.external_id),
    )
    row = cur.fetchone()
    if row:
        entity_id = row[0]
        cur.execute(
            "update entity set name = %s, brick_class = %s where id = %s",
            (col.name, iri, entity_id),
        )
    else:
        cur.execute(
            "insert into entity (kind, brick_class, name) values ('collection', %s, %s) "
            "returning id",
            (iri, col.name),
        )
        entity_id = cur.fetchone()[0]
        cur.execute(
            "insert into identifier (entity_id, source_system, external_id) values (%s, %s, %s)",
            (entity_id, source, col.external_id),
        )
    cur.execute(
        "update identifier set last_seen_run = %s, last_seen_at = now(), missing_since = null, "
        "missing_run = null where source_system = %s and external_id = %s",
        (run_id, source, col.external_id),
    )
    result.collections += 1
    # membership: REC says a collection `rec:includes` its members (not hasPart)
    cur.execute(
        "delete from relationship where subject_id = %s and predicate = 'rec:includes' "
        "and source_system = %s",
        (entity_id, source),
    )
    for member in col.member_external_ids:
        cur.execute(
            """
            insert into relationship (subject_id, predicate, object_id, source_system)
            select %s, 'rec:includes', entity_id, %s from identifier
            where source_system = %s and external_id = %s
            on conflict do nothing
            """,
            (entity_id, source, source, member),
        )
        result.memberships += cur.rowcount


TIERS = ("rec:Site", "rec:Building", "rec:Level", "rec:Room")


def _tier(cur: psycopg.Cursor, brick_class: str) -> int | None:
    """0 site, 1 building, 2 level, 3 room — by the class's ancestry; None if other."""
    cur.execute(
        """
        with recursive up as (
            select resolve_brick_class(%s) as iri
            union
            select s.parent_iri from brick_subclass s join up on up.iri = s.class_iri
        )
        select b.curie from up join brick_class b on b.iri = up.iri
        """,
        (brick_class,),
    )
    found = {r[0] for r in cur.fetchall()}
    for i, t in enumerate(TIERS):
        if t in found:
            return i
    return None


class TargetError(ValueError):
    """The file cannot be loaded into the chosen location."""


def _scope_to_target(
    cur: psycopg.Cursor,
    source: str,
    records: list[LocationRecord],
    under: str,
    result: LoadResult,
) -> tuple[list[LocationRecord], set[str]]:
    """Loading into one location (`under`: id, external id or exact name).

    The file's own row for the target (a building row in a rooms export) is
    matched to it — by the target's identifier in this source, or, if the
    target has none yet and the file names exactly one location at that
    tier, by linking it. Rows for *other* locations at that tier are left
    out, with a count. Rows below the target's tier with no parent in the
    file go under the target. Returns the records to load and the external
    ids that are to be re-parented to the target."""
    from plenum.ops.edit import _resolve

    try:
        target_id, target_name, target_curie = _resolve(cur, under)
    except ValueError as exc:
        raise TargetError(str(exc)) from exc
    result.under = target_name
    target_tier = _tier(cur, target_curie)
    if target_tier is None:
        raise TargetError(f"{target_name!r} is not a site, building, level or room")
    cur.execute(
        "select external_id from identifier where entity_id = %s and source_system = %s",
        (target_id, source),
    )
    row = cur.fetchone()
    target_ext = row[0] if row else None

    in_file = {r.external_id for r in records}
    tiers = {r.external_id: _tier(cur, r.brick_class) for r in records}
    tops = [r for r in records if not r.parent_external_id or r.parent_external_id not in in_file]

    same = [r for r in tops if tiers[r.external_id] == target_tier]
    if target_ext is None and same:
        if len(same) == 1:
            cur.execute(
                "select e.name from identifier i join entity e on e.id = i.entity_id "
                "where i.source_system = %s and i.external_id = %s",
                (source, same[0].external_id),
            )
            taken = cur.fetchone()
            if taken:
                raise TargetError(
                    f"{source} {same[0].external_id!r} is already {taken[0]!r}, "
                    f"not {target_name!r}; load into that location, or unlink it first"
                )
            cur.execute(
                "insert into identifier (entity_id, source_system, external_id) "
                "values (%s, %s, %s)",
                (target_id, source, same[0].external_id),
            )
            cur.execute(
                "insert into operator_edit (entity_id, action, before, after, edited_by, note) "
                "values (%s, 'link', '{}'::jsonb, %s::jsonb, 'load', %s)",
                (
                    target_id,
                    json.dumps({"source": source, "external_id": same[0].external_id}),
                    "linked while loading into it",
                ),
            )
            target_ext = result.linked = same[0].external_id
        else:
            codes = ", ".join(r.external_id for r in same[:5])
            raise TargetError(
                f"{target_name!r} has no {source} identifier and the file names "
                f"{len(same)} locations at its level ({codes}…); link it first"
            )

    keep: set[str] = set()
    reparent: set[str] = set()
    children: dict[str, list[str]] = {}
    for r in records:
        if r.parent_external_id:
            children.setdefault(r.parent_external_id, []).append(r.external_id)

    def take(ext: str) -> None:
        keep.add(ext)
        for c in children.get(ext, []):
            take(c)

    for r in tops:
        t = tiers[r.external_id]
        if t is None or t < target_tier:
            continue  # above the target, or not spatial: not this file's business here
        if t == target_tier:
            if r.external_id == target_ext:
                take(r.external_id)
            continue  # another location at the target's tier: left out
        take(r.external_id)
        reparent.add(r.external_id)

    scoped = [r for r in records if r.external_id in keep]
    result.skipped_other = len(records) - len(scoped)
    return scoped, reparent


def load_locations(
    conn: psycopg.Connection,
    adapter: LocationAdapter,
    source_ref: str | None = None,
    under: str | None = None,
    partial: bool = False,
) -> LoadResult:
    """Run one adapter to completion inside the caller's transaction.

    Nothing is committed here: `plenum.ops.load_locations` commits or rolls
    back (dry run), so the same code path serves both. With `under`, the
    file is loaded into that one location (see `_scope_to_target`).

    `partial` (0.18.6): the file is an addition, not the list. What it
    holds is added and updated; nothing it leaves out is flagged missing. A
    file cannot say whether it is the whole list, with `under` or without:
    a site's row and one building under it reads as "this site has one
    building". The person loading it can.
    """
    source = adapter.source_system
    result = LoadResult()
    records = list(adapter.records())
    reparent: set[str] = set()
    with conn.cursor() as cur:
        _ensure_source(cur, source)
        cur.execute(
            "insert into load_run (source_system, source_ref) values (%s, %s) returning id",
            (source, source_ref or getattr(adapter, "source_ref", None)),
        )
        run_id = result.run_id = cur.fetchone()[0]
        target_id: str | None = None
        if under is not None:
            from plenum.ops.edit import _resolve

            records, reparent = _scope_to_target(cur, source, records, under, result)
            target_id = _resolve(cur, under)[0]

        ids: dict[str, str] = {}
        removed: set[str] = set()
        for rec in records:
            entity_id = _upsert_location(cur, run_id, source, rec, result)
            if entity_id is not None:
                ids[rec.external_id] = entity_id
        for ext in reparent:
            # a top-level row below the target's tier: it goes under the target
            if ext in ids and target_id is not None:
                cur.execute(
                    "update location set parent_id = %s "
                    "where id = %s and parent_id is distinct from %s",
                    (target_id, ids[ext], target_id),
                )
        if result.skipped_removed:
            cur.execute(
                "select i.external_id from identifier i join entity e on e.id = i.entity_id "
                "where i.source_system = %s and e.origin = 'operator-removed'",
                (source,),
            )
            removed = {r[0] for r in cur.fetchall()}
        for rec in records:
            if not rec.parent_external_id or rec.external_id not in ids:
                continue
            if rec.external_id in removed:
                continue
            parent_id = ids.get(rec.parent_external_id)
            if parent_id is None:
                cur.execute(
                    "select entity_id from identifier "
                    "where source_system = %s and external_id = %s",
                    (source, rec.parent_external_id),
                )
                row = cur.fetchone()
                parent_id = row[0] if row else None
            if parent_id is None:
                result.unresolved_parents.append(f"{rec.external_id} -> {rec.parent_external_id}")
                continue
            entity_id = ids[rec.external_id]
            cur.execute(
                "select l.parent_id, l.parent_origin, i.source_parent_external_id, e.name "
                "from location l join entity e on e.id = l.id "
                "join identifier i on i.entity_id = l.id and i.source_system = %s "
                "where l.id = %s",
                (source, entity_id),
            )
            current_parent, parent_origin, last_parent, name = cur.fetchone()
            if parent_origin == "operator":
                # keep the operator's placement; a changed source placement is a proposal
                if parent_id != current_parent and rec.parent_external_id != last_parent:
                    cur.execute("select name from entity where id = %s", (current_parent,))
                    row = cur.fetchone()
                    pid = _propose_disagreement(
                        cur,
                        source,
                        entity_id,
                        rec.external_id,
                        "parent",
                        row[0] if row else None,
                        rec.parent_external_id,
                    )
                    result.disagreements.append(
                        Disagreement(
                            rec.external_id,
                            name,
                            "parent",
                            row[0] if row else None,
                            rec.parent_external_id,
                            pid,
                        )
                    )
            else:
                cur.execute(
                    "update location set parent_id = %s where id = %s", (parent_id, entity_id)
                )
            cur.execute(
                "update identifier set source_parent_external_id = %s "
                "where source_system = %s and external_id = %s",
                (rec.parent_external_id, source, rec.external_id),
            )

        for col in getattr(adapter, "collections", lambda: ())():
            _upsert_collection(cur, run_id, source, col, result)

        if not partial:
            _flag_missing(cur, run_id, source, records, ids, result)
        cur.execute(
            """
            update load_run set finished_at = now(), created = %s, updated = %s,
                unchanged = %s, missing = %s, reinstated = %s where id = %s
            """,
            (
                result.created,
                result.updated,
                result.unchanged,
                len(result.missing),
                result.reinstated,
                run_id,
            ),
        )
    return result
