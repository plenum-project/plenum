"""Locations a source stopped listing: what they are, and the answer to them.

A load flags a location its source used to list and the file did not
(`identifier.missing_since`, with the load that set it in `missing_run`).
The flag is a question, not a change: nothing is hidden, removed or retired.
The completeness check `missing_unresolved` holds the place's spatial area
back until a person answers it, one of two ways:

- **still there**: the file was not the whole list. `review_missing` takes
  the flag off and keeps who said so and why.
- **retire it**: remove the location (`remove`). A removed location is not
  counted as unreviewed.

A later load that lists the location again answers it too, as before.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import _resolve
from plenum.ops.results import Result

STILL_THERE = "still_there"


@dataclass
class MissingLocation:
    id: str
    name: str
    curie: str
    source_system: str
    external_id: str
    missing_since: Any
    run: int | None  # the load that flagged it; None when not known
    run_file: str | None  # that load's file
    under: str | None  # its parent's name


@dataclass
class MissingResult(Result):
    """The flagged locations, and by which load: `runs` is {run id: how many}."""

    total: int = 0
    runs: dict[str, int] = field(default_factory=dict)
    locations: list[MissingLocation] = field(default_factory=list)
    offset: int = 0


@dataclass
class ReviewMissingResult(Result):
    action: str = "review-missing"
    decision: str = STILL_THERE
    committed: bool = False
    total: int = 0  # flags the decision covers
    locations: list[MissingLocation] = field(default_factory=list)  # the first of them
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


_SELECT = """
    select e.id::text, e.name, b.curie, i.source_system, i.external_id, i.missing_since,
           i.missing_run, r.source_ref, pe.name
    from identifier i
    join entity e on e.id = i.entity_id
    join brick_class b on b.iri = e.brick_class
    left join load_run r on r.id = i.missing_run
    left join location l on l.id = e.id
    left join entity pe on pe.id = l.parent_id
    where i.missing_since is not null
      and e.origin <> 'operator-removed'
      and (%(source)s::text is null or i.source_system = %(source)s)
      and (%(run)s::bigint is null or i.missing_run = %(run)s)
      and (%(ids)s::uuid[] is null or e.id = any(%(ids)s::uuid[]))
      and (%(under)s::uuid is null or e.id = %(under)s
           or exists (select 1 from location_ancestor la
                      where la.location_id = e.id and la.ancestor_id = %(under)s))
    order by i.missing_run nulls last, pe.name nulls first, e.name
"""


def _flagged(
    cur: psycopg.Cursor,
    source: str | None,
    run: int | None,
    ids: list[str] | None,
    under: str | None,
) -> list[MissingLocation]:
    under_id = _resolve(cur, under)[0] if under else None
    cur.execute(_SELECT, {"source": source, "run": run, "ids": ids, "under": under_id})
    return [MissingLocation(*r) for r in cur.fetchall()]


def missing_locations(
    conn: psycopg.Connection,
    source: str | None = None,
    run: int | None = None,
    under: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> MissingResult:
    """The locations a source stopped listing and nobody has answered yet,
    narrowed to a source, to the load that flagged them, or to a place."""
    with conn.cursor() as cur:
        rows = _flagged(cur, source, run, None, under)
    conn.rollback()
    runs: dict[str, int] = {}
    for m in rows:
        key = str(m.run) if m.run is not None else "unknown"
        runs[key] = runs.get(key, 0) + 1
    limit = max(1, min(limit, 500))
    return MissingResult(len(rows), runs, rows[offset : offset + limit], offset)


def review_missing(
    conn: psycopg.Connection,
    decision: str = STILL_THERE,
    run: int | None = None,
    ids: list[str] | None = None,
    under: str | None = None,
    source: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> ReviewMissingResult:
    """Answer the flags of one load (`run`), of chosen locations (`ids`), or
    of everything in a place (`under`): they are still there, the file was
    not the whole list. The flag comes off and the answer is kept. Dry run
    unless commit=True."""
    result = ReviewMissingResult(decision=decision)
    if decision != STILL_THERE:
        result.problems.append(
            f"the decision here is '{STILL_THERE}' (the file was not the whole list). "
            "To retire a location the source really dropped, remove it (remove_location)."
        )
        return result
    if run is None and not ids and not under:
        result.problems.append(
            "say which flags: the load that set them (`run`), the locations (`ids`), "
            "or a place (`under`)"
        )
        return result
    try:
        with conn.cursor() as cur:
            rows = _flagged(cur, source, run, ids, under)
            result.total, result.locations = len(rows), rows[:25]
            if not rows:
                result.problems.append("nothing flagged matches")
            for m in rows:
                cur.execute(
                    "insert into missing_review (entity_id, source_system, external_id, "
                    "missing_since, missing_run, decision, decided_by, note) "
                    "values (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (m.id, m.source_system, m.external_id, m.missing_since, m.run, decision,
                     by, note),
                )  # fmt: skip
                cur.execute(
                    "update identifier set missing_since = null, missing_run = null "
                    "where entity_id = %s and source_system = %s",
                    (m.id, m.source_system),
                )
    except ValueError as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
