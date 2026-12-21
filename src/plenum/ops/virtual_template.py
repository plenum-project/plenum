"""Virtual point templates: a virtual point written once for a kind of
equipment and made on every equipment of that kind (0.22.1, migration
0061; docs/data-integration.md, Templates).

    for    Air Handling Unit
    makes  Supply Return Temperature Difference, °F
    as     [Return Air Temperature Sensor] - [Supply Air Temperature Sensor]

A template is for a Brick equipment class and the classes under it (a
meter is equipment, so it may be a meter class). Its formula is in the
language of every virtual point (`ops.virtual`), and each `[name]` is read
on each equipment in turn:

1. a point of that equipment with that name, else
2. the one point of that equipment of that Brick class, or of a class
   under it. Two such points is no answer: the name says which.

A template's formula names only points of the equipment itself.

Each point a template makes is an ordinary virtual point, its inputs fixed
to point ids, worked out, published and held like any other; it records
its template (`virtual_point.template_id`). So the calculation knows
nothing of templates.

Rules kept here:

- Plenum never makes a point by itself. `apply_template` says, for every
  equipment the template is for, whether it will get the point, has it
  already, or cannot and why, and makes them when a person commits. An
  equipment added later is offered by the next `apply_template`.
- An equipment that cannot have the point is never an error: it is
  listed, so the gap in the model is seen and fixed where it is.
- Changing a template changes every point it made. One the new formula
  cannot be read on keeps its point as it was, and is listed.
- A point made by a template is changed only through it; `detach_point`
  makes it an ordinary virtual point.
- Removing a template leaves its points as ordinary virtual points,
  unless they are asked to go too.

Like every edit, a dry run unless `commit=True`.
"""

from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum import formula as fx
from plenum.ops import publish_mechanical as pm
from plenum.ops import virtual
from plenum.ops.edit import _log
from plenum.ops.mechanical import _class, _resolve
from plenum.ops.points import _point_class
from plenum.ops.results import Result
from plenum.ops.units import resolve as _resolve_unit

# --- results ----------------------------------------------------------------------


@dataclass
class Place:
    """One equipment a template is for, and what applying it there does."""

    equipment_id: str
    equipment: str
    building_id: str | None
    building: str | None
    state: str  # will | has | cannot | changed | same | kept
    why: str | None = None  # for cannot and kept, in words
    point_id: str | None = None
    formula: str | None = None  # as it reads on this equipment


@dataclass
class Template:
    id: str | None
    name: str
    for_class: str  # curie
    for_label: str
    brick_class: str  # curie of the point it makes
    class_label: str
    point_name: str
    unit: str | None
    step_s: int | None
    formula: str
    made: int = 0  # points it has made
    could: int = 0  # more equipment that can have it now
    cannot: int = 0  # equipment it is for that cannot
    # what each point does when an input has no reading in a step (0.45.2)
    missing: str = "carry"


@dataclass
class TemplateResult(Result):
    action: str = ""
    committed: bool = False
    template: Template | None = None
    places: list[Place] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class TemplatesResult(Result):
    action: str = "virtual_templates"
    templates: list[Template] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _finish(conn: psycopg.Connection, result: TemplateResult, commit: bool) -> TemplateResult:
    for p in result.places:
        result.counts[p.state] = result.counts.get(p.state, 0) + 1
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- reading a template on the model ----------------------------------------------

_UNDER = """
    with recursive t as (
        select %s::text as iri
        union
        select s.class_iri from brick_subclass s join t on s.parent_iri = t.iri
    )
    select iri from t
"""


def _under(cur: psycopg.Cursor, iri: str) -> set[str]:
    cur.execute(_UNDER, (iri,))
    return {r[0] for r in cur.fetchall()}


def _named_class(cur: psycopg.Cursor, ref: str) -> str | None:
    """The Brick point class a [name] means, by its curie, its name as Brick
    writes it or its name in words -> iri; None when it is none, or more
    than one."""
    cur.execute(
        "select iri from brick_class where kind = 'Point' and not deprecated and "
        "(curie = %s or lower(local_name) = lower(replace(%s, ' ', '_')) "
        " or lower(label) = lower(%s))",
        (ref, ref, ref),
    )
    rows = cur.fetchall()
    return rows[0][0] if len(rows) == 1 else None


def _load(cur: psycopg.Cursor, template: str) -> tuple:
    try:
        tid = str(uuid.UUID(template))
        cur.execute("select id::text from virtual_template where id = %s", (tid,))
    except ValueError:
        cur.execute(
            "select id::text from virtual_template where lower(name) = lower(%s)",
            (template.strip(),),
        )
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"there is no template {template!r}")
    cur.execute(
        """
        select t.id::text, t.name, t.equipment_class, ec.curie,
               coalesce(ec.label, replace(ec.local_name, '_', ' ')),
               t.point_class, pc.curie, coalesce(pc.label, replace(pc.local_name, '_', ' ')),
               t.point_name, t.unit, t.step_s, t.formula, t.missing
        from virtual_template t
        join brick_class ec on ec.iri = t.equipment_class
        join brick_class pc on pc.iri = t.point_class
        where t.id = %s
        """,
        (row[0],),
    )
    return cur.fetchone()


def _template(row: tuple) -> Template:
    tid, name, _eiri, ecurie, elabel, _piri, pcurie, plabel, pname, unit, step, text, gap = row
    return Template(tid, name, ecurie, elabel, pcurie, plabel, pname, unit, step, text, missing=gap)


@dataclass
class _Read:
    """A template's formula read on one equipment."""

    place: Place
    ids: list[str] = field(default_factory=list)


def _read(
    cur: psycopg.Cursor,
    equipment_class: str,
    f: fx.Formula,
    point_name: str,
    template_id: str | None,
    building: str | None = None,
    only: list[str] | None = None,
) -> list[_Read]:
    """Every equipment of the class (and the classes under it), with the
    points the formula's names mean there. Reads only."""
    places = pm._places(cur)
    cur.execute(
        "select e.id::text, e.name from entity e where e.kind = 'equipment' "
        "and e.origin <> 'operator-removed' and e.brick_class = any(%s) order by e.name",
        (sorted(_under(cur, equipment_class)),),
    )
    equipment = cur.fetchall()
    ids = [e[0] for e in equipment]
    cur.execute(
        "select p.equipment_id::text, p.id::text, e.name, e.brick_class, v.template_id::text "
        "from point p join entity e on e.id = p.id "
        "left join virtual_point v on v.point_id = p.id "
        "where p.equipment_id = any(%s::uuid[]) and e.origin <> 'operator-removed' "
        "order by e.name",
        (ids,),
    )
    points: dict[str, list[tuple]] = {}
    for eq, pid, name, iri, made_by in cur.fetchall():
        points.setdefault(eq, []).append((pid, name, iri, made_by))
    classes = {}
    for ref in f.refs:
        iri = _named_class(cur, ref)
        classes[ref] = _under(cur, iri) if iri else set()

    out: list[_Read] = []
    for eq, eq_name in equipment:
        if only is not None and eq not in only:
            continue
        b = virtual._owner_building(cur, eq, places)
        if building and b != building:
            continue
        place = Place(eq, eq_name, b, places[b].name if b in places else None, "will")
        one = _Read(place)
        out.append(one)
        mine = points.get(eq, [])
        has = [p for p in mine if template_id and p[3] == template_id]
        if has:
            place.state, place.point_id = "has", has[0][0]
        others = [p for p in mine if not (template_id and p[3] == template_id)]
        missing: list[str] = []
        for ref in f.refs:
            # spaces folded: the parser folds them inside [..] (0.46.0)
            named = [p for p in others if virtual._fold(p[1]) == virtual._fold(ref)]
            got = named or [p for p in others if p[2] in classes[ref]]
            if len(got) == 1:
                one.ids.append(got[0][0])
            elif not got:
                missing.append(f"it has no {ref}")
            else:
                names = ", ".join(p[1] for p in got[:4])
                missing.append(
                    f"{len(got)} of its points are a {ref} ({names}): "
                    "name the one meant in the formula"
                )
        if missing:
            one.ids = []
            if place.state != "has":
                place.state = "cannot"
            place.why = "; ".join(missing)
        elif place.state == "will" and virtual._fold(point_name) in {
            virtual._fold(p[1]) for p in others
        }:
            place.state, place.why = "cannot", f"it already has a point named {point_name}"
    return out


def _on(f: fx.Formula, ids: list[str]) -> str:
    """The formula as one equipment's virtual point takes it: its points
    by id."""
    return fx.written(f, ids)


# --- the list ---------------------------------------------------------------------


def templates(conn: psycopg.Connection) -> TemplatesResult:
    """Every template, with how many points it has made, how many more
    equipment could have it now, and how many it is for that cannot."""
    result = TemplatesResult()
    with conn.cursor() as cur:
        cur.execute("select id::text from virtual_template order by lower(name)")
        for (tid,) in cur.fetchall():
            row = _load(cur, tid)
            t = _template(row)
            try:
                f = virtual.parse(t.formula)
            except fx.FormulaError:
                result.templates.append(t)
                continue
            for r in _read(cur, row[2], f, t.point_name, tid):
                if r.place.state == "has":
                    t.made += 1
                elif r.place.state == "will":
                    t.could += 1
                else:
                    t.cannot += 1
            result.templates.append(t)
    conn.rollback()
    return result


# --- making and changing ----------------------------------------------------------


def set_template(
    conn: psycopg.Connection,
    template: str | None = None,
    name: str | None = None,
    for_class: str | None = None,
    brick_class: str | None = None,
    point_name: str | None = None,
    unit: str | None = None,
    formula: str | None = None,
    step_s: int | None = None,
    by: str | None = None,
    commit: bool = False,
    missing: str | None = None,
) -> TemplateResult:
    """Make a template (no `template`: `name`, `for_class`, `brick_class`
    and `formula` are needed) or change one (only what is given changes).

    - `name`: the template's own name.
    - `for_class`: the Brick equipment class it is for; classes under it
      are taken in.
    - `brick_class`, `point_name`, `unit`: the point it makes. The name is
      the class's when not given; "" for no unit.
    - `formula`: see the module. `[names]` are read on each equipment.
    - `step_s`: seconds between values; 0 lets each point take the longest
      interval among its own inputs (the default).
    - `missing`: what each point does when an input has no reading in a
      step, 'carry' or 'gap' (`virtual.set_virtual_point`); a new template
      takes what its point class suggests.

    Making a template makes no point: `apply_template` does. Changing one
    changes every point it made, and the result lists each: `changed`,
    `same`, or `kept` as it was with why."""
    result = TemplateResult(action="set_virtual_template")
    with conn.cursor() as cur:
        try:
            old = _load(cur, template) if template is not None else None
            if old is None and not (name and for_class and brick_class and formula):
                raise ValueError(
                    "a new template needs a name, the equipment class it is for, the class "
                    "of the point it makes and its formula"
                )
            if old:
                tid, o_name, e_iri, e_curie, e_label = old[:5]
                p_iri, p_curie, p_label, o_pname, o_unit, o_step, o_formula, o_missing = old[5:]
            else:
                tid = o_name = o_pname = o_unit = o_step = o_formula = o_missing = None
            if missing is not None and missing not in virtual.MISSING:
                raise ValueError("missing is carry (use the last reading) or gap (leave it empty)")
            new_name = (name.strip() if name is not None else None) or o_name
            if not new_name:
                raise ValueError("the template needs a name")
            cur.execute(
                "select 1 from virtual_template where lower(name) = lower(%s) "
                "and id is distinct from %s",
                (new_name, tid),
            )
            if cur.fetchone():
                raise ValueError(f"there is already a template named {new_name}")
            if for_class is not None:
                e_iri, e_curie, e_label = _class(cur, for_class)
                if e_curie == "brick:Equipment":
                    raise ValueError(
                        "Equipment is every equipment there is: pick the kind the template is for"
                    )
            if brick_class is not None:
                p_iri, p_curie, p_label = _point_class(cur, brick_class)
            if point_name is not None:
                new_pname = point_name.strip() or p_label
            elif old and brick_class is None:
                new_pname = o_pname
            else:
                # the name follows the class while it is the class's own
                new_pname = p_label if not old or o_pname == old[7] else o_pname
            new_unit = o_unit
            if unit is not None:
                new_unit = None
                if unit.strip():
                    new_unit, _ = _resolve_unit(cur, unit)
                    if new_unit is None:
                        raise ValueError(f"{unit.strip()!r} is not in the units list")
            new_step = o_step if step_s is None else (step_s or None)
            if new_step is not None and not 1 <= new_step <= 86400:
                raise ValueError("the step is between 1 second and 1 day")
            try:
                f = virtual.parse(formula if formula is not None else o_formula)
            except fx.FormulaError as exc:
                raise ValueError(str(exc)) from None
            if not f.refs:
                raise ValueError(
                    "the formula reads no point: name at least one in [square brackets]"
                )
            for ref in f.refs:
                try:
                    uuid.UUID(ref)
                except ValueError:
                    continue
                raise ValueError(
                    "a template names points by what they are, not by id: an id is one "
                    "equipment's point"
                )
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)

        new_missing = missing or o_missing or virtual.suggest_missing(cur, p_iri)
        t = Template(
            tid, new_name, e_curie, e_label, p_curie, p_label, new_pname, new_unit, new_step,
            f.text, missing=new_missing,
        )  # fmt: skip
        result.template = t
        reads = _read(cur, e_iri, f, new_pname, tid)
        if old is None:
            cur.execute(
                "insert into virtual_template (name, equipment_class, point_class, point_name, "
                "unit, step_s, formula, made_by, changed_by, missing) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) returning id::text",
                (
                    new_name,
                    e_iri,
                    p_iri,
                    new_pname,
                    new_unit,
                    new_step,
                    f.text,
                    by,
                    by,
                    new_missing,
                ),  # fmt: skip
            )
            t.id = cur.fetchone()[0]
            for r in reads:
                result.places.append(r.place)
            t.could = sum(r.place.state == "will" for r in reads)
            t.cannot = sum(r.place.state == "cannot" for r in reads)
            if not reads:
                result.notes.append(f"there is no {e_label} in the model yet")
            elif not t.could:
                result.notes.append(
                    f"none of the {len(reads)} {e_label} can have it as the model is: "
                    "see why on each"
                )
            else:
                result.notes.append(
                    f"{t.could} of {len(reads)} {e_label} can have it: apply the template "
                    "to make the points"
                )
            return _finish(conn, result, commit)

        if (new_name, e_iri, p_iri, new_pname, new_unit, new_step, f.text, new_missing) == (
            o_name, old[2], old[5], o_pname, o_unit, o_step, o_formula, o_missing,
        ):  # fmt: skip
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)
        cur.execute(
            "update virtual_template set name = %s, equipment_class = %s, point_class = %s, "
            "point_name = %s, unit = %s, step_s = %s, formula = %s, missing = %s, "
            "changed_by = %s, changed_at = now() where id = %s",
            (new_name, e_iri, p_iri, new_pname, new_unit, new_step, f.text, new_missing, by, tid),
        )
        # every point it made follows, whatever equipment it is on now
        by_eq = {r.place.equipment_id: r for r in reads}
        cur.execute(
            "select v.point_id::text, p.equipment_id::text, o.name from virtual_point v "
            "join point p on p.id = v.point_id join entity o on o.id = p.equipment_id "
            "where v.template_id = %s order by o.name",
            (tid,),
        )
        made = cur.fetchall()
    for pid, eq, eq_name in made:
        r = by_eq.get(eq)
        if r is None:
            result.places.append(
                Place(eq, eq_name, None, None, "kept", f"it is no longer a {e_label}", pid)
            )
            continue
        place = r.place
        place.point_id = pid
        if not r.ids:
            place.state = "kept"
            result.places.append(place)
            continue
        got = virtual._set(
            conn,
            point=pid,
            brick_class=p_curie,
            name=new_pname,
            unit=new_unit or "",
            formula=_on(f, r.ids),
            step_s=new_step,
            by=by,
            note=f"template {new_name}",
            template=tid,
            missing=new_missing,
        )
        if got.ok:
            place.state, place.formula = "changed", got.after.get("formula")
        elif got.problems == ["nothing to change"]:
            place.state = "same"
        else:
            place.state, place.why = "kept", "; ".join(got.problems)
        result.places.append(place)
    t.made = len(made)
    kept = sum(p.state == "kept" for p in result.places)
    if kept:
        result.notes.append(
            f"{kept} point{'' if kept == 1 else 's'} it made could not follow and "
            f"{'is' if kept == 1 else 'are'} as before"
        )
    if any(p.state == "changed" for p in result.places):
        result.notes.append(
            "a changed point that is published is held until its building's points are "
            "published again; its whole history is then worked out again"
        )
    return _finish(conn, result, commit)


def apply_template(
    conn: psycopg.Connection,
    template: str,
    building: str | None = None,
    only: list[str] | None = None,
    by: str | None = None,
    commit: bool = False,
) -> TemplateResult:
    """Make a template's point on the equipment it is for, in one building
    or in all. Each equipment comes back as `will` get the point (made, when
    committed), `has` it already, or `cannot`, with why. `only`: the ids of
    the equipment to make it on, when not all that can."""
    result = TemplateResult(action="apply_virtual_template")
    with conn.cursor() as cur:
        try:
            row = _load(cur, template)
            bid = _resolve(cur, building)[0] if building else None
            f = virtual.parse(row[11])
        except (ValueError, fx.FormulaError) as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        t = result.template = _template(row)
        reads = _read(cur, row[2], f, t.point_name, t.id, bid)
    for r in reads:
        place = r.place
        result.places.append(place)
        if place.state != "will":
            continue
        if only is not None and place.equipment_id not in only:
            place.state, place.why = "cannot", "left out"
            continue
        got = virtual._set(
            conn,
            owner=place.equipment_id,
            brick_class=t.brick_class,
            name=t.point_name,
            unit=t.unit,
            formula=_on(f, r.ids),
            step_s=t.step_s,
            by=by,
            note=f"template {t.name}",
            template=t.id,
            missing=t.missing,
        )
        if got.ok:
            place.point_id, place.formula = got.target.id, got.after["formula"]
            result.notes.extend(n for n in got.notes if n not in result.notes)
        else:
            place.state, place.why = "cannot", "; ".join(got.problems)
    if not reads:
        result.notes.append(
            f"there is no {t.for_label}" + (" in that building" if building else " in the model")
        )
    elif not any(p.state == "will" for p in result.places):
        result.notes.append("there is nothing to make")
    return _finish(conn, result, commit)


def detach_point(
    conn: psycopg.Connection, point: str, by: str | None = None, commit: bool = False
) -> TemplateResult:
    """Make a point a template made an ordinary virtual point: the template
    no longer changes it, and it can be changed by hand. The template may
    then make its point on that equipment again."""
    result = TemplateResult(action="detach_virtual_point")
    with conn.cursor() as cur:
        try:
            pid, name, _curie = _resolve(cur, point, kinds=("point",))
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        made_by = virtual.template_of(cur, pid)
        if made_by is None:
            result.problems.append(f"{name} is not made by a template")
            return _finish(conn, result, commit)
        result.template = _template(_load(cur, made_by[0]))
        cur.execute("update virtual_point set template_id = null where point_id = %s", (pid,))
        _log(cur, pid, "set_formula", {"template": made_by[1]}, {"template": None}, by, None)
        result.notes.append(f"{name} is no longer changed by the template {made_by[1]}")
    return _finish(conn, result, commit)


def remove_template(
    conn: psycopg.Connection,
    template: str,
    remove_points: bool = False,
    by: str | None = None,
    commit: bool = False,
) -> TemplateResult:
    """Remove a template. Its points stay, as ordinary virtual points,
    unless `remove_points`: then they leave the model with it (their
    samples stay in the store), and the whole is refused while another
    formula reads one of them."""
    result = TemplateResult(action="remove_virtual_template")
    with conn.cursor() as cur:
        try:
            row = _load(cur, template)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        t = result.template = _template(row)
        cur.execute(
            "select v.point_id::text, e.name, p.equipment_id::text, o.name, v.formula, "
            "v.inputs::text[] from virtual_point v join point p on p.id = v.point_id "
            "join entity e on e.id = p.id join entity o on o.id = p.equipment_id "
            "where v.template_id = %s order by o.name",
            (t.id,),
        )
        made = cur.fetchall()
        t.made = len(made)
        if remove_points:
            for pid, name, _eq, eq_name, _text, _ids in made:
                why = virtual.read_by(cur, pid, f"{eq_name}: {name}")
                if why:
                    result.problems.append(why)
            if result.problems:
                return _finish(conn, result, commit)
            for pid, name, eq, _eq_name, text, inputs in made:
                before = {
                    "point": pid,
                    "name": name,
                    "formula": virtual.shown(text, virtual._inputs(cur, inputs), eq, cur),
                }
                _log(cur, eq, "remove", before, {}, by, f"template {t.name}")
                cur.execute(
                    "update virtual_point_formula set to_at = now() "
                    "where point_id = %s and to_at is null",
                    (pid,),
                )
                cur.execute("delete from entity where id = %s", (pid,))
            if made:
                result.notes.append(f"{len(made)} point{'' if len(made) == 1 else 's'} removed")
        elif made:
            result.notes.append(
                f"its {len(made)} point{'' if len(made) == 1 else 's'} stay"
                f"{'s' if len(made) == 1 else ''}, as ordinary virtual points"
            )
        cur.execute("delete from virtual_template where id = %s", (t.id,))
    return _finish(conn, result, commit)


def template_points(conn: psycopg.Connection, for_class: str) -> dict[str, Any]:
    """What a template's formula can name on a kind of equipment: the Brick
    classes and the names of the points its equipment have, each with how
    many of the equipment have exactly one (so the name reads there).
    Points a template made are left out. Changes nothing."""
    out: dict[str, Any] = {"ok": False, "problems": [], "equipment": 0, "points": []}
    with conn.cursor() as cur:
        try:
            e_iri, _curie, e_label = _class(cur, for_class)
        except ValueError as exc:
            out["problems"].append(str(exc))
            conn.rollback()
            return out
        cur.execute(
            "select e.id::text from entity e where e.kind = 'equipment' "
            "and e.origin <> 'operator-removed' and e.brick_class = any(%s)",
            (sorted(_under(cur, e_iri)),),
        )
        ids = [r[0] for r in cur.fetchall()]
        cur.execute(
            "select p.equipment_id::text, e.name, coalesce(c.label, ''), coalesce(p.unit, '') "
            "from point p join entity e on e.id = p.id "
            "left join brick_class c on c.iri = e.brick_class "
            "left join virtual_point v on v.point_id = p.id "
            "where p.equipment_id = any(%s::uuid[]) and e.origin <> 'operator-removed' "
            "and v.template_id is null",
            (ids,),
        )
        rows = cur.fetchall()
    conn.rollback()
    # per equipment, how many of its points answer to each text
    count: dict[tuple[str, str], dict[str, int]] = {}
    said: dict[tuple[str, str], str] = {}
    units: dict[tuple[str, str], set[str]] = {}
    for eq, name, label, unit in rows:
        for what, text in (("class", label), ("name", name)):
            if not text or (what == "name" and text.lower() == label.lower()):
                continue
            key = (what, text.lower())
            said.setdefault(key, text)
            count.setdefault(key, {})
            count[key][eq] = count[key].get(eq, 0) + 1
            if unit:
                units.setdefault(key, set()).add(unit)
    points = [
        {
            "text": said[key],
            "what": key[0],
            "on": sum(n == 1 for n in per.values()),
            "several": sum(n > 1 for n in per.values()),
            "units": sorted(units.get(key, set())),
        }
        for key, per in count.items()
    ]
    points.sort(key=lambda p: (-p["on"], p["what"], p["text"].lower()))
    out.update(ok=True, for_label=e_label, equipment=len(ids), points=points)
    return out


def check_template(
    conn: psycopg.Connection,
    for_class: str,
    formula: str,
    point_name: str | None = None,
    template: str | None = None,
) -> dict[str, Any]:
    """A template's formula read on the model, saved or not: which
    equipment could have the point and which cannot, with why. Changes
    nothing."""
    out: dict[str, Any] = {"ok": False, "problems": [], "places": [], "formula": None}
    with conn.cursor() as cur:
        try:
            e_iri, _curie, e_label = _class(cur, for_class)
            f = virtual.parse(formula)
            if not f.refs:
                raise ValueError(
                    "the formula reads no point: name at least one in [square brackets]"
                )
            tid = _load(cur, template)[0] if template else None
            reads = _read(cur, e_iri, f, (point_name or "").strip(), tid)
        except (ValueError, fx.FormulaError) as exc:
            out["problems"].append(str(exc))
            conn.rollback()
            return out
    conn.rollback()
    for r in reads:
        if r.ids:  # by id, so it can be drawn for that equipment (ops.virtual_calc.preview)
            r.place.formula = _on(f, r.ids)
    places = [r.place for r in reads]
    out.update(
        ok=True,
        formula=f.text,
        for_label=e_label,
        places=[dataclasses.asdict(p) for p in places],
        can=sum(p.state in ("will", "has") for p in places),
        cannot=sum(p.state == "cannot" for p in places),
    )
    return out
