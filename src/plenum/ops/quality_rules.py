"""Sensitivity rules: what a data quality check takes for a finding (0.20.3;
docs/data-quality.md, Sensitivity).

Every check ships with defaults by Brick class and unit (`ops.quality`,
`DEFAULTS`). A rule changes one check for a group of points:

    group    a kind of value (number, bool, enum, string) | a Brick class
             and all under it, in one unit or whatever the unit | one point
    check    missing | flatline | range | spike | counter
    says     off, or the check's one or two settings:
               missing    intervals   this many missed in a row is a finding
               flatline   hours       the same value for this long
                          zero_ok     a flat zero is equipment that is off
               range      low, high   a value outside them
               spike      size        a jump of more than this, there and back
               counter    (nothing)   the group's points are running totals

For one point the most specific rule decides: the point's own, then the
nearest class above it (in the point's unit before whatever the unit), then
its kind of value, then the defaults. What a rule does not say stays as the
less specific had it, so "above 600" keeps the default "below".

The shape is the sampling rules' (`ops.sampling`), so there is one thing to
learn. Rules are set on the Data quality page's Rules tab (0.32.2) or by
asking (the agent, MCP, or `plenum quality rule` in a shell), with a dry run
that says how many points the group has. They are listed on that tab. A
rule is used from the next run of the checks, on new samples. A finding going on that the
rule no longer makes one ends there; what was found before stays as it was found.
"""

from __future__ import annotations

import datetime as dt
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import sampling
from plenum.ops.results import Result

CHECKS = ("missing", "flatline", "range", "spike", "counter")
MAX_FLAT_HOURS = 168.0  # a run reads this far back for the longest flatline rule
# which settings a check has
_SETTINGS = {
    "missing": ("intervals",),
    "flatline": ("hours", "zero_ok"),
    "range": ("low", "high"),
    "spike": ("size",),
    "counter": (),
}


@dataclass
class Rule:
    id: str
    check: str
    target: str  # kind | class | point
    group: str  # how it is asked for: kind:number | brick:Energy_Sensor | point:<id>
    group_words: str
    unit: str | None = None
    off: bool = False
    low: float | None = None
    high: float | None = None
    size: float | None = None
    hours: float | None = None
    zero_ok: bool | None = None
    intervals: int | None = None
    words: str = ""
    set_by: str | None = None
    set_at: dt.datetime | None = None
    points: int = 0  # points in the store the group has now
    problem: str | None = None
    class_curie: str | None = field(default=None, repr=False)
    value_kind: str | None = field(default=None, repr=False)
    point_id: str | None = field(default=None, repr=False)


def _g(v: float) -> str:
    return f"{v:,.6g}"


def rule_words(r: Rule) -> str:
    u = f" {r.unit}" if r.unit else ""
    if r.off:
        return "off"
    if r.check == "missing":
        return f"a finding after {r.intervals} missed in a row"
    if r.check == "flatline":
        said = []
        if r.hours is not None:
            said.append(f"a finding after {_g(r.hours)} h at the same value")
        if r.zero_ok is not None:
            said.append("a flat zero is off" if r.zero_ok else "a flat zero is a finding too")
        return ", ".join(said)
    if r.check == "range":
        said = []
        if r.low is not None:
            said.append(f"below {_g(r.low)}{u}")
        if r.high is not None:
            said.append(f"above {_g(r.high)}{u}")
        return "a finding " + " or ".join(said)
    if r.check == "spike":
        return f"a finding at a jump of more than {_g(r.size)}{u}, there and back"
    return "checked as running totals"


def load(cur: psycopg.Cursor) -> list[Rule]:
    """Every rule, by check and then by group."""
    cur.execute(
        """
        select r.id::text, r.kind, r.target, r.class_curie, r.value_kind, r.point_id::text,
               r.unit, r.off, r.low, r.high, r.size, r.hours, r.zero_ok, r.intervals,
               r.set_by, r.set_at, b.iri,
               coalesce(b.label, replace(b.local_name, '_', ' ')),
               ps.row ->> 'point_name', ps.row ->> 'owner_name'
        from quality_rule r
        left join brick_class b on b.curie = r.class_curie
        left join point_stream ps on ps.point_id = r.point_id
        order by array_position(array['missing', 'flatline', 'range', 'spike', 'counter'], r.kind),
                 array_position(array['kind', 'class', 'point'], r.target),
                 r.value_kind, r.class_curie, r.unit nulls first, r.point_id
        """
    )
    out = []
    for row in cur.fetchall():
        rid, check, target, curie, kind, pid, unit, off = row[:8]
        low, high, size, hours, zero_ok, intervals = row[8:14]
        by, at, iri, label, pname, owner = row[14:]
        if target == "kind":
            group, words = f"kind:{kind}", sampling._KIND_WORDS[kind]
        elif target == "class":
            group, words = curie, label or curie
        else:
            group = f"point:{pid}"
            words = " ".join(x for x in (owner, pname) if x) or "a point no longer in the store"
        rule = Rule(
            id=rid,
            check=check,
            target=target,
            group=group,
            group_words=words + (f" in {unit}" if unit else ""),
            unit=unit,
            off=off,
            low=low,
            high=high,
            size=size,
            hours=hours,
            zero_ok=zero_ok,
            intervals=intervals,
            set_by=by,
            set_at=at,
            class_curie=curie,
            value_kind=kind,
            point_id=pid,
        )
        rule.words = rule_words(rule)
        if target == "class" and iri is None:
            rule.problem = f"{curie} is not a class in the Brick that is loaded: it decides nothing"
        out.append(rule)
    return out


def for_point(
    rules: list[Rule],
    check: str,
    point_id: str,
    kind: str,
    unit: str | None,
    above: dict[str, int],
) -> list[Rule]:
    """The rules of one check that cover a point, the least specific first.
    `above`: the classes above the point's, its own included, and how far."""
    found: list[tuple[tuple, Rule]] = []
    for r in rules:
        if r.check != check or r.problem:
            continue
        if r.target == "point":
            if r.point_id == point_id:
                found.append(((2, 0, 0), r))
            continue
        if r.unit is not None and r.unit != unit:
            continue
        if r.target == "kind" and r.value_kind == kind:
            found.append(((0, 0, 1 if r.unit else 0), r))
        elif r.target == "class" and r.class_curie in above:
            found.append(((1, -above[r.class_curie], 1 if r.unit else 0), r))
    return [r for _, r in sorted(found, key=lambda x: x[0])]


def _covered(cur: psycopg.Cursor, rules: list[Rule]) -> None:
    """How many points in the store each rule's group has."""
    if not rules:
        return
    cur.execute(
        "select point_id::text, row ->> 'class_id', coalesce(row ->> 'kind', 'number'), "
        "row ->> 'unit' from point_stream where removed_at is null"
    )
    points = cur.fetchall()
    from plenum.ops import quality  # it imports this module

    above = quality._above(cur, {c for _, c, _, _ in points if c})
    for r in rules:
        r.points = sum(
            bool(for_point([r], r.check, pid, kind, unit, above.get(cls or "", {})))
            for pid, cls, kind, unit in points
        )


@dataclass
class RulesResult(Result):
    rules: list[Rule] = field(default_factory=list)
    # what Plenum ships with: {group, unit, check, words}
    defaults: list[dict[str, Any]] = field(default_factory=list)


def quality_rules(conn: psycopg.Connection) -> RulesResult:
    """The sensitivity rules in force and the defaults they change."""
    from plenum.ops import quality

    with conn.cursor() as cur:
        rules = load(cur)
        _covered(cur, rules)
    conn.rollback()
    return RulesResult(rules=rules, defaults=quality.default_words())


@dataclass
class GroupsResult(Result):
    # what a rule can be for, of the points in the store: {group, words, target,
    # points, units}
    groups: list[dict[str, Any]] = field(default_factory=list)


def rule_groups(conn: psycopg.Connection) -> GroupsResult:
    """What a rule can be for, of the points the store holds now: each kind
    of value, and each Brick class a point has, with how many points and the
    units they are in. A rule for a class covers the classes under it too;
    this lists the classes points are given, the most points first."""
    result = GroupsResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select coalesce(ps.row ->> 'kind', 'number'), count(*),
                   array_remove(array_agg(distinct ps.row ->> 'unit'), null)
            from point_stream ps where ps.removed_at is null
            group by 1 order by 2 desc
            """
        )
        for kind, n, units in cur.fetchall():
            if kind in sampling._KIND_WORDS:
                result.groups.append(
                    {
                        "group": f"kind:{kind}",
                        "words": sampling._KIND_WORDS[kind],
                        "target": "kind",
                        "points": n,
                        "units": sorted(units),
                    }
                )
        cur.execute(
            """
            select b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')), count(*),
                   array_remove(array_agg(distinct ps.row ->> 'unit'), null)
            from point_stream ps
            join brick_class b on b.curie = ps.row ->> 'class_id'
            where ps.removed_at is null
            group by 1, 2 order by 3 desc, 2
            """
        )
        for curie, label, n, units in cur.fetchall():
            result.groups.append(
                {
                    "group": curie,
                    "words": label,
                    "target": "class",
                    "points": n,
                    "units": sorted(units),
                }
            )
    conn.rollback()
    return result


@dataclass
class RuleResult(Result):
    action: str = "set_quality_rule"
    rule: Rule | None = None
    before: str | None = None  # what the group's rule said; None: it had none
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


_NOTE = (
    "A rule is used from the next run of the checks, on new samples. A finding going on that "
    "the rule no longer makes one ends there; what was found before stays as it was found."
)


def _group(
    cur: psycopg.Cursor, group: str, known: bool = True
) -> tuple[str, str | None, str | None, str | None]:
    """How a group is asked for -> (target, class curie, value kind, point id)."""
    g = (group or "").strip()
    ref = g[6:].strip() if g.lower().startswith("point:") else g
    try:
        pid = str(uuid.UUID(ref))
    except ValueError:
        pid = None
    if pid:
        cur.execute("select 1 from point_stream where point_id = %s", (pid,))
        if cur.fetchone() is None and known:
            raise ValueError("that point has no samples in the store")
        return "point", None, None, pid
    if g.lower().startswith("point:"):
        raise ValueError("a point is named by its id, as data_quality gives it (point_id)")
    target, curie, kind = sampling._target(cur, g)
    if target == "all":
        raise ValueError(
            "a sensitivity rule is for a kind of value, a Brick point class or one point"
        )
    return target, curie, kind, None


def _find(rules: list[Rule], check: str, key: tuple) -> Rule | None:
    return next(
        (
            r
            for r in rules
            if (r.check, r.target, r.class_curie, r.value_kind, r.point_id, r.unit) == (check, *key)
        ),
        None,
    )


def set_quality_rule(
    conn: psycopg.Connection,
    check: str,
    group: str,
    off: bool = False,
    low: float | None = None,
    high: float | None = None,
    size: float | None = None,
    hours: float | None = None,
    zero_ok: bool | None = None,
    intervals: int | None = None,
    unit: str | None = None,
    by: str | None = None,
    commit: bool = False,
) -> RuleResult:
    """Set what one check takes for a finding, for a group of points. `group`
    is a kind of value (`number`, `bool`, `enum`, `string`), a Brick point
    class by name, or one point by its id. Give `off`, or the check's
    settings (see the module). `unit` keeps a class or kind rule to points
    in that unit. A group that has a rule for the check gets the new one.
    Dry run unless `commit`."""
    result = RuleResult()
    given = {
        k: v
        for k, v in (
            ("low", low),
            ("high", high),
            ("size", size),
            ("hours", hours),
            ("zero_ok", zero_ok),
            ("intervals", intervals),
        )
        if v is not None
    }
    if check not in CHECKS:
        result.problems.append(f"no check named {check!r}: there is {', '.join(CHECKS)}")
        return result
    extra = sorted(set(given) - set(_SETTINGS[check]))
    if extra:
        has = ", ".join(_SETTINGS[check]) or "no setting: it is on for the group, or off"
        result.problems.append(f"{check} has {has}; not {', '.join(extra)}")
    if off and given:
        result.problems.append("give off, or settings, not both")
    if not off and not given and check != "counter":
        result.problems.append(f"say what the rule is: off, or {', '.join(_SETTINGS[check])}")
    if low is not None and high is not None and low >= high:
        result.problems.append("low is below high")
    if size is not None and size <= 0:
        result.problems.append("size is more than 0")
    if hours is not None and not 0 < hours <= MAX_FLAT_HOURS:
        result.problems.append(f"hours is more than 0 and at most {MAX_FLAT_HOURS:g} (a week)")
    if intervals is not None and not 2 <= intervals <= 1000:
        result.problems.append("intervals is from 2 to 1000")
    unit = (unit or "").strip() or None
    with conn.cursor() as cur:
        try:
            target, curie, kind, pid = _group(cur, group)
            if target == "point" and unit:
                raise ValueError("a rule for one point takes no unit: the point has one")
        except ValueError as exc:
            result.problems.append(str(exc))
        if result.problems:
            conn.rollback()
            return result
        key = (target, curie, kind, pid, unit)
        had = _find(load(cur), check, key)
        result.before = had.words if had else None
        values = (off, low, high, size, hours, zero_ok, intervals, by)
        if had:
            cur.execute(
                "update quality_rule set off = %s, low = %s, high = %s, size = %s, hours = %s, "
                "zero_ok = %s, intervals = %s, set_by = %s, set_at = now() where id = %s",
                (*values, had.id),
            )
        else:
            cur.execute(
                "insert into quality_rule (kind, target, class_curie, value_kind, point_id, "
                "unit, off, low, high, size, hours, zero_ok, intervals, set_by) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (check, target, curie, kind, pid, unit, *values),
            )
        result.rule = _find(load(cur), check, key)
        _covered(cur, [result.rule])
        result.note = _NOTE
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


def remove_quality_rule(
    conn: psycopg.Connection,
    check: str,
    group: str,
    unit: str | None = None,
    commit: bool = False,
) -> RuleResult:
    """Take a group's rule for one check away: its points go back to the
    next rule that covers them, or to the default. Dry run unless `commit`."""
    result = RuleResult(action="remove_quality_rule")
    unit = (unit or "").strip() or None
    with conn.cursor() as cur:
        had = None
        try:
            target, curie, kind, pid = _group(cur, group, known=False)
            had = _find(load(cur), check, (target, curie, kind, pid, unit))
            if had is None:
                raise ValueError(
                    f"there is no {check} rule for {group}" + (f" in {unit}" if unit else "")
                )
        except ValueError as exc:
            result.problems.append(str(exc))
            conn.rollback()
            return result
        _covered(cur, [had])
        result.rule, result.before = had, had.words
        cur.execute("delete from quality_rule where id = %s", (had.id,))
        result.note = _NOTE
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
