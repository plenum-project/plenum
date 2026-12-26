"""Utilities: meters, what is under them and what they measure
(decisions 2026-11-10).

A meter is equipment whose Brick class is a Meter — electrical, gas, water,
chilled water, hot water, thermal power, and whatever an owner adds (steam).
It is made, renamed, placed and removed like any equipment. What is its own:

- `hasSubMeter`  a meter and the meters under it. A meter is under one meter
                 at most, and never under itself, however far down.
- `meters`       what a meter measures: a building, a space, an equipment
                 that is not a meter (a chiller plant's own meter), or a loop
                 or system (a makeup water meter measures the loop). Brick: a
                 meter measures an Equipment, a Location or a Collection. Many
                 to many: one meter measures two buildings, a building has an
                 electrical and a gas meter.
- custom         what a meter measures that Mechanical does not build:
                 an MRI, a transformer, a breaker panel. Equipment, marked
                 `metered_only`, made here and listed here — measured or not.
- a meter ID and a utility account: the owner's number for the meter and the
  utility's account for it. Identifiers. A meter ID is on one meter only;
  several meters may share one account (0.13.3).
- virtual: Brick's isVirtualMeter, a meter calculated from others. The mark
  only — how it is calculated is designed with points.
- generation (0.49.1): the meter measures something the site produces (solar),
  not something it uses. The mark only: totals are formed as before.

Nothing here is arithmetic. A main meter with two submeters says how they are
wired, not how a reading is shared out.

Like every edit, these are dry runs unless `commit=True`.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

import psycopg

from plenum.brick.load import STARTER_CLASSES
from plenum.ops.edit import OPERATOR, EditResult, _finish, _log
from plenum.ops.mechanical import (
    _ANY,
    _EQ,
    HISTORIAN,
    Ref,
    _buildings,
    _kinds,
    _reaches,
    _ref,
    _resolve,
)
from plenum.ops.points import OWN_IRI, OWN_PREFIX
from plenum.ops.results import Result, Sample

LINKS = ("hasSubMeter", "meters")
ID_SYSTEMS = {
    "meter-id": "meter ID",
    "utility-account": "utility account",
    HISTORIAN: "historian ID",
}
_METER_ONLY = ("meter-id", "utility-account")  # the historian ID is any equipment's
_SHARED = ("utility-account",)  # several meters may carry one value (0040)
VIRTUAL = "virtual_meter"

# The utility a meter is for, from its Brick class and that class's parents —
# never its name. The finer of two wins: a Chilled Water Meter is a Water
# Meter in Brick, and is listed as chilled water.
_FINER = ("Chilled_Water_Meter", "Hot_Water_Meter")
_NOT_A_UTILITY = {"Building_Meter"}  # says where a meter sits, not what it measures
# Brick's Building Meter: the meter for a whole building. Typing a meter as
# one (Building Electrical Meter, Building Water Meter) is how a person says
# which meter a building's total is read from.
BUILDING_METER = "Building_Meter"


def counted(
    whole: set[str],
    building_meters: set[str],
    parent: dict[str, str | None],
    virtual: set[str] | frozenset[str] = frozenset(),
) -> list[str]:
    """Of the meters of one utility that all measure one thing whole, the
    ones its total is read from. The rule, in one place, for the screen and
    the publish:

    - where any of them is typed as a building meter, those and no others:
      a person chose them, wherever they sit on the line;
    - otherwise all of them;
    - less a virtual meter that has another of the set under it (0.18.5): a
      virtual meter is a sum of the meters under it, so the ones under it
      that measure this thing say the same and say it more closely. A campus
      total over a meter for two buildings and a meter for a third is not
      what either of the two is read from;
    - less any that is under another of what is left, whose reading already
      holds it.

    More than one left means they are added together."""
    pool = (whole & building_meters) or set(whole)

    def above(mid: str) -> set[str]:
        out: set[str] = set()
        up = parent.get(mid)
        while up and up != mid and up not in out:
            out.add(up)
            up = parent.get(up)
        return out

    lines = {m: above(m) for m in pool}
    if not (whole & building_meters):
        held = {v for v in pool & set(virtual) if any(v in lines[m] for m in pool)}
        pool = pool - held
    return sorted(m for m in pool if not (lines[m] & pool))


def in_place_of(mid: str, tops: list[str], parent: dict[str, str | None]) -> str | None:
    """For a meter that measures the same thing as `tops` and is not one of
    them: the counted meter read in its place. The one on its own line
    (above or below it) when there is exactly one, else the only one, else
    none: with two added meters and no line to either, it is neither's."""

    def line(a: str) -> set[str]:
        out, up = set(), parent.get(a)
        while up and up not in out:
            out.add(up)
            up = parent.get(up)
        return out

    near = [t for t in tops if t in line(mid) or mid in line(t)]
    if len(near) == 1:
        return near[0]
    return tops[0] if len(tops) == 1 else None


_METERS = """
    with recursive mt as (
        select iri from brick_class where curie = 'brick:Meter'
        union
        select s.class_iri from brick_subclass s join mt on s.parent_iri = mt.iri
    )
    select iri from mt
"""


@dataclass
class Meter:
    id: str
    name: str
    curie: str
    label: str
    utility: str  # the utility-level class, by local name: "Electrical_Meter"; "" unknown
    utility_label: str  # "Electrical", "Steam"; "Other" when the class does not say
    located_in: Ref | None = None
    building: Ref | None = None
    submeter_of: Ref | None = None
    submeters: list[Ref] = field(default_factory=list)
    meters: list[Ref] = field(default_factory=list)  # buildings, spaces, equipment it measures
    virtual: bool = False
    generation: bool = False  # measures what the site produces, not what it uses (0.49.1)
    building_meter: bool = False  # typed as Brick's Building Meter: read for the total
    meter_id: str | None = None
    account: str | None = None
    account_shared_with: list[Ref] = field(default_factory=list)  # other meters on it
    historian_id: str | None = None
    points: int = 0
    aliases: list[str] = field(default_factory=list)  # the other names it goes by


@dataclass
class Custom:
    """What only a meter knows: equipment made in Utilities."""

    id: str
    name: str
    curie: str
    label: str
    located_in: Ref | None = None
    building: Ref | None = None
    historian_id: str | None = None
    metered_by: list[Ref] = field(default_factory=list)  # none: not measured yet
    aliases: list[str] = field(default_factory=list)  # the other names it goes by


@dataclass
class Utility:
    key: str
    label: str
    meters: int


@dataclass
class Total:
    """How one building's total for one utility stands, as it would be published."""

    building: Ref
    utility: str
    utility_label: str
    status: str  # total | shared (a counted meter also measures another building)
    counted: list[Ref] = field(default_factory=list)  # read for the total; added if several
    not_counted: list[Ref] = field(default_factory=list)  # measure the building too; left out
    note: str | None = None  # said to the person building it; none when there is one meter


@dataclass
class UtilitiesResult(Result):
    scope: Ref | None = None
    meters: list[Meter] = field(default_factory=list)
    utilities: list[Utility] = field(default_factory=list)  # the ones in use, by label
    # what the meters shown measure: each once, to draw as a box
    measured: list[Ref] = field(default_factory=list)
    # every custom item in scope, measured or not (the ones not measured are
    # nowhere on the picture, so they are listed)
    custom: list[Custom] = field(default_factory=list)
    # each building's total per utility, worked out as the publish works it out
    totals: list[Total] = field(default_factory=list)


def _utility_classes(cur: psycopg.Cursor) -> dict[str, str]:
    """The classes that say which utility: what sits directly under Meter
    (Brick's, and an owner's own), plus the finer water kinds. local name ->
    label without the word Meter."""
    cur.execute(
        """
        select c.local_name, coalesce(c.label, replace(c.local_name, '_', ' '))
        from brick_class c
        where not c.deprecated and (
            c.local_name = any(%s)
            or exists (select 1 from brick_subclass s join brick_class p on p.iri = s.parent_iri
                       where s.class_iri = c.iri and p.curie = 'brick:Meter'))
        """,
        (list(_FINER),),
    )
    out = {}
    for local, label in cur.fetchall():
        if local not in _NOT_A_UTILITY:
            out[local] = re.sub(r"\s*\bMeter\b\s*", " ", label).strip() or label
    return out


def _utility(kinds: set[str], known: dict[str, str]) -> tuple[str, str]:
    for finer in _FINER:
        if finer in kinds and finer in known:
            return finer, known[finer]
    found = sorted(kinds & set(known))
    return (found[0], known[found[0]]) if found else ("", "Other")


def _is_meter(cur: psycopg.Cursor, entity_id: str) -> bool:
    cur.execute(
        f"select 1 from entity where id = %s and brick_class in ({_METERS})",  # noqa: S608
        (entity_id,),
    )
    return cur.fetchone() is not None


def utilities(conn: psycopg.Connection, under: str | None = None) -> UtilitiesResult:
    """Every meter with what it is under, what is under it and what it
    measures. `under` (a building, say) narrows it to the meters located
    there or measuring something there, plus the meters above and below
    those, so a chain is never shown cut off."""
    result = UtilitiesResult()
    with conn.cursor() as cur:
        cur.execute(
            f"""
            select e.id::text, e.name, b.curie, coalesce(b.label, b.local_name),
                   q.location_id::text, le.name, lb.curie, coalesce(lb.label, lb.local_name),
                   (select count(*) from point p where p.equipment_id = e.id), q.generation
            from equipment q
            join entity e on e.id = q.id
            join brick_class b on b.iri = e.brick_class
            left join entity le on le.id = q.location_id
            left join brick_class lb on lb.iri = le.brick_class
            where e.brick_class in ({_METERS})
            order by e.name
            """  # noqa: S608
        )
        by_id: dict[str, Meter] = {}
        rows = cur.fetchall()
        kinds = _kinds(cur, {r[2] for r in rows})
        known = _utility_classes(cur)
        for mid, name, curie, label, loc, lname, lcurie, llabel, points, gen in rows:
            key, ulabel = _utility(kinds.get(curie, set()), known)
            m = Meter(mid, name, curie, label, key, ulabel, points=points, generation=gen)
            m.building_meter = BUILDING_METER in kinds.get(curie, set())
            if loc:
                m.located_in = Ref(loc, lname, lcurie, "location", llabel)
            by_id[mid] = m
        buildings = _buildings(cur, {m.located_in.id for m in by_id.values() if m.located_in})
        for m in by_id.values():
            if m.located_in:
                m.building = buildings.get(m.located_in.id)

        cur.execute(
            """
            select r.subject_id::text, r.predicate, e.id::text, e.name, b.curie, e.kind,
                   coalesce(b.label, b.local_name)
            from relationship r
            join entity e on e.id = r.object_id
            join brick_class b on b.iri = e.brick_class
            where r.predicate = any(%s) and e.origin <> 'operator-removed'
            order by e.name
            """,
            (list(LINKS),),
        )
        measured: dict[str, Ref] = {}
        for sid, predicate, oid, oname, ocurie, okind, olabel in cur.fetchall():
            m = by_id.get(sid)
            if m is None:
                continue
            ref = Ref(oid, oname, ocurie, okind, olabel)
            if predicate == "meters":
                m.meters.append(ref)
                measured[oid] = ref
            elif oid in by_id:
                m.submeters.append(ref)
                by_id[oid].submeter_of = Ref(m.id, m.name, m.curie, "equipment", m.label)

        cur.execute(
            "select entity_id::text, source_system, external_id from identifier "
            "where source_system = any(%s)",
            (list(ID_SYSTEMS),),
        )
        for eid, system, value in cur.fetchall():
            if eid in by_id:
                if system == "meter-id":
                    by_id[eid].meter_id = value
                elif system == HISTORIAN:
                    by_id[eid].historian_id = value
                else:
                    by_id[eid].account = value
        # one account may cover several meters: each says which others are on it
        on_account: dict[str, list[Meter]] = {}
        for m in by_id.values():
            if m.account:
                on_account.setdefault(m.account, []).append(m)
        for sharing in on_account.values():
            for m in sharing:
                m.account_shared_with = [
                    Ref(o.id, o.name, o.curie, "equipment", o.label) for o in sharing if o is not m
                ]
        cur.execute(
            "select entity_id::text, value from attribute_current where key = %s", (VIRTUAL,)
        )
        for eid, value in cur.fetchall():
            if eid in by_id:
                by_id[eid].virtual = value is True

        cur.execute(
            """
            select e.id::text, e.name, b.curie, coalesce(b.label, b.local_name),
                   q.location_id::text, le.name, lb.curie, coalesce(lb.label, lb.local_name),
                   (select i.external_id from identifier i
                    where i.entity_id = e.id and i.source_system = %s)
            from equipment q
            join entity e on e.id = q.id
            join brick_class b on b.iri = e.brick_class
            left join entity le on le.id = q.location_id
            left join brick_class lb on lb.iri = le.brick_class
            where q.metered_only and e.origin <> 'operator-removed'
            order by e.name
            """,
            (HISTORIAN,),
        )
        custom: dict[str, Custom] = {}
        for cid, name, curie, label, loc, lname, lcurie, llabel, hist in cur.fetchall():
            c = Custom(cid, name, curie, label, historian_id=hist)
            if loc:
                c.located_in = Ref(loc, lname, lcurie, "location", llabel)
            custom[cid] = c
        cur.execute(
            "select a.entity_id::text, a.name from alt_name a "
            "join equipment q on q.id = a.entity_id order by a.created_at, a.name"
        )
        for eid, other in cur.fetchall():
            if eid in by_id:
                by_id[eid].aliases.append(other)
            elif eid in custom:
                custom[eid].aliases.append(other)
        placed = _buildings(cur, {c.located_in.id for c in custom.values() if c.located_in})
        for c in custom.values():
            if c.located_in:
                c.building = placed.get(c.located_in.id, c.located_in)
        for m in by_id.values():
            for t in m.meters:
                if t.id in custom:
                    custom[t.id].metered_by.append(Ref(m.id, m.name, m.curie, "equipment", m.label))

        keep = set(by_id)
        keep_custom = set(custom)
        if under is not None:
            sid = _resolve(cur, under)[0]
            result.scope = _ref(cur, sid)
            cur.execute(
                "select location_id::text from location_ancestor where ancestor_id = %s "
                "union select %s",
                (sid, sid),
            )
            inside = {r[0] for r in cur.fetchall()}
            cur.execute(
                "select id::text from equipment where location_id::text = any(%s) "
                "union select id::text from collection where location_id::text = any(%s)",
                (list(inside), list(inside)),
            )
            inside_eq = {r[0] for r in cur.fetchall()}  # equipment, loops and systems there
            keep = {
                m.id
                for m in by_id.values()
                if (m.located_in and m.located_in.id in inside)
                or any(t.id in inside or t.id in inside_eq for t in m.meters)
            }
            todo = list(keep)
            while todo:  # the meters above and below: never a chain cut off
                m = by_id[todo.pop()]
                near = {r.id for r in m.submeters}
                if m.submeter_of:
                    near.add(m.submeter_of.id)
                for other in near - keep:
                    keep.add(other)
                    todo.append(other)
            keep_custom = {
                c.id
                for c in custom.values()
                if (c.located_in and c.located_in.id in inside)
                or any(r.id in keep for r in c.metered_by)
            }
        result.meters = [m for m in by_id.values() if m.id in keep]
        result.custom = [c for c in custom.values() if c.id in keep_custom]
        seen: dict[str, Utility] = {}
        for m in result.meters:
            u = seen.setdefault(m.utility, Utility(m.utility, m.utility_label, 0))
            u.meters += 1
        result.utilities = sorted(seen.values(), key=lambda u: (u.key == "", u.label))
        used = {t.id for m in result.meters for t in m.meters}
        result.measured = sorted(
            (r for i, r in measured.items() if i in used), key=lambda r: r.name
        )
        result.totals = _totals(cur, by_id, keep)
    return result


def _totals(cur: psycopg.Cursor, by_id: dict[str, Meter], keep: set[str]) -> list[Total]:
    """The total of every building a shown meter measures whole, per utility,
    from every meter that measures it (shown or not): the same rule as the
    publish, so what is seen here is what a reader will be told."""
    places = {t.id for m in by_id.values() for t in m.meters if t.kind == "location"}
    is_building = {loc for loc, b in _buildings(cur, places).items() if b.id == loc}
    parent = {m.id: m.submeter_of.id if m.submeter_of else None for m in by_id.values()}
    typed = {m.id for m in by_id.values() if m.building_meter}
    virtual = {m.id for m in by_id.values() if m.virtual}
    whole: dict[tuple[str, str], set[str]] = {}
    refs: dict[str, Ref] = {}
    for m in by_id.values():
        for t in m.meters:
            if t.id in is_building:
                whole.setdefault((t.id, m.utility), set()).add(m.id)
                refs[t.id] = t

    def ref(mid: str) -> Ref:
        m = by_id[mid]
        return Ref(m.id, m.name, m.curie, "equipment", m.label)

    out = []
    for (b, utility), ids in whole.items():
        if not ids & keep:
            continue
        tops = sorted(counted(ids, typed, parent, virtual), key=lambda i: by_id[i].name)
        rest = sorted(ids - set(tops), key=lambda i: by_id[i].name)
        elsewhere = any(t.id in is_building and t.id != b for i in tops for t in by_id[i].meters)
        label = by_id[tops[0]].utility_label
        names = [by_id[i].name for i in tops]
        notes = []
        if len(tops) > 1:
            notes.append(
                f"{' + '.join(names)} are added together for this building's {label} total. "
                "If they measure the same thing, set the type of the one to use to a "
                "Building Meter, or put one under the other."
            )
        if rest:
            others = ", ".join(by_id[i].name for i in rest)
            notes.append(
                f"Read for this building's {label} total: {' + '.join(names)}. "
                f"Measuring the same building and not added: {others}."
            )
        if elsewhere:
            notes.append("A counted meter also measures another building: the reading is shared.")
        out.append(
            Total(
                refs[b],
                utility,
                label,
                "shared" if elsewhere else "total",
                [ref(i) for i in tops],
                [ref(i) for i in rest],
                " ".join(notes) or None,
            )
        )
    return sorted(out, key=lambda t: (t.building.name, t.utility == "", t.utility_label))


def meter_link(
    conn: psycopg.Connection,
    meter: str,
    predicate: str,
    obj: str,
    remove: bool = False,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """One link from a meter, or (`remove=True`) that link taken away.

    `meter hasSubMeter obj`: `obj` is a meter under it. A meter is under one
    meter at most.

    `meter meters obj`: `obj` is what it measures — a building, a space, an
    equipment that is not a meter, or a loop or system."""
    result = EditResult(action="unrelate" if remove else "relate")
    if predicate not in LINKS:
        result.problems.append(f"unknown link {predicate!r}: use hasSubMeter or meters")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            sid, sname, scurie = _resolve(cur, meter, kinds=_EQ)
            oid, oname, ocurie = _resolve(
                cur, obj, kinds=_EQ if predicate == "hasSubMeter" else _ANY
            )
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(sid, sname, scurie)
        link = {predicate: {"id": oid, "name": oname, "class": ocurie}}
        cur.execute(
            "select 1 from relationship where subject_id = %s and predicate = %s "
            "and object_id = %s",
            (sid, predicate, oid),
        )
        there = cur.fetchone() is not None
        if remove:
            result.before = link
            if not there:
                result.problems.append(f"{sname} has no such link to {oname}")
                return _finish(conn, result, commit)
            cur.execute(
                "delete from relationship where subject_id = %s and predicate = %s "
                "and object_id = %s",
                (sid, predicate, oid),
            )
            _log(cur, sid, "unrelate", link, {}, by, note)
            return _finish(conn, result, commit)

        result.after = link
        if not _is_meter(cur, sid):
            result.problems.append(f"{sname} is not a meter")
        elif sid == oid:
            result.problems.append(f"{sname} cannot be linked to itself")
        elif there:
            result.problems.append(f"{sname} already has that link to {oname}")
        elif predicate == "hasSubMeter":
            if not _is_meter(cur, oid):
                result.problems.append(f"{oname} is not a meter: a meter measures it (meters)")
            else:
                cur.execute(
                    "select e.name from relationship r join entity e on e.id = r.subject_id "
                    "where r.predicate = 'hasSubMeter' and r.object_id = %s",
                    (oid,),
                )
                above = cur.fetchone()
                if above:
                    result.problems.append(
                        f"{oname} is already under {above[0]}: remove that link first"
                    )
                elif _reaches(cur, oid, sid, "hasSubMeter"):
                    result.problems.append(f"{sname} is itself under {oname}")
        else:
            cur.execute("select kind from entity where id = %s", (oid,))
            kind = cur.fetchone()[0]
            if kind not in _ANY:
                result.problems.append(
                    "a meter measures a building, a space, an equipment, a loop or a system, "
                    f"not {oname}"
                )
            elif _is_meter(cur, oid):
                result.problems.append(
                    f"{oname} is a meter: put it under {sname} (hasSubMeter) instead"
                )
        if result.problems:
            return _finish(conn, result, commit)
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "values (%s, %s, %s, %s)",
            (sid, predicate, oid, OPERATOR),
        )
        _log(cur, sid, "relate", {}, link, by, note)
    return _finish(conn, result, commit)


def _next_name(cur: psycopg.Cursor, name: str) -> str:
    """The name a copy takes: the trailing number raised until no equipment
    has it (EM-1 -> EM-2, or EM-3 when EM-2 exists); a name with no number
    gets " 2"."""
    m = re.fullmatch(r"(.*?)(\d+)", name)
    stem, n, width = (m[1], int(m[2]), len(m[2])) if m else (name + " ", 1, 1)
    while True:
        n += 1
        candidate = f"{stem}{n:0{width}d}"
        cur.execute(
            "select 1 from entity where kind = 'equipment' and name = %s "
            "and origin <> 'operator-removed'",
            (candidate,),
        )
        if cur.fetchone() is None:
            return candidate


def duplicate_meter(
    conn: psycopg.Connection,
    meter: str,
    name: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """A second meter like `meter`: the same kind, the same place, under the
    same meter, measuring the same things, virtual or generation if it is. What
    is one meter's alone is left empty — meter ID, utility account, Historian ID —
    and so are its submeters and points. `name` left out is the meter's name
    with its trailing number raised."""
    result = EditResult(action="create")
    with conn.cursor() as cur:
        try:
            mid, mname, curie = _resolve(cur, meter, kinds=_EQ)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        if not _is_meter(cur, mid):
            result.problems.append(f"{mname} is not a meter")
            return _finish(conn, result, commit)
        new_name = (name or "").strip() or _next_name(cur, mname)
        cur.execute(
            "select e.brick_class, q.location_id::text from entity e "
            "join equipment q on q.id = e.id where e.id = %s",
            (mid,),
        )
        iri, location_id = cur.fetchone()
        cur.execute(
            "insert into entity (kind, brick_class, name, origin, name_origin) "
            "values ('equipment', %s, %s, 'operator', 'operator') returning id::text",
            (iri, new_name),
        )
        nid = cur.fetchone()[0]
        cur.execute(
            "insert into equipment (id, location_id, generation) "
            "select %s, %s, generation from equipment where id = %s returning generation",
            (nid, location_id, mid),
        )
        generation = cur.fetchone()[0]
        # under the same meter; measuring the same things
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "select subject_id, predicate, %s, %s from relationship "
            "where predicate = 'hasSubMeter' and object_id = %s",
            (nid, OPERATOR, mid),
        )
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "select %s, predicate, object_id, %s from relationship "
            "where predicate = 'meters' and subject_id = %s",
            (nid, OPERATOR, mid),
        )
        measures = cur.rowcount
        cur.execute(
            "select 1 from attribute where entity_id = %s and key = %s and source_system = %s "
            "and value = 'true'::jsonb",
            (mid, VIRTUAL, OPERATOR),
        )
        virtual = cur.fetchone() is not None
        if virtual:
            cur.execute(
                "insert into attribute (entity_id, key, value, unit, source_system, source_ref, "
                "confidence, recorded_by) "
                "values (%s, %s, 'true'::jsonb, null, %s, 'operator', 1.0, %s)",
                (nid, VIRTUAL, OPERATOR, by),
            )
        result.target = Sample(nid, new_name, curie)
        result.before = {"copy_of": mname}
        result.after = {
            "name": new_name,
            "class": curie,
            "location_id": location_id,
            "measures": measures,
            "virtual": virtual,
            "generation": generation,
        }
        _log(cur, nid, "create", {}, result.after, by, note)
    return _finish(conn, result, commit)


def set_meter_identifier(
    conn: psycopg.Connection,
    meter: str,
    system: str,
    value: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """An equipment's number in a system an owner keeps. For a meter:
    `meter-id` (the owner's own number for it) and `utility-account` (the
    utility's account for it). For any equipment, a meter included:
    `historian` (its record id in the system that holds its history today).
    A meter ID and a historian ID are each on one equipment only; a utility
    account may be on several meters. An empty value takes it off."""
    result = EditResult(action="set_identifier")
    if system not in ID_SYSTEMS:
        result.problems.append(
            f"unknown identifier {system!r}: use meter-id, utility-account or historian"
        )
        return _finish(conn, result, commit)
    what = ID_SYSTEMS[system]
    value = (value or "").strip()
    if len(value) > 100:
        result.problems.append(f"a {what} is at most 100 characters")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            # a point carries a historian id too (0.29.0): it is how a row of
            # imported history finds its point (ops/history.py)
            kinds = (*_EQ, "point") if system == HISTORIAN else _EQ
            mid, name, curie = _resolve(cur, meter, kinds=kinds)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(mid, name, curie)
        if system in _METER_ONLY and not _is_meter(cur, mid):
            result.problems.append(f"{name} is not a meter")
            return _finish(conn, result, commit)
        cur.execute(
            "select external_id from identifier where entity_id = %s and source_system = %s",
            (mid, system),
        )
        row = cur.fetchone()
        old = row[0] if row else None
        result.before, result.after = {system: old}, {system: value or None}
        if (value or None) == old:
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)
        if value and system not in _SHARED:
            cur.execute(
                "select e.name from identifier i join entity e on e.id = i.entity_id "
                "where i.source_system = %s and i.external_id = %s and i.entity_id <> %s",
                (system, value, mid),
            )
            taken = cur.fetchone()
            if taken:
                result.problems.append(f"{what} {value} is already on {taken[0]}")
                return _finish(conn, result, commit)
        cur.execute(
            "delete from identifier where entity_id = %s and source_system = %s", (mid, system)
        )
        if value:
            cur.execute(
                "insert into identifier (entity_id, source_system, external_id) "
                "values (%s, %s, %s)",
                (mid, system, value),
            )
        _log(cur, mid, "set_identifier", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def set_historian_id(
    conn: psycopg.Connection,
    equipment: str,
    value: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """An equipment's or a point's record id in the system that holds its
    history today — the historian or analytics platform Plenum is being
    brought in beside. Plenum's own id stays its identity; this is what a
    published model is joined to existing time series by, and for a point,
    how a row of imported history finds it (0.29.0, ops/history.py). On one
    thing only; an empty value takes it off."""
    return set_meter_identifier(conn, equipment, HISTORIAN, value, by=by, note=note, commit=commit)


def set_meter_virtual(
    conn: psycopg.Connection,
    meter: str,
    virtual: bool,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Mark a meter as virtual — calculated from others, not read from a
    device (Brick's isVirtualMeter) — or take the mark off. The mark only:
    nothing is calculated here."""
    result = EditResult(action="set_attribute")
    with conn.cursor() as cur:
        try:
            mid, name, curie = _resolve(cur, meter, kinds=_EQ)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(mid, name, curie)
        if not _is_meter(cur, mid):
            result.problems.append(f"{name} is not a meter")
            return _finish(conn, result, commit)
        cur.execute(
            "select value from attribute where entity_id = %s and key = %s and source_system = %s",
            (mid, VIRTUAL, OPERATOR),
        )
        row = cur.fetchone()
        was = bool(row and row[0] is True)
        result.before, result.after = {VIRTUAL: was}, {VIRTUAL: bool(virtual)}
        if was == bool(virtual):
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)
        cur.execute(
            """
            insert into attribute
                (entity_id, key, value, unit, source_system, source_ref, confidence, recorded_by)
            values (%s, %s, %s::jsonb, null, %s, 'operator', 1.0, %s)
            on conflict (entity_id, key, source_system) do update
                set value = excluded.value, observed_at = now(),
                    recorded_by = excluded.recorded_by
            """,
            (mid, VIRTUAL, json.dumps(bool(virtual)), OPERATOR, by),
        )
        _log(cur, mid, "set_attribute", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def set_meter_generation(
    conn: psycopg.Connection,
    meter: str,
    generation: bool,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Say that a meter measures something the site produces (solar electricity,
    solar hot water), or, with False, something it uses (0.49.1). The mark only:
    how a building's total is formed does not read it."""
    result = EditResult(action="set_generation")
    with conn.cursor() as cur:
        try:
            mid, name, curie = _resolve(cur, meter, kinds=_EQ)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(mid, name, curie)
        if not _is_meter(cur, mid):
            result.problems.append(f"{name} is not a meter")
            return _finish(conn, result, commit)
        cur.execute("select generation from equipment where id = %s", (mid,))
        was, now = cur.fetchone()[0], bool(generation)
        result.before, result.after = {"generation": was}, {"generation": now}
        if was == now:
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)
        cur.execute("update equipment set generation = %s where id = %s", (now, mid))
        _log(cur, mid, "set_generation", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def add_equipment_class(
    conn: psycopg.Connection,
    label: str,
    parent: str,
    by: str | None = None,
    commit: bool = False,
) -> EditResult:
    """An equipment type Brick does not have, added by the owner under the
    Brick class it is a kind of ("Steam Meter" under Meter). Kept with
    Brick's, marked as the owner's, usable at once.

    Refused when Brick already has that name: the standard one is used."""
    result = EditResult(action="add_equipment_class")
    label = re.sub(r"\s+", " ", label.replace("_", " ")).strip()
    if not label or len(label) > 80 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .\-/]*", label):
        result.problems.append("give the name in words: letters, digits and spaces")
        return _finish(conn, result, commit)
    local = re.sub(r"[^A-Za-z0-9]+", "_", label).strip("_")
    with conn.cursor() as cur:
        cur.execute("select resolve_brick_class(%s)", (parent,))
        parent_iri = cur.fetchone()[0]
        cur.execute(
            "select curie, coalesce(label, replace(local_name, '_', ' ')), kind, deprecated "
            "from brick_class where iri = %s",
            (parent_iri,),
        )
        row = cur.fetchone()
        if row is None or row[2] != "Equipment" or row[3]:
            result.problems.append(f"{parent!r} is not an equipment type in Brick")
            return _finish(conn, result, commit)
        parent_curie, parent_label = row[0], row[1]
        cur.execute(
            "select curie, coalesce(label, replace(local_name, '_', ' ')) from brick_class "
            "where kind = 'Equipment' and not deprecated "
            "and (lower(coalesce(label, replace(local_name, '_', ' '))) = lower(%s) "
            "     or iri = %s)",
            (label, OWN_IRI + local),
        )
        clash = cur.fetchone()
        if clash:
            starters = {OWN_PREFIX + s[0] for s in STARTER_CLASSES}
            whose = (
                "Plenum already has"
                if clash[0] in starters
                else "you already added"
                if clash[0].startswith(OWN_PREFIX)
                else "Brick already has"
            )
            result.problems.append(f"{whose} {clash[1]} ({clash[0]}): use it")
            return _finish(conn, result, commit)
        cur.execute("select 1 from brick_class where iri = %s", (OWN_IRI + local,))
        if cur.fetchone():
            result.problems.append(f"{label} is already used for another kind of thing")
            return _finish(conn, result, commit)
        iri, curie = OWN_IRI + local, OWN_PREFIX + local
        cur.execute(
            "insert into brick_class (iri, curie, local_name, label, kind, brick_version) "
            "values (%s, %s, %s, %s, 'Equipment', 'owner')",
            (iri, curie, local, label),
        )
        cur.execute(
            "insert into brick_subclass (class_iri, parent_iri) values (%s, %s)",
            (iri, parent_iri),
        )
        result.target = Sample(iri, label, curie)
        result.after = {"class": curie, "name": label, "under": parent_curie, "by": by}
        result.before = {"under_label": parent_label}
    return _finish(conn, result, commit)
