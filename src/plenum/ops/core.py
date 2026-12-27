"""The operations: one function each, structured in, structured out.

Every front (CLI, MCP server, screens) calls these and holds no logic of its
own. Loads are dry-run by default: the work runs inside a transaction and is
rolled back unless `commit=True`, so the caller sees the diff and the
counts before anything is written (N-10). Nothing here reaches a controller.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.adapters import enrich as _enrich
from plenum.adapters import loader as _loader
from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.mapped_csv import MappedCsvAdapter
from plenum.db import migrate as _migrate
from plenum.db.migrate import applied_migrations, available_migrations
from plenum.export.brick import export_graph
from plenum.ops.results import Count, Result, RunResult
from plenum.ops.settings import get_setting

# --- schema ----------------------------------------------------------------


@dataclass
class MigrateResult(Result):
    applied: list[str] = field(default_factory=list)
    current: list[str] = field(default_factory=list)
    # Brick worked out again from the copy in use (0.46.0): what was used, in words
    brick_refreshed: str | None = None
    # ... or why it could not be, and what to do; the migrations still stand
    brick_problem: str | None = None


def migrate(conn: psycopg.Connection) -> MigrateResult:
    """Apply pending migrations (always commits; a migration is not a model fact)."""
    applied = _migrate(conn)
    # ASHRAE 223 (0.36.0) needs no step of its own: where no 223 release is
    # loaded yet, the copy inside Plenum is
    from plenum.s223.load import ensure_loaded

    if ensure_loaded(conn):
        conn.commit()
    result = MigrateResult(applied=applied, current=sorted(applied_migrations(conn)))
    # Nor does a release that works more out of Brick (0.46.0): what Plenum
    # derives from the Brick already loaded is worked out again, from the copy
    # kept in the database, with no file to hand (brick.load.refresh)
    from plenum.brick.load import RefreshError, needs_refresh, refresh

    try:
        if needs_refresh(conn):
            stats = refresh(conn)
            result.brick_refreshed = f"Brick {stats.brick_version}, from {stats.source}"
        else:
            conn.rollback()
    except RefreshError as exc:
        conn.rollback()
        result.brick_problem = str(exc)
    return result


def migrations_pending(conn: psycopg.Connection) -> list[str]:
    done = applied_migrations(conn)
    conn.rollback()
    return [v for v, _ in available_migrations() if v not in done]


@dataclass
class BrickLoadResult(Result):
    brick_version: str = ""
    classes: int = 0
    deprecated: int = 0
    subclass_edges: int = 0
    # which Brick was read, in words
    source: str = ""
    # True: the Brick already loaded was worked out again, from its kept copy
    refreshed: bool = False


def brick_load(
    conn: psycopg.Connection, file: str | Path | None = None, packaged: bool = False
) -> BrickLoadResult:
    """Load Brick into `brick_class`. `file`: a Brick.ttl from Brick's releases
    page. `packaged`: the copy packaged with the `brick` extra. Neither: the
    Brick already loaded is worked out again from the copy Plenum kept, with
    no file to hand (0.46.0), and where none is loaded yet the packaged copy
    is loaded. Classes are added and updated, never removed, so loading again
    is safe. Raises `brick.load.RefreshError` saying what to do when the
    Brick in use cannot be found again."""
    from plenum.brick.load import load_ontology, loaded_version, refresh

    if file is None and not packaged and loaded_version(conn) is not None:
        stats = refresh(conn)
        refreshed = True
    else:
        conn.rollback()
        stats = load_ontology(conn, file)
        stats.source = Path(file).name if file is not None else "the copy packaged with brickschema"
        refreshed = False
    return BrickLoadResult(
        brick_version=stats.brick_version,
        classes=stats.classes,
        deprecated=stats.deprecated,
        subclass_edges=stats.subclass_edges,
        source=stats.source,
        refreshed=refreshed,
    )


# --- loads -----------------------------------------------------------------


@dataclass
class MissingItem:
    external_id: str
    name: str
    curie: str
    missing_since: Any


@dataclass
class LoadLocationsResult(RunResult):
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    reinstated: int = 0
    attributes: int = 0
    collections: int = 0
    memberships: int = 0
    skipped_removed: int = 0  # listed by the source, removed by the operator: left alone
    under: str | None = None  # loaded into this one location
    linked: str | None = None  # the target was linked to this external id on the way in
    skipped_other: int = 0  # rows for other locations at the target's level, left out
    hidden: int = 0  # new buildings this load hid (`hidden=True`)
    missing: list[MissingItem] = field(default_factory=list)
    # of `missing`, the ones this load flags (the rest an earlier load left flagged)
    flagged: list[MissingItem] = field(default_factory=list)
    unresolved_parents: list[str] = field(default_factory=list)
    unknown_classes: list[str] = field(default_factory=list)
    disagreements: list[Any] = field(default_factory=list)  # source vs operator: proposals raised
    locations: Count = field(default_factory=lambda: Count(0, 0))  # with a parent, of all loaded


def _finish(conn: psycopg.Connection, result: RunResult, commit: bool) -> None:
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
        result.committed = False
        result.run_id = None


def load_locations(
    conn: psycopg.Connection,
    file: str | Path,
    mapping: str | Path | None = None,
    source: str = "csv",
    commit: bool = False,
    under: str | None = None,
    hidden: bool = False,
    partial: bool = False,
) -> LoadLocationsResult:
    """Load a spatial export. Dry run unless `commit`.

    `partial=True` (0.18.6): the file is an addition, not the full list for
    the places it covers. What it holds is added and updated and nothing
    already there is marked as no longer listed. The way to add one building.

    `hidden=True` hides the buildings this load makes (0.13.1): a whole
    portfolio goes in and stays out of view until a building is shown. A
    building already in the model keeps the setting it has.

    `mapping` is a TOML mapping file for a vendor export (`examples/mappings/`)
    or the name of a saved or package mapping; without one the file is the
    reference CSV adapter's layout. `under` loads the file into one location
    (id, external id or exact name): rows below it go under it, its own row
    is matched (linking it if it has no identifier in this source yet), and
    rows for other locations at its level are left out.
    """
    if mapping:
        from plenum.ops.source import resolve_mapping

        adapter = MappedCsvAdapter(file, resolve_mapping(conn, mapping))
    else:
        adapter = CsvLocationAdapter(file, source)
    result = LoadLocationsResult(source_system=adapter.source_system, source_ref=Path(file).name)
    try:
        r = _loader.load_locations(conn, adapter, under=under, partial=partial)
    except _loader.TargetError as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    except Exception:
        conn.rollback()
        raise
    result.run_id = r.run_id
    if hidden:
        from plenum.ops.edit import _BUILDING_CLASSES

        with conn.cursor() as cur:
            # made by this load = made in this transaction: `created_at` defaults
            # to the transaction's own timestamp
            cur.execute(
                f"""
                update location l set hidden = true from entity e
                where e.id = l.id and e.created_at = transaction_timestamp()
                  and not l.hidden and e.brick_class in ({_BUILDING_CLASSES})
                """  # noqa: S608
            )
            result.hidden = cur.rowcount
        if result.hidden:
            result.notes.append(
                f"{result.hidden} new building(s) are hidden: show one from the tree "
                "(Show hidden) when you start on it"
            )
    for name in (
        "created",
        "updated",
        "unchanged",
        "reinstated",
        "attributes",
        "collections",
        "memberships",
        "skipped_removed",
        "under",
        "linked",
        "skipped_other",
        "unresolved_parents",
        "unknown_classes",
        "disagreements",
    ):
        setattr(result, name, getattr(r, name))
    result.missing = [
        MissingItem(m.external_id, m.name, m.curie, m.missing_since) for m in r.missing
    ]
    result.flagged = [
        MissingItem(m.external_id, m.name, m.curie, m.missing_since) for m in r.flagged
    ]
    if result.flagged:
        # The consequence, first and in words: a count among the others was
        # read past (a one-building file flagged a site's other 38 buildings).
        n, listed = len(result.flagged), r.created + r.updated + r.unchanged + r.reinstated
        names = ", ".join(m.name for m in result.flagged[:5]) + (" …" if n > 5 else "")
        does = "are" if commit else "will be"
        result.notes.insert(
            0,
            f"{n} location(s) already in Plenum are not in this file and {does} marked as no "
            f"longer listed by {adapter.source_system}: {names}. That is right only if this "
            f"file is the full list for the places it covers (it lists {listed}). If it only "
            "adds or updates some of them, load it as an addition (partial=true): nothing is "
            "marked then. Marked by mistake: review_missing takes the marks off.",
        )
    touched = r.created + r.updated + r.unchanged + r.reinstated
    result.locations = Count(have=touched - len(r.unresolved_parents), population=touched)
    for item in r.unknown_classes:
        result.problems.append(f"unknown brick class: {item}")
    for item in r.unresolved_parents:
        result.problems.append(f"unresolved parent: {item}")
    if r.linked:
        result.notes.append(f"linked {r.under} to {adapter.source_system} {r.linked}")
    if r.skipped_other:
        result.notes.append(
            f"{r.skipped_other} row(s) for other locations at {r.under}'s level were left out"
        )
    for d in r.disagreements:
        what = "calls it" if d.field == "name" else "puts it under"
        result.notes.append(
            f"{adapter.source_system} {what} {d.source_value!r}; you set {d.operator_value!r}, "
            "which stays — the question is in Review"
        )
    _finish(conn, result, commit)
    return result


@dataclass
class LoadAttributesResult(RunResult):
    matched: int = 0
    attributes: int = 0
    identifiers_added: int = 0
    unmatched: list[str] = field(default_factory=list)
    rows: Count = field(default_factory=lambda: Count(0, 0))  # matched, of all rows
    # rows given in the call (0.14.4): a dry run keeps them and names the plan
    plan: str | None = None


ATTRIBUTE_PLAN = "attribute_rows"


def load_attributes(
    conn: psycopg.Connection,
    file: str | Path | None = None,
    mapping: str | Path | None = None,
    commit: bool = False,
    *,
    rows: list[dict[str, Any]] | None = None,
    spec: dict[str, Any] | None = None,
    name: str | None = None,
    plan: str | None = None,
    by: str | None = None,
) -> LoadAttributesResult:
    """Enrichment load: attributes from a secondary source onto existing
    entities. Nothing is created; unmatched rows are reported.

    From a file: `file` and `mapping` (a TOML mapping). From rows given in
    the call (0.14.4): `rows`, a list of {column: value}, and `spec`, the
    mapping's sections as a dict; `name` is what the load is filed under. A
    dry run of rows keeps them as a plan and returns its id: `plan` with
    `commit` loads exactly what was shown, so the rows travel once."""
    from plenum.ops.equipment_table import _load_plan, _save_plan

    ways = (file is not None or mapping is not None, rows is not None, plan is not None)
    if sum(ways) != 1:
        raise ValueError(
            "give a file with its mapping, or rows with a spec, or a plan: one of them"
        )
    kept: dict[str, Any] | None = None
    if plan is not None:
        if spec is not None or name is not None:
            raise ValueError("a plan is loaded as it was shown: give rows again to change it")
        with conn.cursor() as cur:
            kept = _load_plan(cur, plan, ATTRIBUTE_PLAN)
        conn.rollback()
        load = _enrich.EnrichmentLoad.from_rows(kept["rows"], kept["spec"], kept["name"])
    elif rows is not None:
        if spec is None:
            raise ValueError("rows need a spec: {source, match, attributes}")
        label = (name or "rows").strip()[:120] or "rows"
        load = _enrich.EnrichmentLoad.from_rows(rows, spec, label)
        kept = {"rows": load.given, "spec": spec, "name": label}
    else:
        if file is None or mapping is None:
            raise ValueError("a file needs its mapping, and a mapping its file")
        load = _enrich.EnrichmentLoad(file, mapping)
    result = LoadAttributesResult(source_system=load.source_system, source_ref=load.name)
    try:
        r = _enrich.load_attributes(conn, load)
        if plan is not None and commit:
            with conn.cursor() as cur:
                cur.execute(
                    "update import_plan set committed_at = now() "
                    "where id = %s and committed_at is null",
                    (plan,),
                )
                if cur.rowcount != 1:  # two commits of one plan at once
                    raise ValueError(f"plan {plan} was already loaded")
    except Exception:
        conn.rollback()
        raise
    result.run_id = r.run_id
    result.matched = r.matched
    result.attributes = r.attributes
    result.identifiers_added = r.identifiers_added
    result.unmatched = list(r.unmatched)
    result.rows = Count(have=r.matched, population=r.matched + len(r.unmatched))
    for item in r.unmatched:
        result.problems.append(f"unmatched: {item}")
    _finish(conn, result, commit)
    if kept is not None and not commit:
        result.plan = plan or _save_plan(conn, None, kept, by, ATTRIBUTE_PLAN)
    return result


# --- export and validation ---------------------------------------------------


@dataclass
class ExportResult(Result):
    triples: int = 0
    path: str | None = None
    base: str = ""


def export_brick(
    conn: psycopg.Connection,
    out: str | Path | None = None,
    base: str = "urn:plenum:",
    s223: bool = False,
) -> ExportResult:
    """Serialize the model as Brick Turtle; to a file if `out` is given.
    `s223`: say it in ASHRAE 223 as well, on the same things (each has its
    Brick class and its 223 class, Brick's relations and 223's): one file
    for a reader of either standard."""
    graph = export_graph(conn, base)
    if s223:
        from plenum.s223.export import add_223
        from plenum.s223.load import ensure_loaded

        ensure_loaded(conn)
        add_223(graph, conn, base)
    conn.rollback()  # read-only
    result = ExportResult(triples=len(graph), base=base)
    if out is not None:
        graph.serialize(destination=str(out), format="turtle")
        result.path = str(out)
    return result


@dataclass
class ValidateResult(Result):
    ok: bool = True
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    triples: int = 0
    source: str = "model"  # or the file validated
    brick: str = ""  # the Brick it was validated against
    summary: dict[str, int] = field(default_factory=dict)  # findings by Brick's message
    # 0.12.1, the model only. `findings`: what is above, taken apart, so one
    # can be approved. `deviations`: findings a person approved, each with its
    # reason — not in `violations`, `warnings` or `summary`, and they do not
    # fail the model. `stale`: approvals the check no longer reports.
    findings: list[Any] = field(default_factory=list)
    deviations: list[Any] = field(default_factory=list)
    stale: list[Any] = field(default_factory=list)


def run_brick_check(
    conn: psycopg.Connection | None = None,
    file: str | Path | None = None,
    base: str = "urn:plenum:",
):
    """The check itself -> (what `brick.validate` found, the Brick used,
    triples). `validate_brick` is this with the approved deviations applied."""
    from plenum.brick.load import stored_release
    from plenum.brick.validate import validate_file, validate_graph

    ontology, brick = None, "the copy packaged with brickschema"
    if conn is not None:
        kept = stored_release(conn)
        conn.rollback()
        if kept is not None:
            ontology, brick = kept
    if file is not None:
        r = validate_file(str(file), base, ontology)
        triples = 0
    else:
        if conn is None:
            raise ValueError("validate_brick needs a connection or a file")
        graph = export_graph(conn, base)
        conn.rollback()
        r = validate_graph(graph, base, ontology)
        triples = len(graph)
    r.brick = brick
    r.triples = triples
    return r


def validate_brick(
    conn: psycopg.Connection | None = None,
    file: str | Path | None = None,
    base: str = "urn:plenum:",
) -> ValidateResult:
    """SHACL-validate the model (from the database) or a Turtle file, against
    the Brick that is loaded: the release file `brick-load --file` kept, else
    the copy packaged with `brickschema`. `brick` in the result says which.

    For the model, a finding a person approved (`ops.approve_deviations`) is
    reported under `deviations` with its reason and does not fail the check."""
    from plenum.ops.deviations import deviations as _in_force
    from plenum.ops.deviations import split as _split

    r = run_brick_check(conn, file, base)
    result = ValidateResult(source=str(file)) if file is not None else ValidateResult()
    result.triples = r.triples
    result.brick = r.brick
    violations, warnings = list(r.violations), list(r.warnings)
    if file is None and conn is not None and r.findings:
        result.findings, approved, result.stale = _split(conn, r.findings)
        for finding, deviation in approved:
            result.deviations.append(deviation)
            said = violations if finding.severity == "violation" else warnings
            if finding.text in said:
                said.remove(finding.text)
    elif file is None and conn is not None:
        result.stale = _in_force(conn).deviations
    for block in (*violations, *warnings):
        said = next(
            (ln.split("Message:", 1)[1].strip() for ln in block.splitlines() if "Message:" in ln),
            "(no message)",
        )
        # a message that names a node is one finding per node: count the kind
        said = re.sub(rf"<{re.escape(base)}[^>]*>", "<a node>", said)
        result.summary[said] = result.summary.get(said, 0) + 1
    result.ok = not violations
    result.violations = violations
    result.warnings = warnings
    return result


# --- reading the model --------------------------------------------------------


@dataclass
class ClassCount:
    curie: str
    entities: int


@dataclass
class StatusResult(Result):
    by_class: list[ClassCount] = field(default_factory=list)
    roots: int = 0
    missing_from_source: int = 0
    migrations_pending: list[str] = field(default_factory=list)
    # the sample building's values are made up (`plenum demo values`, 0.40.0):
    # every front says so wherever it shows them
    simulated_values: bool = False


def status(conn: psycopg.Connection) -> StatusResult:
    with conn.cursor() as cur:
        cur.execute(
            """
            select b.curie, count(*) from entity e
            join brick_class b on b.iri = e.brick_class
            group by b.curie order by count(*) desc, b.curie
            """
        )
        by_class = [ClassCount(curie, n) for curie, n in cur.fetchall()]
        cur.execute("select count(*) from location_spatial where parent_id is null")
        roots = cur.fetchone()[0]
        cur.execute("select count(*) from missing_from_source")
        missing = cur.fetchone()[0]
    conn.rollback()
    return StatusResult(
        by_class=by_class,
        roots=roots,
        missing_from_source=missing,
        migrations_pending=migrations_pending(conn),
        simulated_values=bool(get_setting(conn, "demo.values_from")),
    )


@dataclass
class Attribute:
    key: str
    value: Any
    unit: str | None
    source_system: str
    confidence: float
    source_ref: str | None = None


@dataclass
class SourceView:
    """What one source calls a location and where it puts it."""

    external_id: str
    name: str | None = None
    parent_external_id: str | None = None


@dataclass
class Node:
    id: str
    name: str
    curie: str
    space_type: str | None = None
    identifiers: dict[str, str] = field(default_factory=dict)
    attributes: list[Attribute] = field(default_factory=list)
    children: list[Node] = field(default_factory=list)
    child_count: int = 0  # visible children, even past `depth`
    origin: str = "source"  # source | operator (no source has it)
    name_origin: str = "source"  # whose name is shown: the source's or the operator's
    parent_origin: str = "source"
    sources: dict[str, SourceView] = field(default_factory=dict)  # per source system
    edits: list[Any] = field(default_factory=list)  # the operator's edits, oldest first
    defs: list[Any] = field(default_factory=list)  # the keys this class is expected to have
    all_attributes: list[Attribute] = field(
        default_factory=list
    )  # every source's value, not just the current
    kind: str = "location"  # location | equipment | point
    # a location out of view (0.13.1): a hidden building, what is under one, or a
    # site with every building hidden. `hidden_set` is the building's own flag.
    hidden: bool = False
    hidden_set: bool = False
    hidden_children: int = 0  # locations under it that are out of view
    aliases: list[str] = field(default_factory=list)  # a building's other names
    # equipment: the connection that IS this device, if any; point: where it is read from
    connection: dict[str, Any] | None = None
    point: dict[str, Any] | None = None


@dataclass
class TreeResult(Result):
    roots: list[Node] = field(default_factory=list)
    depth: int = 0
    nodes: int = 0
    # a `root` name that several things share (0.43.2): nothing is returned,
    # and each match is listed with its building, to be asked for again as
    # "Name (Building)" or by id
    ambiguous: list[dict[str, Any]] = field(default_factory=list)

    def refusal(self, root: str) -> str:
        """What to say when `root` named nothing, or more than one thing."""
        if not self.ambiguous:
            return f"no location named {root!r}; omit `root` to list every site"
        said = "; ".join(
            f"{m['name']} ({m['building']})" if m["building"] else f"{m['name']} [{m['id']}]"
            for m in self.ambiguous
        )
        return (
            f"{len(self.ambiguous)} things are named {root!r}: {said}. "
            f'Ask again as "{self.ambiguous[0]["name"]} (<building>)" or by id.'
        )


def _building_of(cur: Any, ids: list[str]) -> dict[str, str | None]:
    """Each entity's building, by name: the building it is, or the one its
    location is in (equipment and points by where they are located)."""
    from plenum.ops.mechanical import _BUILDINGS

    if not ids:
        return {}
    cur.execute(
        f"""
        with recursive start as (
            select e.id, coalesce(l.id, eq.location_id, p.location_id, pe.location_id) as at
            from entity e
            left join location l on l.id = e.id
            left join equipment eq on eq.id = e.id
            left join point p on p.id = e.id
            left join equipment pe on pe.id = p.equipment_id
            where e.id = any(%(ids)s::uuid[])
        ), up as (
            select s.id, s.at as loc, 0 as hop from start s where s.at is not null
            union all
            select u.id, l.parent_id, u.hop + 1 from up u join location l on l.id = u.loc
            where l.parent_id is not null
        )
        select distinct on (u.id) u.id::text, b.name
        from up u join entity b on b.id = u.loc
        where b.brick_class in ({_BUILDINGS})
        order by u.id, u.hop
        """,  # noqa: S608
        {"ids": ids},
    )
    found = dict(cur.fetchall())
    return {i: found.get(i) for i in ids}


def tree(
    conn: psycopg.Connection,
    root: str | None = None,
    depth: int = 2,
    attributes: bool = True,
    equipment: bool = True,
    hidden: bool = False,
) -> TreeResult:
    """The location tree from `root` (a site name, external id or uuid; None =
    every root) down `depth` levels, with provenance on every attribute.

    Hidden buildings, and the sites hidden with them, are left out unless
    `hidden=True` (0.13.1): the tree is what the operator is working on, not
    the whole portfolio. A `root` asked for by name is given whether hidden
    or not — naming it is asking for it.

    Under a location: its sub-locations, the points that measure the space
    itself (bound to it, not to an equipment), and — unless
    `equipment=False` — the equipment located there. Spatial asks for
    it without: the mechanical side has its own tree (decisions 2026-11-10),
    and a building with every box located in it is not a spatial tree."""
    from plenum.ops.attributes import defs_for as _defs_for
    from plenum.ops.edit import aliases as _aliases
    from plenum.ops.edit import edits as _edits
    from plenum.ops.mechanical import _BUILDINGS

    with conn.cursor() as cur:
        if root is None:
            cur.execute(
                "select l.id::text from location_spatial l join entity e on e.id = l.id "
                "where l.parent_id is null and (%s or not location_hidden(l.id)) "
                "order by e.name",
                (hidden,),
            )
            root_ids = [r[0] for r in cur.fetchall()]
        else:
            cur.execute(
                """
                select distinct e.id::text from entity e
                left join location_visible l on l.id = e.id
                left join identifier i on i.entity_id = e.id
                where (e.name = %(s)s or i.external_id = %(s)s or e.id::text = %(s)s
                       or exists (select 1 from alt_name a
                                  where a.entity_id = e.id and lower(a.name) = lower(%(s)s)))
                  and (l.id is not null or e.kind in ('equipment', 'point', 'collection'))
                  and e.origin <> 'operator-removed'
                """,
                {"s": root},
            )
            root_ids = [r[0] for r in cur.fetchall()]
            # "Level 02 (North Tower)": the name, in that building
            m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", root.strip())
            if not root_ids and m:
                cur.execute(
                    """
                    select distinct e.id::text from entity e
                    left join location_visible l on l.id = e.id
                    where e.name = %(s)s
                      and (l.id is not null or e.kind in ('equipment', 'point', 'collection'))
                      and e.origin <> 'operator-removed'
                    """,
                    {"s": m.group(1)},
                )
                inside = _building_of(cur, [r[0] for r in cur.fetchall()])
                want = m.group(2).strip().lower()
                root_ids = [i for i, b in inside.items() if b and b.lower() == want]
            by_source = False
            if len(root_ids) > 1:
                # asked by an id or a source id, the matches are what was asked
                # for (a meter ID and an account number may be the same digits)
                cur.execute(
                    "select exists (select 1 from identifier where external_id = %(s)s) "
                    "or exists (select 1 from entity where id::text = %(s)s)",
                    {"s": root},
                )
                by_source = bool(cur.fetchone()[0])
            if len(root_ids) > 1 and not by_source:
                # several things share the name: say which, return none of them
                where = _building_of(cur, root_ids)
                cur.execute(
                    "select id::text, name from entity where id = any(%s::uuid[])", (root_ids,)
                )
                names = dict(cur.fetchall())
                result = TreeResult(depth=depth)
                result.ambiguous = sorted(
                    (
                        {"id": i, "name": names.get(i, root), "building": where.get(i)}
                        for i in root_ids
                    ),
                    key=lambda d: (d["building"] or "", d["name"]),
                )
                return result
        result = TreeResult(depth=depth)
        # looked up for all of a node's children at once (0.17.8), not one
        # query per child: a floor of several hundred rooms is one query each
        names_for: dict[str, list[str]] = {}
        sources_for: dict[str, list[tuple]] = {}

        def fetch_for(ids: list[str]) -> None:
            for i in ids:
                names_for[i] = []
                sources_for[i] = []
            cur.execute(
                "select entity_id::text, name from alt_name where entity_id = any(%s::uuid[]) "
                "order by created_at, name",
                (ids,),
            )
            for i, name in cur.fetchall():
                names_for[i].append(name)
            cur.execute(
                "select entity_id::text, source_system, external_id, source_name, "
                "source_parent_external_id from identifier where entity_id = any(%s::uuid[])",
                (ids,),
            )
            for i, *row in cur.fetchall():
                sources_for[i].append(tuple(row))

        def build(entity_id: str, level: int, within: bool | None = None) -> Node:
            # Hidden is a building's flag (0.13.1), so everything in a building
            # is hidden exactly when the building is. `within` is that answer,
            # handed down from the building: `location_hidden` walks the tree
            # and is not asked again for each floor and each room (0.17.8; a
            # floor of 500 rooms asked it a thousand times). None: not known to
            # be in a building yet, so find out once.
            if within is None:
                cur.execute(
                    f"""
                    with recursive up as (
                        select l.id, l.parent_id from location l where l.id = %(id)s
                        union all
                        select p.id, p.parent_id from up u join location p on p.id = u.parent_id
                    )
                    select location_hidden(%(id)s) where exists (
                        select 1 from up join entity e on e.id = up.id
                        where e.brick_class in ({_BUILDINGS})
                    )
                    """,  # noqa: S608
                    {"id": entity_id},
                )
                row = cur.fetchone()
                within = row[0] if row else None
            fast = within is not None
            cur.execute(
                """
                select e.name, b.curie, l.space_type, e.origin, e.name_origin,
                       coalesce(l.parent_origin, 'operator'), e.kind,
                       case e.kind
                         when 'location' then
                           case when %(fast)s then
                             case when %(hidden)s or not %(within)s then
                               (select count(*) from location_spatial c where c.parent_id = l.id)
                             else 0 end
                           else
                             (select count(*) from location_spatial c where c.parent_id = l.id
                               and (%(hidden)s or not location_hidden(c.id)))
                           end
                           + (select count(*) from point p
                               where p.location_id = l.id and p.equipment_id is null)
                           + case when %(equipment)s then
                               (select count(*) from equipment q join entity qe on qe.id = q.id
                                 where q.location_id = l.id and qe.origin <> 'operator-removed')
                             else 0 end
                         when 'equipment' then
                           (select count(*) from point p where p.equipment_id = e.id)
                         when 'collection' then
                           (select count(*) from point p where p.collection_id = e.id)
                         else 0 end,
                       coalesce(l.hidden, false),
                       case when %(fast)s then %(within)s
                            when e.kind = 'location' then location_hidden(e.id)
                            else false end,
                       case when %(fast)s then
                           case when %(within)s then
                             (select count(*) from location_spatial c where c.parent_id = l.id)
                           else 0 end
                         when e.kind = 'location' then
                           (select count(*) from location_spatial c where c.parent_id = l.id
                               and location_hidden(c.id))
                         else 0 end
                from entity e join brick_class b on b.iri = e.brick_class
                left join location l on l.id = e.id where e.id = %(id)s
                """,
                {
                    "id": entity_id,
                    "equipment": equipment,
                    "hidden": hidden,
                    "fast": fast,
                    "within": bool(within),
                },
            )
            (
                name,
                curie,
                space_type,
                origin,
                name_origin,
                parent_origin,
                kind,
                child_count,
                hidden_set,
                is_hidden,
                hidden_children,
            ) = cur.fetchone()
            node = Node(
                entity_id,
                name,
                curie,
                space_type,
                child_count=child_count,
                origin=origin,
                name_origin=name_origin,
                parent_origin=parent_origin,
                kind=kind,
                hidden=is_hidden,
                hidden_set=hidden_set,
                hidden_children=hidden_children,
            )
            if kind == "location":
                if entity_id not in names_for:
                    names_for[entity_id] = _aliases(cur, entity_id)
                node.aliases = names_for[entity_id]
            if kind == "equipment":
                cur.execute(
                    """
                    select c.id::text, c.label, c.kind, c.address, c.device_path, a.code,
                           cs.learned_points, cs.bound_points, cs.last_sample_at
                    from connection c
                    join connection_status cs on cs.id = c.id
                    join acquisition_node a on a.id = c.node_id
                    where c.equipment_id = %s
                    """,
                    (entity_id,),
                )
                row = cur.fetchone()
                if row:
                    node.connection = dict(
                        zip(
                            [
                                "id",
                                "label",
                                "kind",
                                "address",
                                "device_path",
                                "node",
                                "learned_points",
                                "bound_points",
                                "last_sample_at",
                            ],
                            row,
                            strict=True,
                        )
                    )
            elif kind == "point":
                cur.execute(
                    """
                    select p.topic, p.kind, p.unit, p.writable, cp.name, cp.external_id,
                           c.label, c.id::text, oe.name, p.located_in::text, le.name,
                           p.unit_origin, cp.unit, cp.unit_raw,
                           (select coalesce(b.label, replace(b.local_name, '_', ' '))
                              from entity pe join brick_class b on b.iri = pe.brick_class
                             where pe.id = p.id),
                           coalesce(p.equipment_id, p.location_id, p.collection_id)::text,
                           (select xe.name from entity xe
                             where xe.id = coalesce(p.equipment_id, p.location_id,
                                                    p.collection_id)),
                           (select s.ts from sample s where s.point_id = p.id
                             order by s.ts desc limit 1),
                           (select coalesce(s.value_num::text, s.value_bool::text, s.value_text)
                              from sample s where s.point_id = p.id order by s.ts desc limit 1),
                           (select s.ts from sample s where s.point_id = p.id
                             order by s.ts asc limit 1),
                           t.interval_s, c.enabled, c.kind, cp.attributes -> 'modbus',
                           cp.id is not null, now(),
                           (select s.raw from sample s where s.point_id = p.id
                             order by s.ts desc limit 1),
                           p.adjust_mul, p.adjust_div, p.adjust_add, p.convert_from,
                           (select n.label from acquisition_node n where n.id = c.node_id)
                    from point p
                    left join connection_point cp on cp.id = p.connection_point_id
                    left join connection c on c.id = cp.connection_id
                    left join tuning_profile t on t.id = c.tuning_id
                    left join entity oe on oe.id = p.equipment_id
                    left join entity le on le.id = p.located_in
                    where p.id = %s
                    """,
                    (entity_id,),
                )
                row = cur.fetchone()
                if row:
                    from plenum.ops import acquisition as _acq  # local: core is loaded first

                    *row, last_raw, mul, div, add, convert_from, source = row
                    *row, first_ts, interval_s, enabled, conn_kind, modbus, bound, now = row
                    node.point = dict(
                        zip(
                            [
                                "topic",
                                "kind",
                                "unit",
                                "writable",
                                "source_name",
                                "external_id",
                                "connection",
                                "connection_id",
                                "equipment",  # the equipment whose point it is, if one
                                "located_in_id",  # where an equipment's point physically is
                                "located_in",
                                "unit_origin",  # source: the device's; operator: set here
                                "source_unit",  # the unit the device reports, mapped
                                "source_unit_raw",  # as the device spells it
                                "class_label",  # what it is, in words, without the qualifier
                                "owner_id",  # the equipment, space or loop whose point it is
                                "owner",
                                "last_ts",
                                "last_value",
                            ],
                            row,
                            strict=True,
                        )
                    )
                    # is it being sampled, and since when is there history (0.18.10)
                    state, why = _acq.point_sampling(
                        bound,
                        enabled,
                        interval_s,
                        node.point["last_ts"],
                        now,
                        synced=conn_kind == "sync",
                    )
                    # its record id in the system that holds its history (0.30.8):
                    # what a row of imported history finds it by
                    cur.execute(
                        "select external_id from identifier "
                        "where entity_id = %s and source_system = 'historian'",
                        (entity_id,),
                    )
                    hid = cur.fetchone()
                    node.point["historian_id"] = hid[0] if hid else None
                    # the data source it comes through, by name, and whether that
                    # is a sync source: its "device" is then a site of the source
                    node.point["data_source"] = source
                    node.point["synced"] = conn_kind == "sync"
                    node.point["sampling"] = state
                    node.point["sampling_why"] = why
                    node.point["interval_s"] = interval_s
                    node.point["first_ts"] = first_ts  # the oldest sample still kept
                    # which of its samples go to the store, and by which rule (0.19.1)
                    from plenum.ops import sampling as _sampling

                    kept = _sampling.point_rule(cur, entity_id) if bound else None
                    (
                        node.point["kept"],
                        node.point["kept_by"],
                        node.point["kept_default"],
                    ) = kept or (None, None, None)
                    # how its number is made from what the device sends (0.21.0)
                    from plenum.ops import adjust as _adjust

                    adj = _adjust.Adjustment(mul, div, add, convert_from)
                    node.point["adjust"] = (
                        {
                            "multiply": mul,
                            "divide": div,
                            "add": add,
                            "convert_from": convert_from,
                            "words": adj.words(node.point["unit"]),
                        }
                        if adj.any
                        else None
                    )
                    node.point["last_raw"] = last_raw  # as the device sent it
                    # a virtual point: its formula as it reads now (0.21.0)
                    from plenum.ops import virtual as _virtual

                    vrow = _virtual._row(cur, node.id)
                    node.point["formula"] = (
                        _virtual.shown(
                            vrow[0],
                            _virtual._inputs(cur, vrow[1]),
                            next(o for o in vrow[4:] if o),
                            cur,
                        )
                        if vrow
                        else None
                    )
                    # a running total or not, and whether that is its own mark or
                    # the default for its class and source (0.49.1)
                    from plenum.ops import totalized as _totalized

                    mark = _totalized.of(cur, node.id)
                    node.point["totalized"] = mark.value(_totalized.metered_classes(cur))
                    node.point["totalized_from"] = "default" if mark.mark is None else "point"
                    node.point["object"] = _acq.object_tag(
                        conn_kind, node.point["external_id"], modbus
                    )
            if entity_id not in sources_for:
                cur.execute(
                    "select source_system, external_id, source_name, source_parent_external_id "
                    "from identifier where entity_id = %s",
                    (entity_id,),
                )
                sources_for[entity_id] = cur.fetchall()
            for src, ext, src_name, src_parent in sources_for[entity_id]:
                node.identifiers[src] = ext
                node.sources[src] = SourceView(ext, src_name, src_parent)
            if attributes:
                cur.execute(
                    "select key, value, unit, source_system, confidence, source_ref "
                    "from attribute_current where entity_id = %s order by key",
                    (entity_id,),
                )
                node.attributes = [Attribute(*row) for row in cur.fetchall()]
                cur.execute(
                    "select key, value, unit, source_system, confidence, source_ref "
                    "from attribute where entity_id = %s order by key, source_system",
                    (entity_id,),
                )
                node.all_attributes = [Attribute(*row) for row in cur.fetchall()]
                node.edits = _edits(cur, entity_id)
                node.defs = _defs_for(cur, curie)
            result.nodes += 1
            if level < depth:
                if kind == "location":
                    cur.execute(
                        """
                        select id::text from (
                            select l.id, e.name, 0 as grp from location_spatial l
                            join entity e on e.id = l.id where l.parent_id = %(id)s
                              and case when %(fast)s then %(hidden)s or not %(within)s
                                       else %(hidden)s or not location_hidden(l.id) end
                            union all
                            select q.id, e.name, 1 from equipment q join entity e on e.id = q.id
                            where %(equipment)s and q.location_id = %(id)s
                              and e.origin <> 'operator-removed'
                            union all
                            select p.id, e.name, 2 from point p join entity e on e.id = p.id
                            where p.location_id = %(id)s and p.equipment_id is null
                            union all
                            -- an equipment's point that is physically here (a VAV's
                            -- room sensor): shown, and still the equipment's
                            select p.id, e.name, 3 from point p join entity e on e.id = p.id
                            where p.located_in = %(id)s
                        ) x order by grp, name
                        """,
                        {
                            "id": entity_id,
                            "equipment": equipment,
                            "hidden": hidden,
                            "fast": fast,
                            "within": bool(within),
                        },
                    )
                elif kind == "equipment":
                    cur.execute(
                        "select p.id::text from point p join entity e on e.id = p.id "
                        "where p.equipment_id = %s order by e.name",
                        (entity_id,),
                    )
                elif kind == "collection":
                    cur.execute(
                        "select p.id::text from point p join entity e on e.id = p.id "
                        "where p.collection_id = %s order by e.name",
                        (entity_id,),
                    )
                else:
                    cur.execute("select null where false")
                child_ids = [r[0] for r in cur.fetchall()]
                if child_ids:
                    fetch_for(child_ids)
                for child_id in child_ids:
                    node.children.append(build(child_id, level + 1, within if fast else None))
            return node

        result.roots = [build(r, 0) for r in root_ids]
    conn.rollback()
    return result


@dataclass
class LoadRun:
    id: int
    source_system: str
    source_ref: str | None
    started_at: Any
    finished_at: Any
    created: int
    updated: int
    unchanged: int
    missing: int
    reinstated: int


@dataclass
class LoadRunsResult(Result):
    runs: list[LoadRun] = field(default_factory=list)


def load_runs(conn: psycopg.Connection, limit: int = 20) -> LoadRunsResult:
    """The most recent committed loads, newest first."""
    with conn.cursor() as cur:
        cur.execute(
            "select id, source_system, source_ref, started_at, finished_at, created, updated, "
            "unchanged, missing, reinstated from load_run order by id desc limit %s",
            (limit,),
        )
        runs = [LoadRun(*row) for row in cur.fetchall()]
    conn.rollback()
    return LoadRunsResult(runs=runs)
