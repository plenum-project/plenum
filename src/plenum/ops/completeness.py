"""Completeness checks: the registry and the report (R-23).

A check is a stage, a severity, and two queries over the same population:
the population itself and the members with the gap. Every count is against
the whole population, never the loaded side, and every check names the
source that would close it (CONTRIBUTING, "grounded data foundation").
Blocking checks are the stage gate; advisory checks are reported.

Checks live here as code so the report and the gate read one list. A site
config may later change a severity; it may not add values.

Each query takes one parameter, `%(scope)s`: a uuid[] of site ids, or NULL
for every site. `scoped(sql)` wraps a location query so it covers only the
sites asked for (the site itself and everything under it).
"""

from __future__ import annotations

from dataclasses import dataclass, field

import psycopg

from plenum.ops.results import Count, Result, Sample

# Class membership walks brick_subclass so rec:OperatingRoom counts as a
# rec:Room and rec:Hospital as a rec:Building, before or after brick-load.
_CLASS_TREE = """
with recursive class_tree as (
    select iri from brick_class where curie = %(root)s
    union
    select s.class_iri from brick_subclass s join class_tree t on t.iri = s.parent_iri
)
"""

_IN_SCOPE = """
(%(scope)s::uuid[] is null
 or e.id = any(%(scope)s::uuid[])
 or exists (select 1 from location_ancestor la
            where la.location_id = e.id and la.ancestor_id = any(%(scope)s::uuid[])))
"""

_LOCATIONS_OF_CLASS = (
    _CLASS_TREE  # noqa: S608
    + """
select e.id, e.name, b.curie
from entity e
join brick_class b on b.iri = e.brick_class
join location l on l.id = e.id
where e.brick_class in (select iri from class_tree) and """
    + _IN_SCOPE
)


@dataclass(frozen=True)
class Check:
    code: str
    stage: str
    severity: str  # blocking | advisory
    description: str
    closes_by: str  # the source that would close the gap
    population_sql: str
    gap_sql: str
    params: dict = field(default_factory=dict)


def _location_check(
    code: str,
    stage: str,
    severity: str,
    description: str,
    closes_by: str,
    root: str,
    gap_where: str,
    population_where: str | None = None,
) -> Check:
    population = _LOCATIONS_OF_CLASS
    if population_where:
        population += " and " + population_where.format(healthcare=_HEALTHCARE_ROOM)
    return Check(
        code=code,
        stage=stage,
        severity=severity,
        description=description,
        closes_by=closes_by,
        population_sql=population,
        gap_sql=population + " and " + gap_where,
        params={"root": root},
    )


# ASHRAE 170 is the ventilation standard for health care facilities: its
# space types are asked of a room only where they mean something. That is a
# healthcare room, a room of a building classed or described as healthcare,
# or a room of a building where some room already has one (the owner records
# them there). An academic or office building is not asked.
_HEALTHCARE_ROOM = """
(e.brick_class in (
    with recursive t as (
        select iri from brick_class where curie = 'rec:HealthcareRoom'
        union
        select s.class_iri from brick_subclass s join t on t.iri = s.parent_iri
    ) select iri from t)
 or e.id in (
    select la.location_id from location_ancestor la
    where la.ancestor_id in (
        select be.id from entity be where be.brick_class in (
            with recursive t as (
                select iri from brick_class where curie = 'rec:Hospital'
                union
                select s.class_iri from brick_subclass s join t on t.iri = s.parent_iri
            ) select iri from t)
        union
        select a.entity_id from attribute_current a
        where a.key = 'primary_function'
          and a.value::text ~* '(hospital|medical|clinic|health|surg|outpatient)'
        union
        select lb.ancestor_id from location_ancestor lb
        join location l2 on l2.id = lb.location_id
        join entity bb on bb.id = lb.ancestor_id
        join brick_class bc on bc.iri = bb.brick_class
         and bc.curie in ('rec:Building', 'rec:Hospital')
        where l2.space_type is not null)))
"""


_NO_ATTRIBUTE = (
    "not exists (select 1 from attribute_current a where a.entity_id = e.id and a.key = '{key}')"
)

CHECKS: tuple[Check, ...] = (
    _location_check(
        "building_without_site",
        "spatial",
        "blocking",
        "building with no site above it",
        "the space-management building export (site column), or the mapping's site constant",
        "rec:Building",
        "not exists (select 1 from location_ancestor la join entity a on a.id = la.ancestor_id "
        "join brick_class ab on ab.iri = a.brick_class "
        "where la.location_id = e.id and ab.curie = 'rec:Site')",
    ),
    _location_check(
        "room_without_level",
        "spatial",
        "blocking",
        "room with no level above it",
        "the space-management room export (floor column)",
        "rec:Room",
        "not exists (select 1 from location_ancestor la join entity a on a.id = la.ancestor_id "
        "join brick_class ab on ab.iri = a.brick_class "
        "where la.location_id = e.id and ab.curie = 'rec:Level')",
    ),
    Check(
        code="missing_unresolved",
        stage="spatial",
        severity="blocking",
        description="location the source stopped listing, not yet reviewed",
        closes_by="a review decision: still there, the file was not the whole list "
        "(review_missing), or retire it (remove the location)",
        population_sql="select e.id, e.name, b.curie from entity e "  # noqa: S608
        "join brick_class b on b.iri = e.brick_class join location l on l.id = e.id where "
        + _IN_SCOPE,
        gap_sql="select e.id, e.name, b.curie from entity e "  # noqa: S608
        "join brick_class b on b.iri = e.brick_class join location l on l.id = e.id "
        "join identifier i on i.entity_id = e.id and i.missing_since is not null where "
        # a removed location has had its review: that is the "retire" answer
        "e.origin <> 'operator-removed' and " + _IN_SCOPE,
    ),
    _location_check(
        "room_without_area",
        "spatial",
        "advisory",
        "room with no area",
        "the space-management room export (area column), or a drawing takeoff",
        "rec:Room",
        _NO_ATTRIBUTE.format(key="area"),
    ),
    _location_check(
        "room_without_height",
        "spatial",
        "advisory",
        "room with no ceiling height",
        "a secondary source: construction documents, a BIM room schedule, a field measurement "
        "(plenum load-attributes)",
        "rec:Room",
        _NO_ATTRIBUTE.format(key="height"),
    ),
    _location_check(
        "room_without_space_type",
        "spatial",
        "advisory",
        "room with no ASHRAE 170 space type (healthcare buildings)",
        "the mapping's room-type table, or a space_type review decision",
        "rec:Room",
        "l.space_type is null",
        population_where="{healthcare}",
    ),
)


@dataclass
class CheckResult:
    code: str
    stage: str
    severity: str
    description: str
    closes_by: str
    count: Count
    samples: list[Sample] = field(default_factory=list)

    @property
    def gap(self) -> int:
        return self.count.gap


@dataclass
class CompletenessResult(Result):
    site: str | None = None
    site_ids: list[str] = field(default_factory=list)
    stage: str | None = None
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def blocking(self) -> list[CheckResult]:
        return [c for c in self.checks if c.severity == "blocking" and c.gap]

    @property
    def passes(self) -> bool:
        return not self.blocking


def resolve_site(cur: psycopg.Cursor, site: str) -> list[str]:
    """Site ids for a name, a CURIE-less external id, or a uuid. Empty if none."""
    cur.execute(
        """
        select distinct e.id::text
        from entity e
        join brick_class b on b.iri = e.brick_class
        left join identifier i on i.entity_id = e.id
        where b.curie = 'rec:Site'
          and (e.name = %(s)s or i.external_id = %(s)s or e.id::text = %(s)s)
        """,
        {"s": site},
    )
    return [r[0] for r in cur.fetchall()]


def run_checks(
    conn: psycopg.Connection,
    site: str | None = None,
    stage: str | None = None,
    blocking_only: bool = False,
    sample_size: int = 5,
) -> CompletenessResult:
    result = CompletenessResult(site=site, stage=stage)
    with conn.cursor() as cur:
        scope: list[str] | None = None
        if site is not None:
            scope = resolve_site(cur, site)
            result.site_ids = scope
            if not scope:
                return result  # no such site: every count is 0 of 0
        for check in CHECKS:
            if stage and check.stage != stage:
                continue
            if blocking_only and check.severity != "blocking":
                continue
            params = dict(check.params, scope=scope)
            cur.execute("select count(*) from (" + check.population_sql + ") p", params)  # noqa: S608
            population = cur.fetchone()[0]
            cur.execute("select count(*) from (" + check.gap_sql + ") g", params)  # noqa: S608
            gap = cur.fetchone()[0]
            cur.execute(
                "select g.id::text, g.name, g.curie, "  # noqa: S608
                "(select min(external_id) from identifier i where i.entity_id = g.id) "
                "from (" + check.gap_sql + ") g order by g.name limit %(n)s",
                dict(params, n=sample_size),
            )
            samples = [Sample(*row) for row in cur.fetchall()]
            result.checks.append(
                CheckResult(
                    code=check.code,
                    stage=check.stage,
                    severity=check.severity,
                    description=check.description,
                    closes_by=check.closes_by,
                    count=Count(have=population - gap, population=population),
                    samples=samples,
                )
            )
    # blocking gaps first, then advisory gaps, then the clean checks
    result.checks.sort(key=lambda c: (c.gap == 0, c.severity != "blocking", c.code))
    return result
