"""Points onto equipment and spaces, named from Brick (decisions 2026-11-09).

A controller's points are named however the controller was programmed — ZT,
ZN-T, RmTemp — and the model must not be: "we have to have a standard to
hold to". So a point does not just drop in. Binding it says what it *is*,
picked from Brick's point classes, and the model point is named for that:

    ZN-T   ->   Zone Air Temperature Sensor

- The standard name is the Brick class in words, in full; it is picked,
  never typed.
- Two of the same on one equipment (two mixed-air sensors) take a short
  qualifier the operator types: "1", "2", "North".
- What the controller calls it is kept beside it (the learned point), never
  overwritten.
- Plenum remembers each answer — ZN-T is a Zone Air Temperature Sensor — and
  offers it the next time a controller has a ZN-T. It offers; the operator
  confirms.
- When Brick has no class that fits, the owner adds a name under the Brick
  class it is a kind of. It is kept in the same list, marked as the owner's,
  and exported as a subclass of that parent — Brick's own way to extend.
- A point belongs to an equipment or to a space, never both (migration
  0026): building pressure is the building's, a box's zone temperature is
  the box's.

Like every edit, these are dry runs unless `commit=True`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, NamedTuple

import psycopg

from plenum.ops import totalized as running
from plenum.ops.acquisition import BindResult, _bind_one, object_tag
from plenum.ops.edit import OPERATOR, EditResult, _finish, _log
from plenum.ops.mechanical import INCLUDES, PART, ClassOption, _resolve, part_predicate
from plenum.ops.mechanical import _class as _equipment_class
from plenum.ops.results import Result, Sample
from plenum.ops.units import resolve as _resolve_unit

ALIAS_KIND = "point_class"
OWN_IRI = "urn:plenum:own#"
OWN_PREFIX = "own:"


def _token(device_name: str) -> str:
    """What a remembered name is keyed by: the controller's name, case and
    outer space aside. ZN-T and zn-t are one; ZN-T and ZNT are not."""
    return device_name.strip().lower()


def _point_class(cur: psycopg.Cursor, name: str) -> tuple[str, str, str]:
    """A Brick (or owner-added) point class -> (iri, curie, name in words)."""
    cur.execute("select resolve_brick_class(%s)", (name,))
    iri = cur.fetchone()[0]
    if iri is None:
        raise ValueError(f"unknown point class: {name}")
    cur.execute(
        "select curie, kind, coalesce(label, replace(local_name, '_', ' ')), deprecated "
        "from brick_class where iri = %s",
        (iri,),
    )
    curie, kind, label, deprecated = cur.fetchone()
    if kind != "Point":
        raise ValueError(f"{curie} is a {kind} class, not a Point")
    if deprecated:
        raise ValueError(f"{label} is deprecated in Brick: pick its replacement")
    if curie == "brick:Point":
        raise ValueError("Point says nothing about what it measures: pick what kind of point")
    return iri, curie, label


class Owner(NamedTuple):
    """What a point is on: exactly one of the three is set."""

    equipment_id: str | None = None
    location_id: str | None = None
    collection_id: str | None = None


def _owner(cur: psycopg.Cursor, target: str) -> tuple[Owner, Sample]:
    """An equipment, a space, or a loop or system to put points on.

    A loop or system takes the points that are no single equipment's: the
    duct pressure two fans hold together, a loop's differential pressure."""
    tid, name, curie = _resolve(cur, target, kinds=("equipment", "location", "collection"))
    cur.execute("select kind from entity where id = %s", (tid,))
    kind = cur.fetchone()[0]
    owner = Owner(
        equipment_id=tid if kind == "equipment" else None,
        location_id=tid if kind == "location" else None,
        collection_id=tid if kind == "collection" else None,
    )
    return owner, Sample(tid, name, curie)


def _names_on(cur: psycopg.Cursor, owner: Owner) -> set[str]:
    cur.execute(
        "select lower(e.name) from point p join entity e on e.id = p.id "
        "where p.equipment_id is not distinct from %s and p.location_id is not distinct from %s "
        "and p.collection_id is not distinct from %s",
        tuple(owner),
    )
    return {r[0] for r in cur.fetchall()}


def standard_name(label: str, qualifier: str | None) -> str:
    q = (qualifier or "").strip()
    return f"{label} {q}" if q else label


def _remember(cur: psycopg.Cursor, device_name: str, curie: str) -> None:
    """Keep the answer: the next ZN-T is offered the same name."""
    cur.execute(
        """
        insert into alias (kind, scope, token, canonical, confirmations, last_confirmed_at)
        values (%s, '', %s, %s::jsonb, 1, now())
        on conflict (kind, scope, token) do update set
            canonical = excluded.canonical,
            confirmations = case when alias.canonical = excluded.canonical
                                 then alias.confirmations + 1 else 1 end,
            rejections = case when alias.canonical = excluded.canonical
                              then alias.rejections else 0 end,
            last_confirmed_at = now()
        """,
        (ALIAS_KIND, _token(device_name), json.dumps({"class": curie})),
    )


@dataclass
class PointToName:
    """One learned point about to be bound, and what Plenum would call it."""

    id: str
    device_name: str  # what the controller calls it
    connection: str
    kind: str | None
    unit: str | None
    bound_to: str | None  # already in the model: cannot be bound again
    suggestion: ClassOption | None = None  # remembered from an earlier answer; never a guess
    object: str | None = None  # the object on the device, short: AV1, BI3


@dataclass
class SuggestResult(Result):
    target: Sample | None = None
    points: list[PointToName] = field(default_factory=list)
    taken: list[str] = field(default_factory=list)  # names the target already has


def suggest_point_names(conn: psycopg.Connection, target: str, points: list[str]) -> SuggestResult:
    """For learned points about to go onto `target`: what each is called on
    its controller, and the standard name remembered for that name, if one
    was given before. Nothing is guessed: no memory, no suggestion."""
    result = SuggestResult()
    with conn.cursor() as cur:
        owner, result.target = _owner(cur, target)
        result.taken = sorted(_names_on(cur, owner))
        cur.execute(
            """
            select cp.id::text, cp.name, c.label, cp.kind, cp.unit, pe.name,
                   c.kind, cp.external_id, cp.attributes -> 'modbus'
            from connection_point cp
            join connection c on c.id = cp.connection_id
            left join point p on p.connection_point_id = cp.id
            left join entity pe on pe.id = p.id
            where cp.id::text = any(%s)
            """,
            (points,),
        )
        rows = {r[0]: r for r in cur.fetchall()}
        missing = [p for p in points if p not in rows]
        if missing:
            raise ValueError(f"no learned point with id {missing[0]!r}")
        for pid in points:
            _, name, conn_label, kind, unit, bound, conn_kind, external_id, modbus = rows[pid]
            item = PointToName(pid, name, conn_label, kind, unit, bound)
            item.object = object_tag(conn_kind, external_id, modbus)
            cur.execute(
                "select canonical from alias where kind = %s and scope = '' and token = %s "
                "and confirmations > rejections",
                (ALIAS_KIND, _token(name)),
            )
            row = cur.fetchone()
            if row:
                try:
                    _, curie, label = _point_class(cur, row[0]["class"])
                    item.suggestion = ClassOption(curie, label, None, curie.startswith(OWN_PREFIX))
                except ValueError:
                    pass  # the remembered class is gone or deprecated: no suggestion
            result.points.append(item)
    conn.rollback()
    return result


def bind_points(
    conn: psycopg.Connection,
    target: str,
    points: list[dict[str, Any]],
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> BindResult:
    """Put learned points on an equipment or a space, each named for what it
    is. `points` is a list of {point, brick_class, qualifier?}: `point` the
    learned point's id, `brick_class` a Brick point class (or an owner-added
    one), `qualifier` a short word when the target has two of the same.

    All or nothing: one row that cannot be bound stops the lot, with every
    problem named, so a batch is never half in the model."""
    result = BindResult(action="bind-points")
    if not points:
        result.problems.append("no points given")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            owner, result.target = _owner(cur, target)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        taken = _names_on(cur, owner)
        planned: list[tuple[tuple, str, str, str, str, str]] = []
        for item in points:
            ref = str(item.get("point") or "")
            cur.execute(
                """
                select cp.id::text, cp.external_id, cp.name, cp.kind, cp.unit, cp.writable,
                       c.device_path, a.code, a.label, p.id::text
                from connection_point cp
                join connection c on c.id = cp.connection_id
                join acquisition_node a on a.id = c.node_id
                left join point p on p.connection_point_id = cp.id
                where cp.id::text = %s
                """,
                (ref,),
            )
            row = cur.fetchone()
            if row is None:
                result.problems.append(f"no learned point with id {ref!r}")
                continue
            device_name = row[2]
            if row[9] is not None:
                result.problems.append(f"{device_name} is already in the model: unbind it first")
                continue
            if not item.get("brick_class"):
                result.problems.append(f"{device_name}: say what it is (a Brick point class)")
                continue
            try:
                iri, curie, label = _point_class(cur, str(item["brick_class"]))
            except ValueError as exc:
                result.problems.append(f"{device_name}: {exc}")
                continue
            name = standard_name(label, item.get("qualifier"))
            if name.lower() in taken:
                result.problems.append(
                    f"{device_name}: {result.target.name} already has a {name} — "
                    'add a qualifier to tell them apart ("2", "North")'
                )
                continue
            taken.add(name.lower())
            planned.append((row[:7], row[7], row[8], iri, curie, name))
        if result.problems:
            return _finish(conn, result, commit)
        for cp_row, node_code, node_label, iri, curie, name in planned:
            sample = _bind_one(
                cur,
                cp_row,
                node_code,
                node_label,
                owner.equipment_id,
                owner.location_id,
                name,
                iri,
                collection_id=owner.collection_id,
            )
            result.points.append(sample)
            _log(
                cur,
                sample.id,
                "bind",
                {},
                {"target": result.target.id, "topic": sample.external_id, "was": cp_row[2]},
                by,
                note,
            )
            _remember(cur, cp_row[2], curie)
    return _finish(conn, result, commit)


def add_point_class(
    conn: psycopg.Connection,
    label: str,
    parent: str,
    by: str | None = None,
    commit: bool = False,
    no_unit: bool = False,
) -> EditResult:
    """A point name Brick does not have, added by the owner under the Brick
    class it is a kind of ("Isolation Room Pressure Sensor" under Pressure
    Sensor). Kept with Brick's, marked as the owner's, usable at once.

    `no_unit` (0.45.4): the class has no unit by nature (a "Heating Request"
    count), so its points are never asked for one. A class under one Brick
    says is a count has none either way.

    Refused when Brick already has that name: the standard one is used."""
    result = EditResult(action="add_point_class")
    label = re.sub(r"\s+", " ", label.replace("_", " ")).strip()
    if not label or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .\-/]*", label):
        result.problems.append("give the name in words: letters, digits and spaces")
        return _finish(conn, result, commit)
    local = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_")
    with conn.cursor() as cur:
        try:
            parent_iri, parent_curie, parent_label = _point_class_or_root(cur, parent)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        cur.execute(
            "select curie, coalesce(label, replace(local_name, '_', ' ')) from brick_class "
            "where kind = 'Point' and not deprecated "
            "and lower(coalesce(label, replace(local_name, '_', ' '))) = lower(%s)",
            (label,),
        )
        clash = cur.fetchone()
        if clash:
            whose = "you already added" if clash[0].startswith(OWN_PREFIX) else "Brick already has"
            result.problems.append(f"{whose} {clash[1]} ({clash[0]}): use it")
            return _finish(conn, result, commit)
        iri, curie = OWN_IRI + local, OWN_PREFIX + local
        cur.execute(
            "insert into brick_class (iri, curie, local_name, label, kind, brick_version, "
            "no_unit) values (%s, %s, %s, %s, 'Point', 'owner', %s)",
            (iri, curie, local, label, True if no_unit else None),
        )
        cur.execute(
            "insert into brick_subclass (class_iri, parent_iri) values (%s, %s)",
            (iri, parent_iri),
        )
        result.target = Sample(iri, label, curie)
        result.after = {"class": curie, "name": label, "under": parent_curie, "by": by}
        if no_unit:
            result.after["no_unit"] = True
        result.before = {"under_label": parent_label}
    return _finish(conn, result, commit)


def _point_class_or_root(cur: psycopg.Cursor, name: str) -> tuple[str, str, str]:
    """The parent of an owner-added name: any Brick point class, the root
    included (a point that is no kind of anything Brick names)."""
    cur.execute("select resolve_brick_class(%s)", (name,))
    iri = cur.fetchone()[0]
    if iri is None:
        raise ValueError(f"unknown point class: {name}")
    cur.execute(
        "select curie, kind, coalesce(label, replace(local_name, '_', ' ')) "
        "from brick_class where iri = %s",
        (iri,),
    )
    curie, kind, label = cur.fetchone()
    if kind != "Point":
        raise ValueError(f"{curie} is a {kind} class: a point name goes under a Point class")
    return iri, curie, label


def set_point_location(
    conn: psycopg.Connection,
    point: str,
    located_in: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Where an equipment's point physically is: the room a VAV's zone
    temperature sensor hangs in (Brick: the point isPointOf that room as well). `located_in=None`
    clears it — not known, which is right for most points. The point stays
    the equipment's; a point a space owns is where that space is."""
    result = EditResult(action="set_point_location")
    with conn.cursor() as cur:
        pid, name, curie = _resolve(cur, point, kinds=("point",))
        result.target = Sample(pid, name, curie)
        cur.execute(
            "select p.equipment_id::text, p.located_in::text, l.name, o.name from point p "
            "left join entity l on l.id = p.located_in "
            "left join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id) "
            "where p.id = %s",
            (pid,),
        )
        equipment_id, old_id, old_name, owner = cur.fetchone()
        if equipment_id is None:
            result.problems.append(f"{name} is {owner}'s point: it is where {owner} is")
            return _finish(conn, result, commit)
        new_id = new_name = None
        if located_in is not None:
            new_id, new_name, _ = _resolve(cur, located_in, kinds=("location",))
        if new_id == old_id:
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)
        cur.execute("update point set located_in = %s where id = %s", (new_id, pid))
        result.before, result.after = {"located_in": old_name}, {"located_in": new_name}
        _log(cur, pid, "set_location", result.before, result.after, by, note)
    return _finish(conn, result, commit)


@dataclass
class MoveResult(Result):
    """What move_points did, or would do: one line per point."""

    committed: bool = False
    moved: list[dict[str, Any]] = field(default_factory=list)
    parts_made: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _part_of(cur: psycopg.Cursor, owner_id: str, name: str) -> str | None:
    """An equipment named `name` that is already a part of `owner_id`."""
    cur.execute(
        "select e.id::text from relationship r join entity e on e.id = r.object_id "
        "where r.subject_id = %s and r.predicate in (%s, %s) and e.kind = 'equipment' "
        "and lower(e.name) = lower(%s)",
        (owner_id, PART, INCLUDES, name),
    )
    row = cur.fetchone()
    return row[0] if row else None


def move_points(
    conn: psycopg.Connection,
    moves: list[dict[str, Any]],
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> MoveResult:
    """Hand points to another owner (0.42.0). Each move is
    `{"point": <point id>, "to": <equipment, space, loop or system>}`, or
    `{"point": <point id>, "new_part": {"name": ..., "brick_class": ...}}`
    to give the point to a part of its own equipment, made here when the
    equipment has no part of that name yet.

    Brick says what a valve controls on the valve, not on its command: a
    Valve Position Command on a Reheat Valve that is part of a VAV box is a
    reheat valve's command; the same point on the box says nothing about
    what it opens. This is how a model that skipped the valve gets it.

    The point keeps its id, its name, its binding and its history; only
    whose it is changes (hasPoint moves with it). All or nothing: when one
    move is refused, none is made."""
    result = MoveResult()
    with conn.cursor() as cur:
        made: dict[tuple[str, str], str] = {}
        for i, move in enumerate(moves):
            where = f"move {i + 1}"
            point = move.get("point")
            if not point:
                result.problems.append(f"{where}: no point")
                continue
            try:
                pid, pname, _ = _resolve(cur, str(point), kinds=("point",))
            except ValueError as exc:
                result.problems.append(f"{where}: {exc}")
                continue
            cur.execute(
                "select p.equipment_id::text, p.location_id::text, p.collection_id::text, "
                "o.name, oe.location_id::text from point p "
                "join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id) "
                "left join equipment oe on oe.id = p.equipment_id where p.id = %s",
                (pid,),
            )
            old_eq, old_loc, old_coll, old_name, eq_location = cur.fetchone()
            old_owner = old_eq or old_loc or old_coll
            new_part = move.get("new_part")
            if bool(new_part) == bool(move.get("to")):
                result.problems.append(f"{where} ({pname}): give `to` or `new_part`, one of them")
                continue
            if new_part:
                part_name = str(new_part.get("name") or "").strip()
                if not old_eq:
                    result.problems.append(
                        f"{where} ({pname}): {old_name} is not an equipment, it has no parts"
                    )
                    continue
                if not part_name:
                    result.problems.append(f"{where} ({pname}): the new part has no name")
                    continue
                key = (old_eq, part_name.lower())
                tid = made.get(key) or _part_of(cur, old_eq, part_name)
                if tid is None:
                    try:
                        wanted = str(new_part.get("brick_class") or "")
                        iri, curie, _ = _equipment_class(cur, wanted)
                    except ValueError as exc:
                        result.problems.append(f"{where} ({pname}): {exc}")
                        continue
                    cur.execute(
                        "insert into entity (kind, brick_class, name, origin, name_origin) "
                        "values ('equipment', %s, %s, 'operator', 'operator') returning id::text",
                        (iri, part_name),
                    )
                    tid = cur.fetchone()[0]
                    cur.execute(
                        "insert into equipment (id, location_id) values (%s, %s)",
                        (tid, eq_location),
                    )
                    cur.execute(
                        "insert into relationship (subject_id, predicate, object_id, "
                        "source_system) values (%s, %s, %s, %s)",
                        (old_eq, part_predicate(cur, old_eq), tid, OPERATOR),
                    )
                    after = {"name": part_name, "class": curie, "hasPart": {"from": old_name}}
                    _log(cur, tid, "create", {}, after, by, note)
                    result.parts_made.append(
                        {"id": tid, "name": part_name, "class": curie, "part_of": old_name}
                    )
                made[key] = tid
                owner, target_name = Owner(equipment_id=tid), part_name
            else:
                try:
                    owner, target = _owner(cur, str(move["to"]))
                except ValueError as exc:
                    result.problems.append(f"{where} ({pname}): {exc}")
                    continue
                target_name = target.name
            new_owner = owner.equipment_id or owner.location_id or owner.collection_id
            if new_owner == old_owner:
                result.problems.append(f"{where} ({pname}): it is already {target_name}'s")
                continue
            if pname.lower() in _names_on(cur, owner):
                result.problems.append(
                    f"{where}: {target_name} already has a {pname}: give one of them a qualifier"
                )
                continue
            cur.execute(
                "update point set equipment_id = %s, location_id = %s, collection_id = %s "
                "where id = %s",
                (*owner, pid),
            )
            cur.execute(
                "delete from relationship where predicate = 'hasPoint' and object_id = %s",
                (pid,),
            )
            if owner.equipment_id or owner.location_id:
                cur.execute(
                    "insert into relationship (subject_id, predicate, object_id, source_system) "
                    "values (%s, 'hasPoint', %s, %s) on conflict do nothing",
                    (new_owner, pid, OPERATOR),
                )
            before, after = {"owner": old_name}, {"owner": target_name}
            _log(cur, pid, "move", before, after, by, note)
            result.moved.append({"id": pid, "point": pname, "from": old_name, "to": target_name})
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


def _qualifier(name: str, label: str) -> str:
    """The qualifier in a standard name: what follows the class in words."""
    if name.lower() == label.lower():
        return ""
    if name.lower().startswith(label.lower() + " "):
        return name[len(label) :].strip()
    return ""


def set_point(
    conn: psycopg.Connection,
    point: str,
    brick_class: str | None = None,
    qualifier: str | None = None,
    unit: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    no_unit: bool | None = None,
    totalized: bool | str | None = None,
) -> EditResult:
    """Change what a model point already has: what it is, its qualifier, its
    unit, whether it is a running total. Only what is given changes.

    - `brick_class`: a Brick point class (or an owner-added one). The point
      is renamed for it, keeping its qualifier, and the answer is remembered
      for the device name, as when it was first named.
    - `qualifier`: the word that tells two of the same apart; "" removes it.
    - `unit`: one from the units list, by symbol or any spelling Plenum
      knows. It is then the operator's and a later learn leaves it alone;
      "" gives it back to the device (the unit the device reports).

    - `no_unit` (0.45.4): True says the point rightly has no unit (a request
      count), so it is not listed as missing one; False asks again. Refused
      while the point has a unit. Giving it a unit clears it. It changes
      nothing that is published, so the point is not held.
    - `totalized` (0.49.1): True says a number point is a running total, like
      a meter's dial; False says each sample stands by itself; "default"
      takes that back, and its class and source decide (`ops.totalized`),
      or leave it unknown (None). It is published at the next publish and
      does not hold the point: no sample is changed.

    The unit is a label. Nothing here changes a value: relabelling °C as °F
    does not convert the number."""
    result = EditResult(action="set_point")
    with conn.cursor() as cur:
        pid, name, curie = _resolve(cur, point, kinds=("point",))
        result.target = Sample(pid, name, curie)
        cur.execute(
            """
            select coalesce(b.label, replace(b.local_name, '_', ' ')), p.equipment_id::text,
                   p.location_id::text, p.collection_id::text, p.unit, p.unit_origin, cp.name,
                   cp.unit, o.name, p.no_unit
            from point p
            join entity e on e.id = p.id
            join brick_class b on b.iri = e.brick_class
            left join connection_point cp on cp.id = p.connection_point_id
            left join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id)
            where p.id = %s
            """,
            (pid,),
        )
        (
            label,
            equipment_id,
            location_id,
            collection_id,
            old_unit,
            unit_origin,
            device_name,
            device_unit,
            owner,
            old_no_unit,
        ) = cur.fetchone()
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}

        new_iri, new_curie, new_label = None, curie, label
        if brick_class is not None:
            try:
                new_iri, new_curie, new_label = _point_class(cur, brick_class)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
        new_q = _qualifier(name, label) if qualifier is None else qualifier.strip()
        new_name = standard_name(new_label, new_q)
        renamed = brick_class is not None or qualifier is not None
        if renamed and new_name != name:
            taken = _names_on(cur, Owner(equipment_id, location_id, collection_id))
            if new_name.lower() in taken - {name.lower()}:
                result.problems.append(
                    f"{owner} already has a {new_name} — "
                    'add a qualifier to tell them apart ("2", "North")'
                )
                return _finish(conn, result, commit)
            before["name"], after["name"] = name, new_name
        if new_curie != curie:
            before["class"], after["class"] = curie, new_curie

        new_unit, new_origin = old_unit, unit_origin
        if unit is not None:
            if unit.strip() == "":
                new_unit, new_origin = device_unit, "source"
            else:
                new_unit, _ = _resolve_unit(cur, unit)
                new_origin = "operator"
                if new_unit is None:
                    result.problems.append(
                        f"{unit.strip()!r} is not in the units list: pick one from it"
                    )
                    return _finish(conn, result, commit)
            if (new_unit, new_origin) != (old_unit, unit_origin):
                before["unit"], after["unit"] = old_unit, new_unit
                if new_origin != unit_origin:
                    after["unit_from"] = "the device" if new_origin == "source" else "the operator"

        new_no_unit = old_no_unit
        if no_unit is not None:
            if no_unit and new_unit:
                result.problems.append(
                    f"{name} has a unit ({new_unit}): a point with a unit is not asked for one"
                )
                return _finish(conn, result, commit)
            new_no_unit = bool(no_unit)
        elif new_unit:
            new_no_unit = False  # a unit answers the question
        if new_no_unit != old_no_unit:
            before["no_unit"], after["no_unit"] = old_no_unit, new_no_unit

        new_mark = None
        if totalized is not None:
            try:
                new_mark = running.parse(totalized)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
            had = running.of(cur, pid)
            if new_mark is not None and had.kind != "number":
                result.problems.append(
                    f"{name} is not a number point: only a number can be a running total"
                )
                return _finish(conn, result, commit)
            if new_mark != had.mark:
                metered = running.metered_classes(cur)
                before["totalized"] = had.value(metered)
                after["totalized"] = had._replace(mark=new_mark).value(metered, new_iri)
                after["totalized_from"] = "default" if new_mark is None else "point"

        if not after:
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)
        if "name" in after or "class" in after:
            cur.execute(
                "update entity set name = %s, brick_class = coalesce(%s, brick_class), "
                "name_origin = 'operator' where id = %s",
                (new_name, new_iri, pid),
            )
            what = {k: v for k, v in after.items() if k in ("name", "class")}
            was = {k: v for k, v in before.items() if k in ("name", "class")}
            _log(cur, pid, "set_class" if "class" in after else "rename", was, what, by, note)
            if "class" in after and device_name:
                _remember(cur, device_name, new_curie)
        if "unit" in after or "no_unit" in after:
            cur.execute(
                "update point set unit = %s, unit_origin = %s, no_unit = %s where id = %s",
                (new_unit, new_origin, new_no_unit, pid),
            )
            _log(
                cur,
                pid,
                "set_unit",
                {k: v for k, v in before.items() if k in ("unit", "no_unit")},
                {k: v for k, v in after.items() if k.startswith("unit") or k == "no_unit"},
                by,
                note,
            )
        if "totalized" in after:
            cur.execute("update point set totalized = %s where id = %s", (new_mark, pid))
            _log(
                cur,
                pid,
                "set_totalized",
                {"totalized": before["totalized"]},
                {k: v for k, v in after.items() if k.startswith("totalized")},
                by,
                note,
            )
        result.before, result.after = before, after
        result.target = Sample(pid, new_name, new_curie)
    return _finish(conn, result, commit)
