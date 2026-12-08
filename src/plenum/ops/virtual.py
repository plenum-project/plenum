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
- the formula, the step and the unit are what a virtual point's numbers
  mean (`publish_points.setup_hash`): changing one holds the point until
  the building's points are published again, and the publish has its whole
  history worked out again (`published`)

Like every edit, a dry run unless `commit=True`.
"""

from __future__ import annotations

import datetime as dt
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
MAX_DEPTH = 5  # a virtual point reading a virtual point reading ...
DEFAULT_STEP_S = 300
STEPS = (60, 300, 900, 1800, 3600, 86400)  # what the page offers; any 1..86400 is taken


def parse(text: str) -> fx.Formula:
    """A virtual point's formula: a number, naming points only."""
    return fx.parse(text, want="number", max_refs=MAX_INPUTS, this_point=False)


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


def _find(cur: psycopg.Cursor, ref: str, owner_id: str, building: str | None, places: dict):
    """The point a [name] means, for a virtual point on `owner_id` -> Input.
    Raises ValueError in words."""
    try:
        cur.execute(_POINT + " and p.id = %s", (str(uuid.UUID(ref)),))
        row = cur.fetchone()
        if row is None:
            raise ValueError(f"[{ref}] is not a point in the model")
        return Input(*row)
    except (ValueError, AttributeError) as exc:
        if "is not a point" in str(exc):
            raise
    cur.execute(_POINT + " and o.id = %s and lower(e.name) = lower(%s)", (owner_id, ref))
    rows = cur.fetchall()
    if len(rows) == 1:
        return Input(*rows[0])
    found: list[tuple] = []
    at = ref.find(":")
    while at > 0 and not found:
        own, name = ref[:at].strip(), ref[at + 1 :].strip()
        if own and name:
            cur.execute(
                _POINT + " and lower(o.name) = lower(%s) and lower(e.name) = lower(%s)",
                (own, name),
            )
            found = cur.fetchall()
        at = ref.find(":", at + 1)
    if len(found) > 1:
        here = [r for r in found if _owner_building(cur, r[2], places) == building]
        if len(here) != 1:
            raise ValueError(
                f"[{ref}] is in more than one building: give the point's id in the brackets"
            )
        found = here
    if not found:
        raise ValueError(
            f"there is no point [{ref}]: write a point of the same owner by its name, "
            "or another's as [Owner: Point name]"
        )
    return Input(*found[0])


def _inputs(cur: psycopg.Cursor, ids: list[str]) -> list[Input]:
    """The points with these ids, in that order; one that is gone says so."""
    cur.execute(_POINT + " and p.id = any(%s::uuid[])", (ids,))
    got = {r[0]: Input(*r) for r in cur.fetchall()}
    return [got.get(i) or Input(i, "a point that was removed", None, None, None, None, gone=True)
            for i in ids]  # fmt: skip


def _ref_names(inputs: list[Input], owner_id: str | None) -> list[str]:
    return [i.name if i.owner_id == owner_id or i.gone else f"{i.owner}: {i.name}" for i in inputs]


def shown(text: str, inputs: list[Input], owner_id: str | None) -> str:
    """A saved formula with its points' present names."""
    try:
        return fx.written(parse(text), _ref_names(inputs, owner_id))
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


def default_step(cur: psycopg.Cursor, ids: list[str]) -> int:
    """The longest interval among the inputs' published sampling, or five
    minutes when none has one."""
    cur.execute(
        "select max(coalesce((ps.row ->> 'sample_interval_s')::int, v.step_s)) "
        "from unnest(%s::uuid[]) as i(id) "
        "left join point_stream ps on ps.point_id = i.id and ps.removed_at is null "
        "left join virtual_point v on v.point_id = i.id",
        (ids,),
    )
    got = cur.fetchone()[0]
    return max(int(got), 1) if got else DEFAULT_STEP_S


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
        d.problems.append(str(exc))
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
    d.shown = fx.written(d.formula, _ref_names(d.inputs, owner_id))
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
        "p.equipment_id::text, p.location_id::text, p.collection_id::text "
        "from virtual_point v join point p on p.id = v.point_id where v.point_id = %s",
        (pid,),
    )
    return cur.fetchone()


def _keep_formula(cur, pid: str, d: Draft, unit: str | None, by: str | None) -> None:
    cur.execute(
        "update virtual_point_formula set to_at = now() where point_id = %s and to_at is null",
        (pid,),
    )
    cur.execute(
        "insert into virtual_point_formula (point_id, formula, inputs, step_s, unit, set_by) "
        "values (%s, %s, %s::uuid[], %s, %s, %s)",
        (pid, d.shown, [i.id for i in d.inputs], d.step_s, unit, by),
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

    Nothing is calculated here: the point reaches the store when the
    building's points are published, and is worked out after that. Changing
    the formula, step or unit of a published one holds it until then."""
    return _finish(
        conn,
        _set(conn, point, owner, brick_class, name, unit, formula, step_s, by, note),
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
) -> EditResult:
    """`set_virtual_point` without its commit or rollback, so a template
    (`ops.virtual_template`) can make or change many in one transaction.
    Nothing is written when the result has a problem. `template`: the
    template doing it; a point made by a template is changed by no one else."""
    result = EditResult(action="set_virtual_point")
    with conn.cursor() as cur:
        pid = None
        try:
            if point is not None:
                pid, old_name, curie = _resolve(cur, point, kinds=("point",))
                row = _row(cur, pid)
                if row is None:
                    raise ValueError(f"{old_name} is not a virtual point: it is read from a device")
                old_formula, old_inputs, old_step, old_unit, *own = row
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
                else shown(old_formula, _inputs(cur, old_inputs), owner_id),
                owner_id,
                step_s if step_s is not None else (old_step if formula is None else None),
                pid,
            )
            if d.problems:
                result.problems.extend(d.problems)
                return result
            result.notes.extend(d.notes)

        if pid is None:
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
                "changed_by, template_id) values (%s, %s, %s::uuid[], %s, %s, %s, %s)",
                (pid, d.shown, [i.id for i in d.inputs], d.step_s, by, by, template),
            )
            _keep_formula(cur, pid, d, new_unit, by)
            result.after = {
                "name": new_name,
                "class": new_curie,
                "unit": new_unit,
                "formula": d.shown,
                "step_s": d.step_s,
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
        was_shown = shown(old_formula, _inputs(cur, old_inputs), owner_id)
        if d is not None:
            if d.shown != was_shown or [i.id for i in d.inputs] != old_inputs:
                before["formula"], after["formula"] = was_shown, d.shown
            if d.step_s != old_step:
                before["step_s"], after["step_s"] = old_step, d.step_s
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
        if "formula" in after or "step_s" in after:
            cur.execute(
                "update virtual_point set formula = %s, inputs = %s::uuid[], step_s = %s, "
                "changed_by = %s, changed_at = now() where point_id = %s",
                (d.shown, [i.id for i in d.inputs], d.step_s, by, pid),
            )
            _keep_formula(cur, pid, d, new_unit, by)
            _log(
                cur,
                pid,
                "set_formula",
                {k: v for k, v in before.items() if k in ("formula", "step_s")},
                {k: v for k, v in after.items() if k in ("formula", "step_s")},
                by,
                note,
            )
        if {"formula", "step_s", "unit"} & set(after):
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
        owner_id = next(o for o in row[4:] if o)
        result.before = {"name": name, "formula": shown(row[0], _inputs(cur, row[1]), owner_id)}
        _log(cur, owner_id, "remove", {"point": pid, **result.before}, {}, by, note)
        cur.execute(
            "update virtual_point_formula set to_at = now() where point_id = %s and to_at is null",
            (pid,),
        )
        cur.execute("delete from entity where id = %s", (pid,))
    return _finish(conn, result, commit)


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
                   t.id::text, t.name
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
            restart, redo, error, was, published, newest, tid, tname,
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
                    formula=shown(text, inputs, owner_id),
                    inputs=inputs,
                    step_s=step,
                    state=state,
                    words=words,
                    calculated_through=through,
                    error=error,
                    template_id=tid,
                    template=tname,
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
) -> dict[str, Any]:
    """A formula checked for a virtual point on `owner`, saved or not: how
    it reads, the points it names, the step it would take, and what is
    wrong with it in words. Changes nothing."""
    with conn.cursor() as cur:
        try:
            own_er, target = _owner(cur, owner)
        except ValueError as exc:
            conn.rollback()
            return {"ok": False, "problems": [str(exc)], "notes": [], "inputs": []}
        d = draft(cur, formula, target.id, step_s, point)
    conn.rollback()
    return {
        "ok": not d.problems,
        "formula": d.shown,
        "step_s": d.step_s,
        "inputs": [
            {"id": i.id, "name": i.name, "owner": i.owner, "unit": i.unit, "virtual": i.virtual}
            for i in d.inputs
        ],
        "notes": d.notes,
        "problems": d.problems,
    }


# --- publishing -------------------------------------------------------------------


def setup(text: str, inputs: list[str], step_s: int) -> dict[str, Any]:
    """What a virtual point's numbers are made of, for its setup hash."""
    return {"formula": text, "inputs": inputs, "step_s": step_s}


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
                       coalesce(b.label, replace(b.local_name, '_', ' ')), p.unit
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
            for owner_id, owner, name, curie, label, unit in cur.fetchall():
                if owner_id == m.id:
                    mine.add(curie)
                else:
                    by_class.setdefault(curie, []).append((owner_id, owner, name, label, unit))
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
                        "formula": " + ".join(f"[{r[1]}: {r[2]}]" for r in rows),
                    }
                )
    conn.rollback()
    return {"proposals": out, "notes": notes}
