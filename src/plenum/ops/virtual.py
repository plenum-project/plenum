"""Virtual points: a point whose value Plenum works out from other points
by a written formula (0.21.0, migration 0060; docs/data-integration.md,
Virtual points).

A virtual point is a point: a name, a class, a unit and an owner like any
other, exported like any other, its samples in `point_data` under its id.
What differs is where its samples come from: a formula, not a device. So
its `point` row has no device point and no topic, and `virtual_point` holds
the formula, the points it reads and its step.

The formula is in the language saved custom checks use (`plenum.formula`),
giving a number, with no "this point": every point it reads is named in
[square brackets].

    [Chiller 1: Electric Power Sensor] + [Chiller 2: Electric Power Sensor]
    ([Supply Air Temperature Sensor] - 32) / 1.8

A name is a point of the same owner, or `Owner: Point` for a point of
another owner (the building's own first, when the name is in several). The
names are fixed to point ids when the formula is saved: the ids decide what
is read, and the formula is written out again from the points' present
names, so renaming an input changes nothing.

This module is the model: making, changing, listing and removing virtual
points. The calculation, in the store, is `ops.virtual_calc`.

Rules kept here:

- number results only; an input is a number or a true/false point (1, 0)
- a formula cannot read its own point, directly or through other virtual
  points, and a chain is at most five deep
- a point that a formula reads cannot be removed or unbound (`readers`)
- a point made by a template (0.22.1, `ops.virtual_template`) is changed
  through its template, or by hand once detached from it
- the formula, the step, the unit and what it does when an input has no
  reading (`missing`, 0.45.2) are what a virtual point's numbers mean
  (`publish_points.setup_hash`): changing one holds the point until the
  building's points are published again, and the publish has its whole
  history worked out again (`published`)
- `missing`: 'carry', an input's latest reading counts while it is inside
  its limit (a level: a temperature, a power); 'gap', a step has a value
  only when every input has a reading of its own inside it (a quantity
  used in an interval: energy, water, gas). A new point takes 'gap' when
  its class is at or under Energy Sensor or Usage Sensor (`suggest_missing`)

Like every edit, a dry run unless `commit=True`.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum import formula as fx
from plenum.ops import publish_mechanical as pm
from plenum.ops.edit import EditResult, _finish, _log
from plenum.ops.mechanical import _resolve
from plenum.ops.points import Owner, _names_on, _owner, _point_class
from plenum.ops.results import Result, Sample
from plenum.ops.units import resolve as _resolve_unit

MAX_INPUTS = 12  # points one formula may read
# A formula is kept written with its points' full names (`Owner: Point`),
# which can be long: the limit is the points, this is only a bound (0.45.1)
MAX_LENGTH = 10_000
MAX_DEPTH = 5  # a virtual point reading a virtual point reading ...
DEFAULT_STEP_S = 300
# what a step does when an input has no reading of its own in it (0.45.2)
MISSING = ("carry", "gap")
# a new point of a class at or under one of these leaves a gap: what they
# measure is used in an interval, and a reading carried over invents use
USAGE_CLASSES = ("brick:Energy_Sensor", "brick:Usage_Sensor")
STEPS = (60, 300, 900, 1800, 3600, 86400)  # what the page offers; any 1..86400 is taken
SYNTAX = (
    "a formula can use: points in [square brackets], numbers, + - * /, ( ), "
    "abs(x), min(a, b), max(a, b), and true/false or on/off read as 1/0; "
    f"at most {MAX_INPUTS} points (long names are fine), and virtual points "
    f"reading virtual points at most {MAX_DEPTH} deep"
)


def parse(text: str) -> fx.Formula:
    """A virtual point's formula: a number, naming points only."""
    return fx.parse(
        text, want="number", max_refs=MAX_INPUTS, this_point=False, max_length=MAX_LENGTH
    )


# --- the points a formula names ---------------------------------------------------


@dataclass
class Input:
    id: str
    name: str
    owner_id: str | None
    owner: str | None
    kind: str | None
    unit: str | None
    virtual: bool = False
    gone: bool = False  # it is no longer in the model


_POINT = """
    select p.id::text, e.name, o.id::text, o.name, p.kind, p.unit,
           exists (select 1 from virtual_point v where v.point_id = p.id)
    from point p
    join entity e on e.id = p.id
    join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id)
    where e.origin <> 'operator-removed' and o.origin <> 'operator-removed'
"""


def _owner_building(cur: psycopg.Cursor, owner_id: str, places: dict) -> str | None:
    """The building an equipment, a loop or system, or a space is in."""
    if owner_id in places:
        return places[owner_id].building
    cur.execute(
        "select coalesce(q.location_id, c.location_id)::text from entity e "
        "left join equipment q on q.id = e.id left join collection c on c.id = e.id "
        "where e.id = %s",
        (owner_id,),
    )
    row = cur.fetchone()
    place = row[0] if row else None
    return places[place].building if place in places else None


def _building_name(cur: psycopg.Cursor, owner_id: str, places: dict) -> str | None:
    b = _owner_building(cur, owner_id, places)
    return places[b].name if b in places else None


_OWNED = (
    "(exists (select 1 from equipment q where q.id = e.id) "
    "or exists (select 1 from location l where l.id = e.id) "
    "or exists (select 1 from collection c where c.id = e.id))"
)


def _fold(text: str | None) -> str:
    """A name as a formula reads it: the parser folds the spaces inside [..]
    (0.46.0), so a name is compared with its spaces folded and its case
    ignored, on both sides."""
    return " ".join((text or "").split()).lower()


def _folded(column: str) -> str:
    """`_fold` in SQL, for `column`."""
    return f"lower(btrim(regexp_replace({column}, '\\s+', ' ', 'g')))"


def _owners_called(cur: psycopg.Cursor, text: str, places: dict) -> list[str]:
    """The equipment, meters, loops and spaces `text` can mean as the owner in
    [Owner: Point] (0.42.0): by name, by meter ID, by another name it goes
    by, or as `Name (Building)`. Names match with their spaces folded."""
    cur.execute(
        "select e.id::text from entity e where e.origin <> 'operator-removed' and "  # noqa: S608
        + _OWNED
        + f" and ({_folded('e.name')} = %(t)s"  # noqa: S608 - fixed column names
        " or exists (select 1 from identifier i where i.entity_id = e.id "
        f"            and i.source_system = 'meter-id' and {_folded('i.external_id')} = %(t)s)"
        " or exists (select 1 from alt_name a where a.entity_id = e.id "
        f"            and {_folded('a.name')} = %(t)s))",
        {"t": _fold(text)},
    )
    ids = [r[0] for r in cur.fetchall()]
    m = re.fullmatch(r"(.+?)\s*\(([^()]+)\)", text)
    if m:
        name, building = m.group(1).strip(), _fold(m.group(2))
        cur.execute(
            "select e.id::text from entity e where e.origin <> 'operator-removed' and "  # noqa: S608
            + _OWNED
            + f" and {_folded('e.name')} = %s",
            (_fold(name),),
        )
        for (oid,) in cur.fetchall():
            if oid not in ids and _fold(_building_name(cur, oid, places)) == building:
                ids.append(oid)
    return ids


def _meter_ids(cur: psycopg.Cursor, ids: list[str]) -> dict[str, str]:
    cur.execute(
        "select entity_id::text, external_id from identifier "
        "where source_system = 'meter-id' and entity_id = any(%s::uuid[])",
        (ids,),
    )
    return dict(cur.fetchall())


def _which(cur: psycopg.Cursor, owner_ids: list[str], places: dict) -> str:
    """The owners, said so a person can tell them apart."""
    ids = _meter_ids(cur, owner_ids)
    cur.execute("select id::text, name from entity where id = any(%s::uuid[])", (owner_ids,))
    names = dict(cur.fetchall())
    out = []
    for oid in owner_ids:
        where = [w for w in (_building_name(cur, oid, places), ids.get(oid)) if w]
        where = [f"meter ID {w}" if w == ids.get(oid) else w for w in where]
        out.append(f"{names.get(oid)} ({', '.join(where)})" if where else str(names.get(oid)))
    return "; ".join(out)


def _find(cur: psycopg.Cursor, ref: str, owner_id: str, building: str | None, places: dict):
    """The point a [name] means, for a virtual point on `owner_id` -> Input.
    Raises ValueError in words. An owner whose name is shared is never
    guessed (0.42.0): the person names it by meter ID or `Name (Building)`."""
    try:
        cur.execute(_POINT + " and p.id = %s", (str(uuid.UUID(ref)),))
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"[{ref}] is not a point in the model")
        return Input(*row)
    except (ValueError, AttributeError) as exc:
        if "is not a point" in str(exc):
            raise
    cur.execute(_POINT + f" and o.id = %s and {_folded('e.name')} = %s", (owner_id, _fold(ref)))
    rows = cur.fetchall()
    if len(rows) == 1:
        return Input(*rows[0])
    at = ref.find(":")
    while at > 0:
        own, name = ref[:at].strip(), ref[at + 1 :].strip()
        at = ref.find(":", at + 1)
        if not (own and name):
            continue
        owners = _owners_called(cur, own, places)
        if not owners:
            continue
        cur.execute(
            _POINT + f" and o.id = any(%s::uuid[]) and {_folded('e.name')} = %s",
            (owners, _fold(name)),
        )
        found = cur.fetchall()
        if len(found) == 1:
            return Input(*found[0])
        if len(found) > 1:
            many = sorted({r[2] for r in found})
            if len(many) == 1:
                raise ValueError(
                    f"{found[0][3]} has more than one point named {name}: "
                    "add it with Add a point, which writes its id"
                )
            raise ValueError(
                f"[{ref}]: {len(many)} owners called {own} have a point {name}: "
                f"{_which(cur, many, places)}. Write the one you mean by its meter ID or as "
                f"[Name (Building): {name}], or add it with Add a point"
            )
        cands = _which(cur, owners, places)
        raise ValueError(f"[{ref}]: {cands} has no point named {name}")
    raise ValueError(
        f"there is no point [{ref}]: write a point of the same owner by its name, "
        "or another's as [Owner: Point name]"
    )


def _inputs(cur: psycopg.Cursor, ids: list[str]) -> list[Input]:
    """The points with these ids, in that order; one that is gone says so."""
    cur.execute(_POINT + " and p.id = any(%s::uuid[])", (ids,))
    got = {r[0]: Input(*r) for r in cur.fetchall()}
    return [got.get(i) or Input(i, "a point that was removed", None, None, None, None, gone=True)
            for i in ids]  # fmt: skip


def _owner_texts(cur: psycopg.Cursor, owner_ids: list[str]) -> dict[str, str | None]:
    """How each owner is written in [Owner: Point] (0.42.0): its name when no
    other owner goes by it; else its meter ID; else `Name (Building)`; else
    None, and the point is written by its id."""
    owner_ids = sorted({o for o in owner_ids if o})
    if not owner_ids:
        return {}
    cur.execute("select id::text, name from entity where id = any(%s::uuid[])", (owner_ids,))
    names = dict(cur.fetchall())
    cur.execute(
        f"select {_folded('e.name')}, count(*) from entity e "  # noqa: S608
        "where e.origin <> 'operator-removed' and "
        + _OWNED
        + f" and {_folded('e.name')} = any(%s) group by 1",
        ([_fold(n) for n in names.values() if n],),
    )
    count = dict(cur.fetchall())
    out: dict[str, str | None] = {}
    places = None
    for oid in owner_ids:
        name = names.get(oid)
        if name is None:
            out[oid] = None
            continue
        if count.get(_fold(name), 0) <= 1:
            out[oid] = name
            continue
        if places is None:
            places = pm._places(cur)
        b = _building_name(cur, oid, places)
        tries = [_meter_ids(cur, [oid]).get(oid), f"{name} ({b})" if b else None]
        out[oid] = next((t for t in tries if t and _owners_called(cur, t, places) == [oid]), None)
    return out


def _ref_names(
    inputs: list[Input], owner_id: str | None, cur: psycopg.Cursor | None = None
) -> list[str]:
    """Each input as written in brackets. With `cur`, an owner whose name is
    shared is written so that it cannot be mistaken (0.42.0)."""
    texts = _owner_texts(cur, [i.owner_id for i in inputs if i.owner_id]) if cur else {}
    out = []
    for i in inputs:
        if i.owner_id == owner_id or i.gone:
            out.append(i.name)
            continue
        own = texts.get(i.owner_id, i.owner) if cur else i.owner
        out.append(f"{own}: {i.name}" if own else i.id)
    return out


def ref_text(cur: psycopg.Cursor, point_id: str, owner_id: str | None) -> str:
    """How a point is written in a formula for a virtual point on `owner_id`,
    brackets included (Add a point, 0.42.0)."""
    got = _inputs(cur, [point_id])
    return f"[{_ref_names(got, owner_id, cur)[0]}]"


def point_ref(conn: psycopg.Connection, owner: str, point: str) -> dict[str, str]:
    """How `point` is written in a formula for a virtual point on `owner`."""
    with conn.cursor() as cur:
        _, target = _owner(cur, owner)
        out = {"ref": ref_text(cur, point, target.id)}
    conn.rollback()
    return out


def shown(text: str, inputs: list[Input], owner_id: str | None, cur=None) -> str:
    """A saved formula with its points' present names."""
    try:
        return fx.written(parse(text), _ref_names(inputs, owner_id, cur))
    except fx.FormulaError:
        return text


def _chain(cur: psycopg.Cursor, ids: list[str], seen: tuple[str, ...] = ()) -> int:
    """How deep the virtual points among `ids` go. Raises ValueError when
    the chain comes back to a point in `seen`."""
    if not ids:
        return 0
    cur.execute(
        "select v.point_id::text, v.inputs::text[], e.name from virtual_point v "
        "join entity e on e.id = v.point_id where v.point_id = any(%s::uuid[])",
        (ids,),
    )
    deepest = 0
    for pid, inputs, name in cur.fetchall():
        if set(inputs) & set(seen):
            raise ValueError(f"it would read itself, through {name}")
        if len(seen) >= MAX_DEPTH:
            raise ValueError(f"virtual points reading virtual points go at most {MAX_DEPTH} deep")
        deepest = max(deepest, 1 + _chain(cur, inputs, (*seen, pid)))
    return deepest


def _mixed(node: tuple, units: list[str | None]) -> bool:
    """Whether a + or - joins points of different units."""
    if not isinstance(node, tuple):
        return False

    def under(n: Any) -> set[str]:
        if not isinstance(n, tuple):
            return set()
        if n[0] == "ref":
            return {units[n[1]]} if units[n[1]] else set()
        return set().union(*(under(p) for p in n[1:]))

    if node[0] in ("+", "-") and len(under(node[1]) | under(node[2])) > 1:
        return True
    return any(_mixed(p, units) for p in node[1:])


def readers(cur: psycopg.Cursor, point_id: str) -> list[str]:
    """The virtual points whose formula reads this point, by name."""
    cur.execute(
        "select e.name from virtual_point v join entity e on e.id = v.point_id "
        "where %s::uuid = any(v.inputs) and e.origin <> 'operator-removed' order by e.name",
        (point_id,),
    )
    return [r[0] for r in cur.fetchall()]


def read_by(cur: psycopg.Cursor, point_id: str, name: str) -> str | None:
    """Why a point cannot go, when a formula reads it; else None."""
    names = readers(cur, point_id)
    if not names:
        return None
    return (
        f"{name} is read by the virtual point{'' if len(names) == 1 else 's'} "
        f"{', '.join(names[:5])}{' and others' if len(names) > 5 else ''}: "
        "change or remove that first"
    )


# --- checking a formula, saved or not ---------------------------------------------


@dataclass
class Draft:
    """A formula checked against the model."""

    formula: fx.Formula | None = None
    inputs: list[Input] = field(default_factory=list)
    step_s: int = DEFAULT_STEP_S
    shown: str = ""
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def synced_spacing(cur: psycopg.Cursor, ids: list[str]) -> dict[str, int]:
    """For inputs that come from a sync source (another historian, MQTT,
    Haystack; 0.42.0): how far apart their samples usually are, in seconds,
    from the median gap of their latest samples. Such a point has no sampling
    interval of its own, and its samples can arrive hours or days late."""
    cur.execute(
        """
        select p.id::text, percentile_cont(0.5) within group (order by g.gap)
        from point p
        join connection_point cp on cp.id = p.connection_point_id
        join connection k on k.id = cp.connection_id
        join acquisition_node n on n.id = k.node_id and n.kind = 'sync'
        join volttron.topics t on t.topic_name = p.topic
        cross join lateral (
            select extract(epoch from d.ts - lag(d.ts) over (order by d.ts)) as gap
            from (select ts from volttron.data where topic_id = t.topic_id
                  order by ts desc limit 50) d
        ) g
        where p.id = any(%s::uuid[]) and g.gap > 0
        group by p.id
        """,
        (ids,),
    )
    return {pid: int(round(gap)) for pid, gap in cur.fetchall() if gap}


def suggest_missing(cur: psycopg.Cursor, iri: str | None) -> str:
    """'gap' for a point class at or under Energy Sensor or Usage Sensor
    (`USAGE_CLASSES`), else 'carry'. The rule is Brick's classes, nothing
    else: a unit or a name says nothing here."""
    if not iri:
        return "carry"
    cur.execute(
        """
        with recursive up as (
            select %s::text as iri
            union
            select s.parent_iri from brick_subclass s join up on s.class_iri = up.iri
        )
        select exists (select 1 from up join brick_class b on b.iri = up.iri
                       where b.curie = any(%s))
        """,
        (iri, list(USAGE_CLASSES)),
    )
    return "gap" if cur.fetchone()[0] else "carry"


def _spacing(cur: psycopg.Cursor, ids: list[str]) -> dict[str, int]:
    """How far apart each input's samples are meant to be, in seconds, where
    that is known: a virtual input's step, a polled point's published
    sampling interval, a synced point's usual spacing. A point sent on
    change has none."""
    cur.execute(
        "select i.id::text, coalesce(v.step_s, (ps.row ->> 'sample_interval_s')::int) "
        "from unnest(%s::uuid[]) as i(id) "
        "left join point_stream ps on ps.point_id = i.id and ps.removed_at is null "
        "left join virtual_point v on v.point_id = i.id",
        (ids,),
    )
    out = {pid: int(s) for pid, s in cur.fetchall() if s}
    for pid, s in synced_spacing(cur, ids).items():
        out.setdefault(pid, s)
    return out


def gap_notes(cur: psycopg.Cursor, inputs: list[Input], step_s: int) -> list[str]:
    """For a point that leaves a gap: the inputs whose readings are not one
    a step, so that "a reading of its own in each step" does not hold."""
    spacing = _spacing(cur, [i.id for i in inputs])
    out = []
    for i in inputs:
        every = spacing.get(i.id)
        if not every or abs(every - step_s) <= 0.05 * step_s:
            continue
        if every < step_s:
            out.append(
                f"{i.name} has a reading about every {_said(every)}, more often than the "
                f"step of {_said(step_s)}: only its last reading in each step counts, not "
                "their sum"
            )
        else:
            out.append(
                f"{i.name} has a reading about every {_said(every)}, less often than the "
                f"step of {_said(step_s)}: the steps between its readings are left empty"
            )
    return out


def _said(seconds: int) -> str:
    for n, word in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= n and seconds % n == 0:
            k = seconds // n
            return word if k == 1 else f"{k} {word}s"
    return f"{seconds} seconds"


def _snap(seconds: int) -> int:
    """The step the page offers that is the nearest at or above `seconds`."""
    return next((s for s in STEPS if s >= seconds * 0.95), STEPS[-1])


def default_step(cur: psycopg.Cursor, ids: list[str]) -> int:
    """The longest interval among the inputs' published sampling; for an
    input from a sync source, the spacing of its samples, rounded up to a
    step the page offers (0.42.0); five minutes when none says."""
    cur.execute(
        "select max(coalesce((ps.row ->> 'sample_interval_s')::int, v.step_s)) "
        "from unnest(%s::uuid[]) as i(id) "
        "left join point_stream ps on ps.point_id = i.id and ps.removed_at is null "
        "left join virtual_point v on v.point_id = i.id",
        (ids,),
    )
    got = cur.fetchone()[0]
    synced = synced_spacing(cur, ids)
    longest = int(got) if got else 0
    if synced:
        longest = max(longest, _snap(max(synced.values())))
    return max(longest, 1) if longest else DEFAULT_STEP_S


def draft(
    cur: psycopg.Cursor,
    text: str,
    owner_id: str,
    step_s: int | None = None,
    point_id: str | None = None,
) -> Draft:
    """Check a formula for a virtual point on `owner_id` (`point_id`: the
    point itself, when it exists, so it cannot read itself)."""
    d = Draft()
    try:
        d.formula = parse(text)
    except fx.FormulaError as exc:
        d.problems.append(f"{exc}. {SYNTAX[0].upper()}{SYNTAX[1:]}")
        return d
    if not d.formula.refs:
        d.problems.append("the formula reads no point: name at least one in [square brackets]")
        return d
    places = pm._places(cur)
    building = _owner_building(cur, owner_id, places)
    for ref in d.formula.refs:
        try:
            one = _find(cur, ref, owner_id, building, places)
        except ValueError as exc:
            d.problems.append(str(exc))
            continue
        if one.kind not in ("number", "bool"):
            d.problems.append(
                f"[{ref}] is a {one.kind} point: a formula reads numbers and true/false points"
            )
        if point_id and one.id == point_id:
            d.problems.append("a virtual point cannot read itself")
        d.inputs.append(one)
    if d.problems:
        return d
    ids = [i.id for i in d.inputs]
    try:
        _chain(cur, ids, (point_id,) if point_id else ("",))
    except ValueError as exc:
        d.problems.append(str(exc))
        return d
    d.step_s = step_s if step_s is not None else default_step(cur, ids)
    if not 1 <= d.step_s <= 86400:
        d.problems.append("the step is between 1 second and 1 day")
    d.shown = fx.written(d.formula, _ref_names(d.inputs, owner_id, cur))
    try:  # it is kept as written here and read again by each calculation (0.45.1)
        again = parse(d.shown)
    except fx.FormulaError as exc:
        d.problems.append(f"written out with its points' full names, {exc}")
        return d
    if len(again.refs) != len({i.id for i in d.inputs}):
        d.problems.append(
            "written out with its points' full names, two of its points are written the same: "
            "rename one"
        )
        return d
    if _mixed(d.formula.tree, [i.unit for i in d.inputs]):
        units = sorted({i.unit for i in d.inputs if i.unit})
        d.notes.append(
            f"points in different units are added or subtracted ({', '.join(units)}): "
            "Plenum does not convert inside a formula"
        )
    return d


# --- making, changing, removing ---------------------------------------------------


def _row(cur: psycopg.Cursor, pid: str) -> tuple | None:
    cur.execute(
        "select v.formula, v.inputs::text[], v.step_s, p.unit, "
        "p.equipment_id::text, p.location_id::text, p.collection_id::text, v.missing "
        "from virtual_point v join point p on p.id = v.point_id where v.point_id = %s",
        (pid,),
    )
    return cur.fetchone()


def _keep_formula(
    cur, pid: str, d: Draft, unit: str | None, by: str | None, missing: str = "carry"
) -> None:
    cur.execute(
        "update virtual_point_formula set to_at = now() where point_id = %s and to_at is null",
        (pid,),
    )
    cur.execute(
        "insert into virtual_point_formula (point_id, formula, inputs, step_s, unit, set_by, "
        "missing) values (%s, %s, %s::uuid[], %s, %s, %s, %s)",
        (pid, d.shown, [i.id for i in d.inputs], d.step_s, unit, by, missing),
    )


def set_virtual_point(
    conn: psycopg.Connection,
    point: str | None = None,
    owner: str | None = None,
    brick_class: str | None = None,
    name: str | None = None,
    unit: str | None = None,
    formula: str | None = None,
    step_s: int | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    missing: str | None = None,
) -> EditResult:
    """Make a virtual point (no `point`: `owner`, `brick_class` and `formula`
    are needed) or change one (only what is given changes).

    - `owner`: the equipment, meter, space, loop or system it belongs to.
    - `brick_class`: what it is, a Brick point class.
    - `name`: its name; the class's name when not given. One owner cannot
      have two points of a name.
    - `unit`: the unit the result is in, from the units list; "" for none.
    - `formula`: see the module. Points are named in [square brackets].
    - `step_s`: one value every this many seconds; by default the longest
      interval among its inputs, or five minutes.
    - `missing`: what a step does when an input has no reading of its own
      in it: 'carry' (its latest reading counts while inside its limit) or
      'gap' (no value). A new point takes 'gap' when its class is a usage
      or energy quantity (`suggest_missing`), else 'carry'.

    Nothing is calculated here: the point reaches the store when the
    building's points are published, and is worked out after that. Changing
    the formula, step or unit of a published one holds it until then."""
    return _finish(
        conn,
        _set(
            conn,
            point,
            owner,
            brick_class,
            name,
            unit,
            formula,
            step_s,
            by,
            note,
            missing=missing,
        ),
        commit,
    )


def template_of(cur: psycopg.Cursor, point_id: str) -> tuple[str, str] | None:
    """The template that made a virtual point -> (id, name), or None."""
    cur.execute(
        "select t.id::text, t.name from virtual_point v "
        "join virtual_template t on t.id = v.template_id where v.point_id = %s",
        (point_id,),
    )
    return cur.fetchone()


def _set(
    conn: psycopg.Connection,
    point: str | None = None,
    owner: str | None = None,
    brick_class: str | None = None,
    name: str | None = None,
    unit: str | None = None,
    formula: str | None = None,
    step_s: int | None = None,
    by: str | None = None,
    note: str | None = None,
    template: str | None = None,
    missing: str | None = None,
) -> EditResult:
    """`set_virtual_point` without its commit or rollback, so a template
    (`ops.virtual_template`) can make or change many in one transaction.
    Nothing is written when the result has a problem. `template`: the
    template doing it; a point made by a template is changed by no one else."""
    result = EditResult(action="set_virtual_point")
    with conn.cursor() as cur:
        pid = None
        try:
            if missing is not None and missing not in MISSING:
                raise ValueError(
                    "when an input has no reading, a virtual point either carries its last "
                    "reading (carry) or leaves the step empty (gap)"
                )
            if point is not None:
                pid, old_name, curie = _resolve(cur, point, kinds=("point",))
                row = _row(cur, pid)
                if row is None:
                    raise ValueError(f"{old_name} is not a virtual point: it is read from a device")
                old_formula, old_inputs, old_step, old_unit, *own, old_missing = row
                own_er = Owner(*own)
                if owner is not None:
                    raise ValueError(
                        "a virtual point stays on its owner: remove it and make it again"
                    )
                made_by = template_of(cur, pid)
                if made_by and made_by[0] != template:
                    raise ValueError(
                        f"{old_name} is made by the template {made_by[1]}: change the "
                        "template, or detach the point from it first"
                    )
            else:
                if not (owner and brick_class and formula):
                    raise ValueError(
                        "a new virtual point needs what it belongs to, what it is and its formula"
                    )
                own_er, _target = _owner(cur, owner)
                old_name, curie, old_formula, old_inputs, old_step, old_unit = (None,) * 6
                old_missing = None
            owner_id = next(o for o in own_er if o)
            iri = label = None
            if brick_class is not None:
                iri, new_curie, label = _point_class(cur, brick_class)
            else:
                new_curie = curie
            new_name = (name.strip() if name is not None else None) or (old_name if pid else label)
            if not new_name:
                raise ValueError("it needs a name")
            if new_name != old_name and new_name.lower() in _names_on(cur, own_er) - {
                (old_name or "").lower()
            }:
                raise ValueError(f"its owner already has a point named {new_name}")
            new_unit = old_unit
            if unit is not None:
                new_unit = None
                if unit.strip():
                    new_unit, _ = _resolve_unit(cur, unit)
                    if new_unit is None:
                        raise ValueError(f"{unit.strip()!r} is not in the units list")
        except ValueError as exc:
            result.problems.append(str(exc))
            return result

        d = None
        if formula is not None or step_s is not None:
            d = draft(
                cur,
                formula
                if formula is not None
                else shown(old_formula, _inputs(cur, old_inputs), owner_id, cur),
                owner_id,
                step_s if step_s is not None else (old_step if formula is None else None),
                pid,
            )
            if d.problems:
                result.problems.extend(d.problems)
                return result
            result.notes.extend(d.notes)

        if pid is None:
            new_missing = missing or suggest_missing(cur, iri)
            cur.execute(
                "insert into entity (kind, brick_class, name, origin, name_origin) "
                "values ('point', %s, %s, 'operator', 'operator') returning id::text",
                (iri, new_name),
            )
            pid = cur.fetchone()[0]
            cur.execute(
                "insert into point (id, equipment_id, location_id, collection_id, kind, unit, "
                "unit_origin) values (%s, %s, %s, %s, 'number', %s, 'operator')",
                (pid, *own_er, new_unit),
            )
            if own_er.equipment_id or own_er.location_id:
                cur.execute(
                    "insert into relationship (subject_id, predicate, object_id, source_system) "
                    "values (%s, 'hasPoint', %s, 'operator') on conflict do nothing",
                    (owner_id, pid),
                )
            cur.execute(
                "insert into virtual_point (point_id, formula, inputs, step_s, made_by, "
                "changed_by, template_id, missing) "
                "values (%s, %s, %s::uuid[], %s, %s, %s, %s, %s)",
                (pid, d.shown, [i.id for i in d.inputs], d.step_s, by, by, template, new_missing),
            )
            _keep_formula(cur, pid, d, new_unit, by, new_missing)
            if new_missing == "gap":
                result.notes.extend(gap_notes(cur, d.inputs, d.step_s))
            result.after = {
                "name": new_name,
                "class": new_curie,
                "unit": new_unit,
                "formula": d.shown,
                "step_s": d.step_s,
                "missing": new_missing,
            }
            _log(cur, pid, "create", {}, result.after, by, note)
            result.target = Sample(pid, new_name, new_curie)
            result.notes.append(
                "it is worked out once the building's points are published (Publish)"
            )
            return result

        result.target = Sample(pid, new_name, new_curie)
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        if new_name != old_name:
            before["name"], after["name"] = old_name, new_name
        if new_curie != curie:
            before["class"], after["class"] = curie, new_curie
        if new_unit != old_unit:
            before["unit"], after["unit"] = old_unit, new_unit
        was_shown = shown(old_formula, _inputs(cur, old_inputs), owner_id, cur)
        if d is not None:
            if d.shown != was_shown or [i.id for i in d.inputs] != old_inputs:
                before["formula"], after["formula"] = was_shown, d.shown
            if d.step_s != old_step:
                before["step_s"], after["step_s"] = old_step, d.step_s
        if missing is not None and missing != old_missing:
            before["missing"], after["missing"] = old_missing, missing
        if not after:
            result.problems.append("nothing to change")
            return result
        result.before, result.after = before, after
        if "name" in after or "class" in after:
            cur.execute(
                "update entity set name = %s, brick_class = coalesce(%s, brick_class), "
                "name_origin = 'operator' where id = %s",
                (new_name, iri, pid),
            )
            _log(
                cur,
                pid,
                "set_class" if "class" in after else "rename",
                {k: v for k, v in before.items() if k in ("name", "class")},
                {k: v for k, v in after.items() if k in ("name", "class")},
                by,
                note,
            )
        if "unit" in after:
            cur.execute(
                "update point set unit = %s, unit_origin = 'operator' where id = %s",
                (new_unit, pid),
            )
            _log(cur, pid, "set_unit", {"unit": old_unit}, {"unit": new_unit}, by, note)
        if {"formula", "step_s", "missing"} & set(after):
            if d is None:
                # the setting alone (0.45.2): the formula, its inputs and its step
                # as they are, by id. Its points' names are not looked up again
                # (0.46.0): a name that no longer reads back (one renamed since,
                # one with two spaces in a row) must not stop the change.
                d = Draft(inputs=_inputs(cur, old_inputs), step_s=old_step, shown=old_formula)
            now_missing = after.get("missing", old_missing)
            cur.execute(
                "update virtual_point set formula = %s, inputs = %s::uuid[], step_s = %s, "
                "missing = %s, changed_by = %s, changed_at = now() where point_id = %s",
                (d.shown, [i.id for i in d.inputs], d.step_s, now_missing, by, pid),
            )
            _keep_formula(cur, pid, d, new_unit, by, now_missing)
            if now_missing == "gap":
                result.notes.extend(gap_notes(cur, d.inputs, d.step_s))
            keys = ("formula", "step_s", "missing")
            _log(
                cur,
                pid,
                "set_formula",
                {k: v for k, v in before.items() if k in keys},
                {k: v for k, v in after.items() if k in keys},
                by,
                note,
            )
        if {"formula", "step_s", "unit", "missing"} & set(after):
            cur.execute(
                "select 1 from point_stream where point_id = %s and removed_at is null", (pid,)
            )
            if cur.fetchone():
                result.notes.append(
                    "it is held until the building's points are published again; its whole "
                    "history is then worked out again"
                )
    return result


def remove_virtual_point(
    conn: psycopg.Connection,
    point: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take a virtual point out of the model. Its samples stay in the
    store, as a removed point's do. Refused while another formula reads it."""
    result = EditResult(action="remove_virtual_point")
    with conn.cursor() as cur:
        try:
            pid, name, curie = _resolve(cur, point, kinds=("point",))
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(pid, name, curie)
        row = _row(cur, pid)
        if row is None:
            result.problems.append(f"{name} is not a virtual point: it is read from a device")
            return _finish(conn, result, commit)
        why = read_by(cur, pid, name)
        if why:
            result.problems.append(why)
            return _finish(conn, result, commit)
        owner_id = next(o for o in row[4:7] if o)
        was = shown(row[0], _inputs(cur, row[1]), owner_id, cur)
        result.before = {"name": name, "formula": was}
        _log(cur, owner_id, "remove", {"point": pid, **result.before}, {}, by, note)
        cur.execute(
            "update virtual_point_formula set to_at = now() where point_id = %s and to_at is null",
            (pid,),
        )
        cur.execute("delete from entity where id = %s", (pid,))
    return _finish(conn, result, commit)


@dataclass
class MissingResult(Result):
    """Many virtual points switched to one `missing` at once (0.45.2)."""

    action: str = "set_virtual_missing"
    missing: str = "gap"
    committed: bool = False
    # each point that changes (with commit: changed): {id, name, owner, building, was}
    points: list[dict[str, Any]] = field(default_factory=list)
    # left as they are, with why: {id, name, owner, building, why}
    skipped: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def set_missing_many(
    conn: psycopg.Connection,
    missing: str,
    building: str | None = None,
    usage: bool = True,
    by: str | None = None,
    commit: bool = False,
) -> MissingResult:
    """Set what a step does when an input has no reading on many virtual
    points at once: those of a building (or of every building), by default
    only those whose class is a usage or energy quantity (`usage`; the rule
    of `suggest_missing`). The formula and step stay as they are. A point a
    template made is left out and named: set it on its template. Each point
    that changes is held until its building's points are published again,
    and is then worked out again over its whole history. A dry run (the
    default) lists them."""
    result = MissingResult(missing=missing)
    if missing not in MISSING:
        result.problems.append("missing is carry or gap")
        return result
    listed = virtual_points(conn, building)
    if listed.problems:
        result.problems.extend(listed.problems)
        return result
    with conn.cursor() as cur:
        for p in listed.points:
            one = {"id": p.id, "name": p.name, "owner": p.owner, "building": p.building}
            if p.missing == missing:
                continue
            if usage:
                cur.execute("select brick_class from entity where id = %s", (p.id,))
                if suggest_missing(cur, cur.fetchone()[0]) != "gap":
                    continue
            if p.template:
                result.skipped.append(
                    {**one, "why": f"made by the template {p.template}: set it there"}
                )
                continue
            cur.execute("savepoint one")
            got = _set(conn, point=p.id, missing=missing, by=by, note="set on many at once")
            if got.ok:
                cur.execute("release savepoint one")
                result.points.append({**one, "was": p.missing})
            else:
                cur.execute("rollback to savepoint one")
                result.skipped.append({**one, "why": "; ".join(got.problems)})
    changed = {p["id"] for p in result.points}
    if not result.points:
        result.notes.append("there is nothing to change")
    elif any(p.state != "not published" for p in listed.points if p.id in changed):
        result.notes.append(
            "each point that changes is held until its building's points are published "
            "again (Publish), and its whole history is then worked out again"
        )
    if commit and result.points:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- the list ---------------------------------------------------------------------


@dataclass
class VirtualPoint:
    id: str
    name: str
    curie: str
    class_label: str
    unit: str | None
    owner_id: str
    owner: str
    building_id: str | None
    building: str | None
    formula: str
    inputs: list[Input]
    step_s: int
    state: str  # not published | held | waiting | calculating | up to date | stopped
    words: str  # the state, said
    calculated_through: dt.datetime | None = None
    error: str | None = None
    template_id: str | None = None  # the template that made it (ops.virtual_template)
    template: str | None = None
    # what a step does when an input has no reading in it: carry | gap (0.45.2)
    missing: str = "carry"


@dataclass
class VirtualPointsResult(Result):
    action: str = "virtual_points"
    points: list[VirtualPoint] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def virtual_points(
    conn: psycopg.Connection, building: str | None = None, point: str | None = None
) -> VirtualPointsResult:
    """The virtual points of a building (or of every building, or one
    point), each with its formula as it reads now and where its calculation
    stands."""
    from plenum.ops import publish_points

    result = VirtualPointsResult()
    with conn.cursor() as cur:
        bid = None
        if building:
            try:
                bid = _resolve(cur, building)[0]
            except ValueError as exc:
                result.problems.append(str(exc))
                conn.rollback()
                return result
        places = pm._places(cur)
        live = publish_points.load(cur, []).setups
        cur.execute(
            """
            select v.point_id::text, e.name, b.curie,
                   coalesce(b.label, replace(b.local_name, '_', ' ')), p.unit,
                   o.id::text, o.name, v.formula, v.inputs::text[], v.step_s,
                   v.calculated_through, v.restart, v.redo_from, v.error,
                   ps.setup_hash, ps.point_id is not null and ps.removed_at is null,
                   (select newest_sent from point_stream_building s
                     where s.building_id = ps.building_id),
                   t.id::text, t.name, v.missing
            from virtual_point v
            left join virtual_template t on t.id = v.template_id
            join point p on p.id = v.point_id
            join entity e on e.id = p.id
            join brick_class b on b.iri = e.brick_class
            join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id)
            left join point_stream ps on ps.point_id = v.point_id
            where e.origin <> 'operator-removed' and o.origin <> 'operator-removed'
            order by o.name, e.name
            """
        )
        for (
            pid, name, curie, label, unit, owner_id, owner, text, ids, step, through,
            restart, redo, error, was, published, newest, tid, tname, missing,
        ) in cur.fetchall():  # fmt: skip
            if point and pid != point:
                continue
            b = _owner_building(cur, owner_id, places)
            if bid and b != bid:
                continue
            inputs = _inputs(cur, ids)
            now = (live.get(b) or {}).get(pid)
            if not published:
                state, words = (
                    "not published",
                    "Not in the store yet: publish the building's points",
                )
            elif was != now:
                state, words = "held", "Changed since it was published: publish the points again"
            elif error:
                state, words = "stopped", error
            elif through is None or restart:
                state, words = "waiting", "Waiting to be worked out"
            elif redo is not None or (
                newest is not None and (newest - through).total_seconds() > 3 * step + 600
            ):
                state = "calculating"
                words = f"Worked out through {through:%Y-%m-%d %H:%M} UTC, more to do"
            else:
                state, words = "up to date", "Up to date"
            result.points.append(
                VirtualPoint(
                    id=pid,
                    name=name,
                    curie=curie,
                    class_label=label,
                    unit=unit,
                    owner_id=owner_id,
                    owner=owner,
                    building_id=b,
                    building=places[b].name if b in places else None,
                    formula=shown(text, inputs, owner_id, cur),
                    inputs=inputs,
                    step_s=step,
                    state=state,
                    words=words,
                    calculated_through=through,
                    error=error,
                    template_id=tid,
                    template=tname,
                    missing=missing,
                )
            )
    conn.rollback()
    if point and not result.points:
        result.problems.append("there is no such virtual point")
    return result


def check_formula(
    conn: psycopg.Connection,
    owner: str,
    formula: str,
    step_s: int | None = None,
    point: str | None = None,
    missing: str | None = None,
    brick_class: str | None = None,
) -> dict[str, Any]:
    """A formula checked for a virtual point on `owner`, saved or not: how
    it reads, the points it names, the step it would take, and what is
    wrong with it in words. `missing`: what a step does when an input has
    no reading ('carry' or 'gap'); not given, the point's own setting, or
    for a new one what its class suggests (`brick_class`). In 'gap' an
    input whose readings are not one a step is said in `notes`. Changes
    nothing."""
    with conn.cursor() as cur:
        try:
            own_er, target = _owner(cur, owner)
        except ValueError as exc:
            conn.rollback()
            return {"ok": False, "problems": [str(exc)], "notes": [], "inputs": []}
        d = draft(cur, formula, target.id, step_s, point)
        if missing is not None and missing not in MISSING:
            d.problems.append("missing is carry or gap")
        ids = [i.id for i in d.inputs]
        synced = synced_spacing(cur, ids) if ids else {}
        suggested = default_step(cur, ids) if ids and not d.problems else None
        written = _ref_names(d.inputs, target.id, cur) if d.inputs else []
        iri = None
        if brick_class:
            try:
                iri = _point_class(cur, brick_class)[0]
            except ValueError:
                iri = None
        elif point:
            cur.execute("select brick_class from entity where id::text = %s", (point,))
            got = cur.fetchone()
            iri = got[0] if got else None
        suggested_missing = suggest_missing(cur, iri)
        if missing is None and point:
            cur.execute("select missing from virtual_point where point_id::text = %s", (point,))
            got = cur.fetchone()
            missing = got[0] if got else None
        missing = missing or suggested_missing
        if missing == "gap" and not d.problems:
            d.notes.extend(gap_notes(cur, d.inputs, d.step_s))
    conn.rollback()
    return {
        "ok": not d.problems,
        "formula": d.shown,
        "step_s": d.step_s,
        "suggested_step_s": suggested,
        "missing": missing,
        "suggested_missing": suggested_missing,
        "inputs": [
            {
                "id": i.id,
                "name": i.name,
                "owner": i.owner,
                "unit": i.unit,
                "virtual": i.virtual,
                "synced_every_s": synced.get(i.id),
                "written": written[n],  # as the formula writes it: [written]
            }
            for n, i in enumerate(d.inputs)
        ],
        "notes": d.notes,
        "problems": d.problems,
    }


# --- publishing -------------------------------------------------------------------


def setup(text: str, inputs: list[str], step_s: int, missing: str = "carry") -> dict[str, Any]:
    """What a virtual point's numbers are made of, for its setup hash. The
    default 'carry' is left out, so a point published before 0.45.2 keeps
    its hash and is not held by the upgrade."""
    out: dict[str, Any] = {"formula": text, "inputs": inputs, "step_s": step_s}
    if missing != "carry":
        out["missing"] = missing
    return out


def published(cur: psycopg.Cursor, setups: dict[str, str]) -> None:
    """Called by a publish of a building's points, before `point_stream` is
    written, with each point's new setup hash: a virtual point published for
    the first time, or as something else than before, has its whole history
    worked out (again)."""
    if not setups:
        return
    cur.execute(
        "select v.point_id::text, ps.setup_hash from virtual_point v "
        "left join point_stream ps on ps.point_id = v.point_id and ps.removed_at is null "
        "where v.point_id = any(%s::uuid[])",
        (list(setups),),
    )
    again = [pid for pid, was in cur.fetchall() if was != setups[pid]]
    if again:
        cur.execute(
            "update virtual_point set restart = true, calculated_through = null, "
            "redo_from = null, redo_to = null, error = null where point_id = any(%s::uuid[])",
            (again,),
        )


# --- a meter on the form (0.42.0) ------------------------------------------------


def meter_context(
    conn: psycopg.Connection, owner: str, brick_class: str | None = None
) -> dict[str, Any]:
    """What a person writing a meter's formula needs without leaving the
    form: the meter above it, the meters under it with what each measures
    and its points (each written as the formula would write it), the
    formula adding the submeters' points of one kind (`brick_class`, or the
    one kind every submeter has), and for a meter marked virtual why no
    total is suggested. `meter` is null when the owner is not a meter."""
    from plenum.ops.utilities import utilities

    u = utilities(conn)
    by_id = {m.id: m for m in u.meters}
    with conn.cursor() as cur:
        try:
            _, target = _owner(cur, owner)
        except ValueError as exc:
            conn.rollback()
            return {"meter": None, "problems": [str(exc)]}
        m = by_id.get(target.id)
        if m is None:
            conn.rollback()
            return {"meter": None}

        def said(x) -> dict[str, Any]:
            full = by_id.get(x.id)
            return {
                "id": x.id,
                "name": x.name,
                "building": full.building.name if full and full.building else None,
                "meter_id": full.meter_id if full else None,
                "utility": full.utility_label if full else None,
                "virtual": bool(full and full.virtual),
            }

        subs = [s.id for s in m.submeters]
        cur.execute(
            """
            select p.id::text, p.equipment_id::text, e.name, b.curie,
                   coalesce(b.label, replace(b.local_name, '_', ' ')), p.unit, p.kind
            from point p
            join entity e on e.id = p.id
            join brick_class b on b.iri = e.brick_class
            where p.equipment_id = any(%s::uuid[]) and e.origin <> 'operator-removed'
            order by e.name
            """,
            (subs,),
        )
        rows = cur.fetchall()
        texts = _owner_texts(cur, subs)
    conn.rollback()

    def ref(pid: str, owner_id: str, name: str) -> str:
        own = texts.get(owner_id)
        return f"[{own}: {name}]" if own else f"[{pid}]"

    points: dict[str, list[dict[str, Any]]] = {s: [] for s in subs}
    for pid, oid, name, curie, label, unit, kind in rows:
        points[oid].append(
            {"id": pid, "name": name, "brick_class": curie, "class_label": label,
             "unit": unit, "kind": kind, "ref": ref(pid, oid, name)}
        )  # fmt: skip
    submeters = []
    for s in m.submeters:
        full = by_id.get(s.id)
        submeters.append(
            {**said(s), "measures": [x.name for x in (full.meters if full else [])],
             "points": points.get(s.id, [])}
        )  # fmt: skip

    # the submeters' usage: one point of the same kind on each
    numeric = {s: [p for p in ps if p["kind"] == "number"] for s, ps in points.items()}
    shared = None
    if subs:
        # over the submeters that have points: one with none is said as missing
        kinds = [{p["brick_class"] for p in numeric[s]} for s in subs if numeric[s]]
        shared = sorted(set.intersection(*kinds)) if kinds else []
    usage: dict[str, Any] | None = None
    if subs:
        kind = brick_class or (shared[0] if shared and len(shared) == 1 else None)
        if kind is None:
            usage = {"formula": None, "missing": [], "note": (
                "choose What it is first: the meters under it read more than one kind "
                "of value" if shared else "the meters under it have no kind of value in common"
            )}  # fmt: skip
        else:
            picked, missing = [], []
            for s in m.submeters:
                one = [p for p in numeric[s.id] if p["brick_class"] == kind]
                if len(one) == 1:
                    picked.append(one[0])
                else:
                    missing.append(s.name)
            note = None
            if missing:
                note = f"no single point of that kind on {', '.join(missing)}"
            if len(picked) > MAX_INPUTS:
                note = f"{len(picked)} points: a formula reads at most {MAX_INPUTS}"
                picked = []
            units = {p["unit"] for p in picked}
            if len(units) > 1:
                said = ", ".join(sorted(x or "none" for x in units))
                note = f"the points are in different units ({said}): Plenum does not convert"
            usage = {
                "brick_class": kind,
                "formula": " + ".join(p["ref"] for p in picked) or None,
                "missing": missing,
                "note": note,
            }

    why = None
    if m.virtual:
        empty = [s.name for s in m.submeters if not numeric.get(s.id)]
        if not m.submeters:
            why = "it has no meters under it on Utilities yet, so there is nothing to add up"
        elif empty:
            why = (
                "a total is suggested once every meter under it has points: "
                f"{', '.join(empty)} {'has' if len(empty) == 1 else 'have'} none yet"
            )
        elif not shared:
            why = "the meters under it have no kind of value in common to add up"
        else:
            why = None  # a suggestion is there, or the meter already has those points
    return {
        "meter": said(m),
        "parent": said(m.submeter_of) if m.submeter_of else None,
        "submeters": submeters,
        "usage": usage,
        "why_no_total": why,
    }


# --- building totals --------------------------------------------------------------


def total_proposals(conn: psycopg.Connection, building: str | None = None) -> dict[str, Any]:
    """For each meter marked virtual (a sum of the meters under it), the
    virtual points Plenum would make: one for each thing every meter under
    it measures, with their sum as its formula. Nothing is made here: a
    person confirms each (`set_virtual_point`), and may change it first.
    A measure the virtual meter already has a point for is not proposed."""
    from plenum.ops.utilities import utilities

    u = utilities(conn, building)
    out: list[dict[str, Any]] = []
    notes: list[str] = []
    with conn.cursor() as cur:
        for m in u.meters:
            if not m.virtual or not m.submeters:
                continue
            subs = [s.id for s in m.submeters]
            cur.execute(
                """
                select p.equipment_id::text, o.name, e.name, b.curie,
                       coalesce(b.label, replace(b.local_name, '_', ' ')), p.unit, p.id::text
                from point p
                join entity e on e.id = p.id
                join entity o on o.id = p.equipment_id
                join brick_class b on b.iri = e.brick_class
                where p.equipment_id = any(%s::uuid[]) and p.kind = 'number'
                  and e.origin <> 'operator-removed'
                order by o.name, e.name
                """,
                ([m.id, *subs],),
            )
            mine: set[str] = set()
            by_class: dict[str, list[tuple]] = {}
            got = cur.fetchall()
            texts = _owner_texts(cur, [r[0] for r in got if r[0] != m.id])
            for owner_id, _owner_name, name, curie, label, unit, pid in got:
                if owner_id == m.id:
                    mine.add(curie)
                else:
                    own = texts.get(owner_id)
                    ref = f"{own}: {name}" if own else pid
                    by_class.setdefault(curie, []).append((owner_id, ref, name, label, unit))
            for curie, rows in by_class.items():
                if curie in mine:
                    continue
                if sorted(r[0] for r in rows) != sorted(subs):
                    continue  # not one of it on every meter under
                units = {r[4] for r in rows}
                if len(units) != 1:
                    notes.append(
                        f"{m.name}: the meters under it read {rows[0][3]} in different units "
                        f"({', '.join(sorted(x or 'none' for x in units))}), so no sum is proposed"
                    )
                    continue
                if len(rows) > MAX_INPUTS:
                    notes.append(
                        f"{m.name} has {len(rows)} meters under it; a formula reads at most "
                        f"{MAX_INPUTS} points"
                    )
                    continue
                out.append(
                    {
                        "owner": m.id,
                        "owner_name": m.name,
                        "brick_class": curie,
                        "class_label": rows[0][3],
                        "name": rows[0][3],
                        "unit": rows[0][4],
                        "formula": " + ".join(f"[{r[1]}]" for r in rows),
                    }
                )
    conn.rollback()
    return {"proposals": out, "notes": notes}
