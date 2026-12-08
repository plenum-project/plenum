"""Sampling rules: which of a point's samples are sent to the store (0.19.1;
docs/publish.md, What is kept).

Every point is read at its device's rate, and Postgres holds every sample
for its window. With no rule, every sample is sent. A rule keeps fewer for
a group of points, and is how an owner makes the store smaller or a series
easier to read: setpoints every 5 minutes, energy every 15, binary points
when they change.

    group    a kind of value (number, bool, enum, string) | a Brick class
             and all under it | all, for a point nothing else covers
    keep     every sample | one every N minutes, on the clock | one when
             the value or a status flag changes, and at least every H minutes

For one point the most specific rule decides: the nearest class above it
that has a rule, else its kind's rule, else the rule for `all`.

Plenum ships with defaults, by kind of value (0.19.2): a number (an analog
point) every sample; a bool or an enum (a binary or multi-state point) on
change and at least every hour, because what such a point says is when it
changed; anything else every sample. A default is a rule like any other and
an owner sets it to something else. "On change" is as Plenum reads it: the
point is still read at its device's rate, and a sample is kept when it
differs from the last one kept.

Rules are set by asking (the agent, MCP, or `plenum sampling` in a shell),
with a dry run that says how many points change and where. They are listed
in Settings. A rule changes nothing in the store by being set: a building's
points read as changed, and the rule applies from the publish a person
makes of them.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.results import Result

KINDS = ("number", "bool", "enum", "string")
_KIND_WORDS = {
    "number": "analog points (numbers)",
    "bool": "binary points",
    "enum": "multi-state points",
    "string": "text points",
}


@dataclass
class Rule:
    id: str
    target: str  # all | kind | class
    group: str  # how it is asked for: all | kind:bool | brick:Energy_Sensor
    group_words: str  # "binary points", "Energy Sensor", "any other point"
    keep: str  # every | interval | change
    minutes: int | None = None
    heartbeat_minutes: int | None = None
    words: str = ""  # "every 15 minutes, on the clock"
    default: bool = False  # by kind of value, or for any other point: not for a class
    set_by: str | None = None
    set_at: dt.datetime | None = None
    points: int = 0  # bound points this rule decides for now
    problem: str | None = None  # why it decides nothing (its class is gone)
    class_iri: str | None = field(default=None, repr=False)


def keep_words(keep: str, minutes: int | None, heartbeat_minutes: int | None) -> str:
    if keep == "interval":
        return "every minute" if minutes == 1 else f"every {minutes} minutes, on the clock"
    if keep == "change":
        every = "hour" if heartbeat_minutes == 60 else f"{heartbeat_minutes} minutes"
        return f"on change, and at least every {every}"
    return "every sample"


def spec(rule: Rule) -> dict[str, Any] | None:
    """A rule as the sender reads it; None is every sample."""
    if rule.keep == "interval":
        return {"every_s": rule.minutes * 60}
    if rule.keep == "change":
        return {"change": True, "heartbeat_s": rule.heartbeat_minutes * 60}
    return None


def load_rules(cur: psycopg.Cursor) -> list[Rule]:
    """Every rule: the defaults by kind of value, the one for any other
    point, then the rules for a class, by name."""
    cur.execute(
        """
        select r.id::text, r.target, r.class_curie, r.value_kind, r.keep, r.minutes,
               r.heartbeat_minutes, r.set_by, r.set_at, b.iri,
               coalesce(b.label, replace(b.local_name, '_', ' '))
        from sampling_rule r
        left join brick_class b on b.curie = r.class_curie
        order by array_position(array['kind', 'all', 'class'], r.target),
                 array_position(array['number', 'bool', 'enum', 'string'], r.value_kind),
                 r.class_curie
        """
    )
    out = []
    for rid, target, curie, kind, keep, minutes, heartbeat, by, at, iri, label in cur.fetchall():
        rule = Rule(
            id=rid,
            target=target,
            group="all" if target == "all" else f"kind:{kind}" if target == "kind" else curie,
            group_words=(
                "any other point"
                if target == "all"
                else _KIND_WORDS[kind]
                if target == "kind"
                else (label or curie)
            ),
            default=target != "class",
            keep=keep,
            minutes=minutes,
            heartbeat_minutes=heartbeat,
            words=keep_words(keep, minutes, heartbeat),
            set_by=by,
            set_at=at,
            class_iri=iri,
        )
        if target == "class" and iri is None:
            rule.problem = f"{curie} is not a class in the Brick that is loaded: it decides nothing"
        out.append(rule)
    return out


def resolver(cur: psycopg.Cursor, rules: list[Rule]) -> Callable[[str, str], Rule]:
    """(a point's class, its kind) -> the rule that decides for it."""
    other = next(r for r in rules if r.target == "all")
    by_kind = {r.group.split(":", 1)[1]: r for r in rules if r.target == "kind"}
    classed = {r.class_iri: r for r in rules if r.target == "class" and r.class_iri}
    nearest: dict[str, tuple[int, str, Rule]] = {}
    if classed:
        cur.execute(
            """
            with recursive under (rule_iri, iri, depth) as (
                select iri, iri, 0 from brick_class where iri = any(%s)
                union
                select u.rule_iri, s.class_iri, u.depth + 1
                from under u join brick_subclass s on s.parent_iri = u.iri
            )
            select iri, rule_iri, min(depth) from under group by iri, rule_iri
            """,
            (list(classed),),
        )
        for iri, rule_iri, depth in cur.fetchall():
            found = (depth, rule_iri, classed[rule_iri])
            if iri not in nearest or found[:2] < nearest[iri][:2]:
                nearest[iri] = found

    def decide(class_iri: str, kind: str) -> Rule:
        if class_iri in nearest:
            return nearest[class_iri][2]
        return by_kind.get(kind, other)

    return decide


def _decided(cur: psycopg.Cursor) -> dict[str, Rule]:
    """Every bound point -> the rule that decides for it."""
    decide = resolver(cur, load_rules(cur))
    cur.execute(
        "select p.id::text, e.brick_class, p.kind from point p join entity e on e.id = p.id "
        "where p.topic is not null and e.origin <> 'operator-removed'"
    )
    return {pid: decide(iri, kind) for pid, iri, kind in cur.fetchall()}


def _kept(cur: psycopg.Cursor) -> dict[str, str]:
    """Every bound point -> how it is kept, in words."""
    return {pid: rule.words for pid, rule in _decided(cur).items()}


@dataclass
class RulesResult(Result):
    rules: list[Rule] = field(default_factory=list)
    points: int = 0  # bound points in all
    # how often devices with bound points are read, in words: what "every
    # sample" comes to ("every minute", "every 1 to 5 minutes")
    read_every: str | None = None


def sampling_rules(conn: psycopg.Connection) -> RulesResult:
    """The rules in force, each with how many bound points it decides for."""
    with conn.cursor() as cur:
        rules = load_rules(cur)
        decided = _decided(cur)
        cur.execute(
            "select min(t.interval_s), max(t.interval_s) from connection c "
            "join tuning_profile t on t.id = c.tuning_id "
            "where exists (select 1 from point p join connection_point cp "
            "on cp.id = p.connection_point_id where cp.connection_id = c.id)"
        )
        low, high = cur.fetchone()
    conn.rollback()
    counts: dict[str, int] = {}
    for rule in decided.values():
        counts[rule.id] = counts.get(rule.id, 0) + 1
    for r in rules:
        r.points = counts.get(r.id, 0)
    return RulesResult(rules=rules, points=len(decided), read_every=_read_every(low, high))


def _span(seconds: int) -> str:
    if seconds % 60:
        return f"{seconds} seconds"
    return "minute" if seconds == 60 else f"{seconds // 60} minutes"


def _read_every(low: int | None, high: int | None) -> str | None:
    if not low:
        return None
    if low == high:
        return f"every {_span(low)}"
    return f"every {_span(low).removesuffix(' minutes')} to {_span(high)}"


def point_rule(cur: psycopg.Cursor, point_id: str) -> tuple[str, str, bool] | None:
    """One point's rule in words, the group it comes from, and whether that
    is a default; None when the point is not bound to a device."""
    cur.execute(
        "select e.brick_class, p.kind from point p join entity e on e.id = p.id "
        "where p.id = %s and p.topic is not null",
        (point_id,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    rule = resolver(cur, load_rules(cur))(*row)
    return rule.words, rule.group_words, rule.default


# --- setting a rule --------------------------------------------------------------


@dataclass
class Changed:
    building: str
    points: int


@dataclass
class RuleResult(Result):
    action: str = "set_sampling_rule"
    rule: Rule | None = None
    before: str | None = None  # what the group was kept as, in words; None: it had no rule
    points_changed: int = 0  # bound points whose rule this changes
    buildings: list[Changed] = field(default_factory=list)  # where they are
    note: str = ""
    committed: bool = False
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


_NOTE = (
    "A rule applies to a building from the next publish of its point data: the Publish page "
    "shows those buildings as changed. Samples already in the store are not touched."
)


def _target(cur: psycopg.Cursor, group: str) -> tuple[str, str | None, str | None]:
    """How a group is asked for -> (target, class curie, value kind)."""
    g = (group or "").strip()
    low = g.lower()
    if low in ("all", "all points", "any other point", "everything else", "everything"):
        return "all", None, None
    if low.startswith("kind:"):
        low = low[5:].strip()
    words = {
        "binary": "bool",
        "digital": "bool",
        "boolean": "bool",
        "multi-state": "enum",
        "multistate": "enum",
        "analog": "number",
        "numbers": "number",
        "text": "string",
    }
    low = low.removesuffix(" points")
    low = words.get(low, low)
    if low in KINDS:
        return "kind", None, low
    cur.execute("select resolve_brick_class(%s)", (g,))
    iri = cur.fetchone()[0]
    if iri is None and ":" not in g:
        # as a person says it: "Energy Sensor", "energy sensors"
        said = "_".join(low.split())
        cur.execute(
            "select iri from brick_class where kind = 'Point' and not deprecated "
            "and lower(local_name) = any(%s) order by iri",
            ([said, said.removesuffix("s")],),
        )
        found = cur.fetchall()
        iri = found[0][0] if len(found) == 1 else None
    if iri is None:
        raise ValueError(
            f"unknown group {group!r}: use a kind of value (number, bool, enum, string), "
            "a Brick point class such as brick:Energy_Sensor, or all for any other point"
        )
    cur.execute("select curie, kind from brick_class where iri = %s", (iri,))
    curie, kind = cur.fetchone()
    if kind != "Point":
        raise ValueError(f"{curie} is a {kind} class: a sampling rule is for a class of point")
    return "class", curie, None


def _where(cur: psycopg.Cursor, before: dict[str, str], after: dict[str, str]) -> list[Changed]:
    """The points kept differently, counted by building."""
    from plenum.ops import publish_points  # it imports this module

    moved = {p for p in after if before.get(p) != after[p]}
    if not moved:
        return []
    model = publish_points.load(cur, [])
    cur.execute(
        "select id::text, name from entity where id = any(%s::uuid[])", (list(model.setups),)
    )
    names = dict(cur.fetchall())
    out = [
        Changed(names.get(b, b), n)
        for b, pts in model.setups.items()
        if (n := len(moved & set(pts)))
    ]
    placed = sum(c.points for c in out)
    if placed < len(moved):
        out.append(Changed("(in no building)", len(moved) - placed))
    return sorted(out, key=lambda c: c.building)


def set_sampling_rule(
    conn: psycopg.Connection,
    group: str,
    every_minutes: int | None = None,
    on_change: bool = False,
    heartbeat_minutes: int | None = None,
    by: str | None = None,
    commit: bool = False,
) -> RuleResult:
    """Set how often a group's samples are kept in the store. `group` is
    `all`, a kind of value (`bool`, `number`, `enum`, `string`) or a Brick
    point class by name. Give `every_minutes` for one sample every so many
    minutes on the clock, or `on_change` (with `heartbeat_minutes`, 60 when
    left out) for one when the value changes; neither is every sample. A
    group that has a rule gets the new one. Dry run unless `commit`."""
    result = RuleResult()
    if on_change and every_minutes is not None:
        result.problems.append("give every_minutes or on_change, not both")
    if heartbeat_minutes is not None and not on_change:
        result.problems.append("heartbeat_minutes goes with on_change")
    if every_minutes is not None and not 1 <= every_minutes <= 1440:
        result.problems.append("every_minutes is from 1 to 1440 (a day)")
    if heartbeat_minutes is not None and not 1 <= heartbeat_minutes <= 10080:
        result.problems.append("heartbeat_minutes is from 1 to 10080 (a week)")
    keep = "change" if on_change else "interval" if every_minutes is not None else "every"
    heartbeat = (heartbeat_minutes or 60) if on_change else None
    with conn.cursor() as cur:
        try:
            target, curie, kind = _target(cur, group)
        except ValueError as exc:
            result.problems.append(str(exc))
        if result.problems:
            conn.rollback()
            return result
        key = (target, curie or (f"kind:{kind}" if kind else "all"))
        before = _kept(cur)
        had = next((r for r in load_rules(cur) if (r.target, r.group) == key), None)
        result.before = had.words if had else None
        if had:
            cur.execute(
                "update sampling_rule set keep = %s, minutes = %s, heartbeat_minutes = %s, "
                "set_by = %s, set_at = now() where id = %s",
                (keep, every_minutes, heartbeat, by, had.id),
            )
        else:
            cur.execute(
                "insert into sampling_rule (target, class_curie, value_kind, keep, minutes, "
                "heartbeat_minutes, set_by) values (%s, %s, %s, %s, %s, %s, %s)",
                (target, curie, kind, keep, every_minutes, heartbeat, by),
            )
        result.rule = next(r for r in load_rules(cur) if (r.target, r.group) == key)
        decided = _decided(cur)
        result.buildings = _where(cur, before, {p: r.words for p, r in decided.items()})
        result.points_changed = sum(c.points for c in result.buildings)
        result.rule.points = sum(r.id == result.rule.id for r in decided.values())
        result.note = _NOTE
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


def remove_sampling_rule(
    conn: psycopg.Connection, group: str, by: str | None = None, commit: bool = False
) -> RuleResult:
    """Take a group's rule away: its points go back to the next rule that
    fits them: a class further up, the default for their kind of value, or
    the one for any other point. That last one (`all`) cannot be removed,
    only set. Dry run unless `commit`."""
    result = RuleResult(action="remove_sampling_rule")
    with conn.cursor() as cur:
        try:
            target, curie, kind = _target(cur, group)
        except ValueError as exc:
            result.problems.append(str(exc))
            conn.rollback()
            return result
        key = (target, curie or (f"kind:{kind}" if kind else "all"))
        had = next((r for r in load_rules(cur) if (r.target, r.group) == key), None)
        if target == "all":
            result.problems.append(
                "the default for any other point cannot be removed: set it (group all) to "
                "what you want kept"
            )
        elif had is None:
            result.problems.append(f"there is no rule for {group}")
        if result.problems:
            conn.rollback()
            return result
        result.rule, result.before = had, had.words
        before = _kept(cur)
        cur.execute("delete from sampling_rule where id = %s", (had.id,))
        result.buildings = _where(cur, before, _kept(cur))
        result.points_changed = sum(c.points for c in result.buildings)
        result.note = _NOTE
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
