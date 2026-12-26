"""The utilities area of a publish: meters, what they measure, and how a
building's total is formed.

A building's utilities area is every meter that is in the building or
measures it or anything in it, with the meters above those (so a submeter's
parent is always there), and the equipment only a meter knows (an MRI, a
transformer) that is in the building. A meter that measures three buildings
is in all three publishes; the store keeps it once.

A meter that is in no building and measures nothing in one belongs to no
publish: it is counted and named, never guessed into one.

`building_total` is not kept per building. It is worked out from the
published meters and what they measure each time the store is loaded, so it
always agrees with the `meter` and `meter_measures` rows beside it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops import publish_mechanical as pm
from plenum.ops import service
from plenum.ops.mechanical import HISTORIAN, _kinds
from plenum.ops.utilities import (
    _METERS,
    BUILDING_METER,
    VIRTUAL,
    _utility,
    _utility_classes,
    counted,
    in_place_of,
)

# Brick names the meter (Electrical Meter, Gas Meter); a reader asks about
# the utility. The two Brick names that are not the utility's own word:
_UTILITY_WORDS = {"electrical": "electricity", "gas": "natural gas"}


@dataclass
class _Meter:
    id: str
    name: str
    curie: str
    label: str
    iri: str
    place: str | None
    utility: str | None = None
    building: str | None = None
    parent: str | None = None
    measures: list[str] = field(default_factory=list)
    virtual: bool = False
    generation: bool = False
    building_meter: bool = False


@dataclass
class _Measured:
    id: str
    name: str
    kind: str  # building | floor | room | zone | site | equipment | loop | system
    building: str | None


@dataclass
class Model:
    scopes: dict[str, core._Scope]
    counts: dict[str, int]  # by building: meters and metered-only equipment
    unplaced: dict[str, list[str]]  # meters, metered equipment: in no building's publish


def load(cur: psycopg.Cursor, building_ids: list[str]) -> Model:
    """Every meter, sorted into the buildings it belongs to; rows for those asked."""
    places = pm._places(cur)
    cur.execute(
        f"""
        select e.id::text, e.name, b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')),
               e.brick_class, q.location_id::text, q.generation
        from equipment q join entity e on e.id = q.id
        join brick_class b on b.iri = e.brick_class
        where e.brick_class in ({_METERS}) and e.origin <> 'operator-removed'
        order by e.name, e.id
        """  # noqa: S608 - a constant
    )
    meters = {r[0]: _Meter(*r[:-1], generation=r[-1]) for r in cur.fetchall()}
    kinds = _kinds(cur, {m.curie for m in meters.values()})
    known = _utility_classes(cur)
    for m in meters.values():
        label = _utility(kinds.get(m.curie, set()), known)[1].lower()
        m.utility = None if label == "other" else _UTILITY_WORDS.get(label, label)
        m.building_meter = BUILDING_METER in kinds.get(m.curie, set())
        m.building = places[m.place].building if m.place in places else None
    cur.execute(
        "select entity_id::text from attribute_current where key = %s and value = 'true'::jsonb",
        (VIRTUAL,),
    )
    for (mid,) in cur.fetchall():
        if mid in meters:
            meters[mid].virtual = True

    # equipment only a meter knows, and everything else a meter can measure
    cur.execute(
        f"""
        select e.id::text, e.name, e.kind, b.curie,
               coalesce(b.label, replace(b.local_name, '_', ' ')), e.brick_class,
               coalesce(q.location_id, c.location_id)::text, coalesce(q.metered_only, false),
               e.brick_class in ({pm._LOOPS})
        from entity e join brick_class b on b.iri = e.brick_class
        left join equipment q on q.id = e.id
        left join collection c on c.id = e.id
        where e.kind in ('equipment', 'collection') and e.origin <> 'operator-removed'
        """  # noqa: S608 - a constant
    )
    things: dict[str, _Measured] = {}
    custom: dict[str, pm._Thing] = {}
    for eid, name, kind, curie, label, iri, place, metered_only, is_loop in cur.fetchall():
        building = places[place].building if place in places else None
        what = "equipment" if kind == "equipment" else ("loop" if is_loop else "system")
        things[eid] = _Measured(eid, name, what, building)
        if metered_only:
            custom[eid] = pm._Thing(eid, name, curie, label, iri, place, building)
    for p in places.values():
        things[p.id] = _Measured(p.id, p.name, p.kind, p.building)

    cur.execute(
        "select predicate, subject_id::text, object_id::text from relationship "
        "where predicate = any(%s) order by 1, 2, 3",
        (["hasSubMeter", "meters"],),
    )
    for predicate, s, o in cur.fetchall():
        if s not in meters:
            continue
        if predicate == "hasSubMeter":
            if o in meters:
                meters[o].parent = s
        elif o in things and o not in meters:
            meters[s].measures.append(o)

    def above(m: _Meter) -> list[_Meter]:
        out, seen = [], {m.id}
        while m.parent and m.parent not in seen:
            m = meters[m.parent]
            seen.add(m.id)
            out.append(m)
        return out

    members: dict[str, dict[str, None]] = {}  # building -> its meters, in name order
    for m in meters.values():
        touches = {m.building} | {things[t].building for t in m.measures}
        for b in sorted(x for x in touches if x):
            for one in (m, *above(m)):
                members.setdefault(b, {})[one.id] = None
    placed = {mid for ids in members.values() for mid in ids}
    measured_by: dict[str, set[str]] = {}
    for m in meters.values():
        for t in m.measures:
            measured_by.setdefault(t, set()).add(m.id)
    mine: dict[str, list[pm._Thing]] = {}
    for c in custom.values():
        if c.building:
            mine.setdefault(c.building, []).append(c)
        else:  # in no building: with the building of a meter that measures it
            for b, ids in members.items():
                if measured_by.get(c.id, set()) & set(ids):
                    mine.setdefault(b, []).append(c)
    in_a_publish = {c.id for cs in mine.values() for c in cs}

    model = Model(
        scopes={},
        counts={b: len(members.get(b, ())) + len(mine.get(b, ())) for b in {*members, *mine}},
        unplaced={
            k: v
            for k, v in (
                ("meters", [m.name for m in meters.values() if m.id not in placed]),
                (
                    "metered equipment",
                    [c.name for c in custom.values() if c.id not in in_a_publish],
                ),
            )
            if v
        },
    )
    asked = [b for b in building_ids if b in places]
    if not asked:
        return model

    in_rows = {mid for b in asked for mid in members.get(b, ())}
    in_rows |= {meters[mid].parent for mid in in_rows if meters[mid].parent}
    touched = set(asked) | {c.id for b in asked for c in mine.get(b, ())} | in_rows
    for mid in in_rows:
        m = meters[mid]
        touched |= {x for x in (m.place, m.building) if x}
        touched |= {things[t].building for t in m.measures if things[t].building}
    for b in asked:
        for c in mine.get(b, ()):
            touched |= {x for x in (c.place, places[c.place].floor if c.place else None) if x}
    details = core._details(cur, sorted(touched))
    labels = core._labels(cur)
    statuses = service.status_of(cur)  # in service or not (0.45.0)

    def code(place: str | None) -> str | None:
        return details[place].code if place in details else None

    def name(node: str) -> str:
        return meters[node].name if node in meters else things[node].name

    def where(node: str) -> str | None:
        return meters[node].building if node in meters else things[node].building

    used: list[set[str]] = []
    for b in asked:
        scope = model.scopes[b] = core._Scope(area="utilities")
        scope.building = (b, code(b), places[b].name)
        used.append(set())

        def link(s: str, predicate: str, o: str, scope: core._Scope = scope) -> None:
            sb, ob = where(s), where(o)
            scope.add(
                "relationship",
                {
                    "subject_id": s,
                    "subject_name": name(s),
                    "predicate": predicate,
                    "object_id": o,
                    "object_name": name(o),
                    "subject_building_id": sb,
                    "subject_building_code": code(sb),
                    "object_building_id": ob,
                    "object_building_code": code(ob),
                },
            )

        def entity(t: Any, kind: str, scope: core._Scope = scope) -> None:
            scope.add(
                "entity",
                {
                    "entity_id": t.id,
                    "entity_name": t.name,
                    "kind": kind,
                    "class_id": t.curie,
                    "class_label": t.label,
                    "building_id": t.building,
                    "building_code": code(t.building),
                    "area": "utilities",
                },
            )
            scope.items += 1

        for mid in members.get(b, ()):
            m = meters[mid]
            used[-1].add(m.iri)
            d = details[m.id]

            def ident(system: str, d: core._Detail = d) -> str | None:
                return next((v for s, v, _ in d.ids if s == system), None)

            parent = meters[m.parent] if m.parent else None
            scope.add(
                "meter",
                {
                    "meter_id": m.id,
                    "meter_name": m.name,
                    "class_id": m.curie,
                    "class_label": m.label,
                    "utility": m.utility,
                    "building_id": m.building,
                    "building_code": code(m.building),
                    "building_name": places[m.building].name if m.building else None,
                    "owner_meter_id": ident("meter-id"),
                    "account_number": ident("utility-account"),
                    "parent_meter_id": parent.id if parent else None,
                    "parent_meter_name": parent.name if parent else None,
                    "is_virtual": m.virtual,
                    "is_generation": m.generation,
                    "is_building_meter": m.building_meter,
                    **service.store_columns(statuses, m.id),
                    "historian_id": ident(HISTORIAN),
                    "unit": None,
                },
            )
            entity(m, "meter")
            core._attribute_rows(scope, m.id, m.name, d, {VIRTUAL}, labels)
            core._lookup_rows(scope, m.id, "meter", m.name, d, m.building, code(m.building))
            if m.place:
                link(m.id, "hasLocation", m.place)
            if parent:
                link(parent.id, "hasSubMeter", m.id)
            for t in m.measures:
                thing = things[t]
                scope.add(
                    "meter_measures",
                    {
                        "meter_id": m.id,
                        "meter_name": m.name,
                        "utility": m.utility,
                        "measured_id": t,
                        "measured_name": thing.name,
                        "measured_kind": thing.kind,
                        "building_id": thing.building,
                        "building_code": code(thing.building),
                        "share": None,
                    },
                )
                link(m.id, "meters", t)
        for c in mine.get(b, ()):
            used[-1].add(c.iri)
            d = details[c.id]
            at = places.get(c.place) if c.place else None
            room = at.id if at is not None and at.kind == "room" else None
            scope.add(
                "equipment",
                {
                    "equipment_id": c.id,
                    "equipment_name": c.name,
                    "class_id": c.curie,
                    "class_label": c.label,
                    "building_id": b,
                    "building_code": code(b),
                    "building_name": places[b].name,
                    "floor_id": at.floor if at else None,
                    "floor_code": code(at.floor) if at else None,
                    "room_id": room,
                    "room_code": code(room),
                    "zone_id": None,
                    "zone_name": None,
                    "zone_role": None,
                    "part_of_id": None,
                    "part_of_name": None,
                    "historian_id": next((v for s, v, _ in d.ids if s == HISTORIAN), None),
                    **service.store_columns(statuses, c.id),
                },
            )
            c.building = b
            entity(c, "equipment")
            core._attribute_rows(scope, c.id, c.name, d, set(), labels)
            core._lookup_rows(scope, c.id, "equipment", c.name, d, b, code(b))
            if c.place:
                link(c.id, "hasLocation", c.place)
    core._class_rows(cur, [model.scopes[b] for b in asked], used)
    return model


def added(conn: psycopg.Connection) -> list[str]:
    """Each building total that is several meters added together, in words:
    "Building A, Electrical: EM-1 + EM-2". Right for two services; double
    for a utility company's meter and the owner's own on one line."""
    from plenum.ops.utilities import utilities

    return [
        f"{t.building.name}, {t.utility_label}: {' + '.join(c.name for c in t.counted)}"
        for t in utilities(conn).totals
        if len(t.counted) > 1
    ]


def _formed(
    meters: list[dict[str, Any]],
    measures: list[dict[str, Any]],
    published: dict[str, tuple[str | None, str | None, int]],
) -> tuple[dict[str, dict[str, Any]], list[tuple[str, str | None, set[str], set[str], set[str]]]]:
    """For each building whose utilities area is published and each utility
    there: the meters that measure the building whole, the ones that measure
    a part of it, and the ones read for its total (`utilities.counted`)."""
    by_id = {m["meter_id"]: m for m in meters}
    parent = {mid: m["parent_meter_id"] for mid, m in by_id.items()}
    # a row published before 0.14.3 has no is_building_meter: read as not one
    typed = {mid for mid, m in by_id.items() if m.get("is_building_meter")}
    virtual = {mid for mid, m in by_id.items() if m.get("is_virtual")}
    of: dict[str, list[dict[str, Any]]] = {}
    for row in measures:
        if row["meter_id"] in by_id:
            of.setdefault(row["meter_id"], []).append(row)
    out = []
    for b in published:
        whole: dict[str | None, set[str]] = {}  # utility -> meters measuring the building
        parts: dict[str | None, set[str]] = {}  # ... measuring something in it
        there: set[str | None] = set()
        for mid, m in by_id.items():
            u = m["utility"]
            if m["building_id"] == b:
                there.add(u)
            for row in of.get(mid, ()):
                if row["measured_id"] == b:
                    whole.setdefault(u, set()).add(mid)
                elif row["building_id"] == b:
                    parts.setdefault(u, set()).add(mid)
        for u in sorted(there | set(whole) | set(parts), key=lambda x: x or ""):
            if u in whole:
                tops = set(counted(whole[u], typed, parent, virtual))
            else:  # parts of the building: the top ones, whatever their type
                tops = set(counted(parts.get(u, set()), set(), parent, virtual))
            out.append((b, u, whole.get(u, set()), parts.get(u, set()), tops))
    return by_id, out


def totals(
    meters: list[dict[str, Any]],
    measures: list[dict[str, Any]],
    published: dict[str, tuple[str | None, str | None, int]],
) -> list[dict[str, Any]]:
    """`building_total`, for each building whose utilities area is published
    (`published`: building -> code, name, publish), from the meters and what
    they measure as the store holds them."""
    by_id, formed = _formed(meters, measures, published)
    elsewhere_of: dict[str, set[str]] = {}
    for row in measures:
        if row["measured_kind"] == "building":
            elsewhere_of.setdefault(row["meter_id"], set()).add(row["measured_id"])
    order = {b: i for i, b in enumerate(sorted(published, key=lambda b: str(published[b][1])))}
    rows: list[dict[str, Any]] = []
    for b, u, whole, _parts, tops in sorted(formed, key=lambda f: (order[f[0]], f[1] or "")):
        code, bname, publish_no = published[b]
        base = {
            "building_id": b,
            "building_code": code,
            "building_name": bname,
            "utility": u,
            "share": None,
            "publish_no": publish_no,
        }
        if not tops:
            rows.append(base | {"status": "none", "meter_id": None, "meter_name": None})
            continue
        status = "partial"
        if whole:
            shared = any(elsewhere_of.get(m, set()) - {b} for m in tops)
            status = "shared" if shared else "total"
        for m in sorted(tops, key=lambda m: (by_id[m]["meter_name"], m)):
            rows.append(
                base | {"status": status, "meter_id": m, "meter_name": by_id[m]["meter_name"]}
            )
    return rows


def not_counted(
    meters: list[dict[str, Any]],
    measures: list[dict[str, Any]],
    published: dict[str, tuple[str | None, str | None, int]],
) -> dict[tuple[str, str], tuple[str | None, str | None]]:
    """(meter, building) -> the meter read for that building's total in its
    place (id, name; both None when no one meter is), for every meter that
    measures a published building whole and is left out of its total. What
    `meter_measures.total_meter_id` is filled from, worked out with
    `building_total` so the two never disagree."""
    by_id, formed = _formed(meters, measures, published)
    parent = {mid: m["parent_meter_id"] for mid, m in by_id.items()}
    out: dict[tuple[str, str], tuple[str | None, str | None]] = {}
    for b, _u, whole, _parts, tops in formed:
        ordered = sorted(tops, key=lambda m: (by_id[m]["meter_name"], m))
        for mid in whole - tops:
            top = in_place_of(mid, ordered, parent)
            out[(mid, b)] = (top, by_id[top]["meter_name"] if top else None)
    return out
