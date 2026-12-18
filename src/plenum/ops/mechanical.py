"""Mechanical: equipment and what feeds what (decisions 2026-11-09).

Equipment is built on its own — not by dropping a controller on a room —
and top-down: a plant, its parts, what it feeds, what those feed, down to
the rooms. Three facts about an equipment, each Brick's own and each kept
apart:

- `hasPart`   it is made up of other equipment (an AHU has a supply fan).
              A part has one whole. A plant is the exception Brick makes:
              it groups its chillers and pumps, so what is stored for a
              plant is `rec:includes` (see `part_predicate`).
- `feeds`     it is upstream of other equipment or of a location (plant ->
              AHU -> VAV -> rooms). Many to many: a VAV feeds one room or
              several, a room has one VAV or several, an AHU is fed by the
              chiller plant and the boiler plant and is still one AHU.
- located in  where it physically is (`equipment.location_id`, Brick's
              hasLocation) — the ceiling the box hangs in, not the rooms it
              serves. That is `feeds`.

`feeds` runs both ways between equipment and spaces: a supply box feeds a
room, and a room feeds its exhaust box (Brick lets a Space feed Equipment).
A space never feeds a space.

What a link carries — chilled water, hot water, air — is said two ways.
Brick's `feeds` has no medium, so in Brick it is the loops and systems below.
Since 0.36.0 a `feeds` link may also carry a medium of ASHRAE 223
(`set_medium`, or `medium` on `relate`): recorded by a person, never derived,
and null until someone says it (decisions 2026-12-14).

Brick's loops and systems are kept as entities of kind `collection`:

- a loop     "a collection of connected equipment; part of a System": the
             chilled water loop, the hot water loop, an air loop. An
             equipment is on every loop it is connected to (loop
             rec:includes equipment); two air handlers into a common plenum are on one
             air loop.
- a system   what the loops belong to, and where the kind of system is
             said: a Heat Recovery Hot Water System (system rec:includes
             loop).

So "the plant feeds the air handlers chilled and hot water, the reheat
boxes hot water only, the fan coils chilled water only" is: the plant is on
both loops, the air handlers on both, the boxes on the hot water loop, the
fan coils on the chilled water loop. Which loop a single `feeds` link runs
through is deliberately not derived: an air handler and its boxes are both
on the hot water loop, and the air handler feeds them air, not hot water.

Like every edit, these are dry runs unless `commit=True`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import OPERATOR, Ambiguous, EditResult, _finish, _log
from plenum.ops.edit import _finish as _edit_finish
from plenum.ops.edit import _resolve as _resolve_any
from plenum.ops.results import Result, Sample
from plenum.ops.shown import building_codes, mixes, with_building

PREDICATES = ("feeds", "hasPart")
# "Part of" is said two ways, and Brick says which (0.11.7): an equipment and
# its part is brick:hasPart; what a plant, a loop or a system groups is
# rec:includes ("Plants must use rec:includes instead of brick:hasPart", and
# the same of loops and systems). Callers keep saying `hasPart`; what is
# stored is the one Brick means for that subject — `part_predicate`.
PART = "hasPart"
INCLUDES = "rec:includes"
PARTS = (PART, INCLUDES)
# an equipment's record id in the system that holds its history today (0.11.1)
HISTORIAN = "historian"
_EQ = ("equipment",)
_COLL = ("collection",)
_EQ_OR_LOC = ("equipment", "location")
_EQ_OR_COLL = ("equipment", "collection")
_ANY = ("equipment", "location", "collection")
# An HVAC zone (0.12.0): the rooms one supply box conditions, and the exhaust
# box that takes their air back. A location, as Brick and REC have it:
# the supply box feeds the zone, the zone feeds the exhaust box, and the zone
# has its rooms as parts. Brick's own HVAC_Zone is the older name for it.
ZONE = "rec:HVACZone"
ZONE_CURIES = (ZONE, "brick:HVAC_Zone")


@dataclass
class Ref:
    """The other end of a link: enough to show it and jump to it."""

    id: str
    name: str
    curie: str
    kind: str  # equipment | location | collection
    label: str = ""  # the class in words: "Chiller Plant"


@dataclass
class BuildingRef(Ref):
    """The building an equipment, loop or zone is in, with its short code
    (0.45.0): what goes in front of a name where buildings mix
    (`plenum.ops.shown`)."""

    code: str | None = None


@dataclass
class LinkRef(Ref):
    """The other end of a `feeds` link in the mechanical model, with what
    flows along the link where someone recorded it (0.36.0): `medium` is the
    ASHRAE 223 name (Fluid-Air), `medium_label` the words (Air)."""

    medium: str | None = None
    medium_label: str | None = None


@dataclass
class Equipment:
    id: str
    name: str
    curie: str
    label: str
    located_in: Ref | None = None
    building: Ref | None = None  # the building `located_in` is, or is inside
    part_of: Ref | None = None
    parts: list[Ref] = field(default_factory=list)
    feeds: list[Ref] = field(default_factory=list)  # equipment first, then locations
    fed_by: list[Ref] = field(default_factory=list)  # equipment, or a space (an exhaust box)
    loops: list[Ref] = field(default_factory=list)  # the loops it is on
    points: int = 0
    historian_id: str | None = None  # its record id where its history is today
    aliases: list[str] = field(default_factory=list)  # the other names it goes by
    # with a building chosen (0.43.0): it is in another building and is shown
    # where the building's links reach it, and not walked past
    edge: bool = False
    # the facts on it (0.17.9): key -> {value, unit, source}; the value in force
    attributes: dict[str, dict[str, Any]] = field(default_factory=dict)
    # in service, or not (0.45.0, `ops.service`): the day it changed, and why
    in_service: bool = True
    service_changed_on: Any = None  # a date
    service_note: str | None = None


@dataclass
class Zone:
    """An HVAC zone: what supplies it, its rooms, what exhausts it."""

    id: str
    name: str
    curie: str
    label: str
    located_in: Ref | None = None  # the floor it is on (the building, across floors)
    building: Ref | None = None
    supply: list[Ref] = field(default_factory=list)  # the boxes that feed it
    exhaust: list[Ref] = field(default_factory=list)  # the boxes it feeds
    rooms: list[Ref] = field(default_factory=list)


@dataclass
class Collection:
    """A loop or a system."""

    id: str
    name: str
    curie: str
    label: str
    is_loop: bool  # a Brick Loop; otherwise a System (or another collection)
    located_in: Ref | None = None
    building: Ref | None = None
    part_of: Ref | None = None  # the system a loop belongs to
    loops: list[Ref] = field(default_factory=list)  # a system's loops
    members: list[Ref] = field(default_factory=list)  # the equipment on it
    carries: str | None = None  # a loop's medium, from its class: its colour in the diagram
    # district loops (0.43.0): loops joined by equipment on both, of one water
    # medium. Worked out, never stored: {"loop": Ref, "via": [Ref]}
    supplied_by: list[dict[str, Any]] = field(default_factory=list)
    supplies: list[dict[str, Any]] = field(default_factory=list)
    # its members are in more than one building (0.45.0): show each with its
    # building in front (`member_names`: the names so shown, in members' order)
    spans: bool = False
    member_names: list[str] = field(default_factory=list)
    # the members a loop's diagram draws on the source side (0.45.0): what
    # makes its water (a chiller, a boiler, a plant), and the equipment it
    # takes water across from a loop that supplies it, linked or not
    sources: list[str] = field(default_factory=list)


# The diagram draws one loop at a time in the loop's colour (0.9.2), so a
# loop says what it is: its Brick class or a parent of it — a Chilled Water
# Loop is chilled water — never its name. Nothing is said about a link.
_LOOP_MEDIA = {
    "Chilled_Water_Loop": "chilled_water",
    "Hot_Water_Loop": "hot_water",
    "Condenser_Water_Loop": "condenser_water",
    "Air_Loop": "air",
}


def _loop_carries(kinds: set[str]) -> str | None:
    found = {medium for cls, medium in _LOOP_MEDIA.items() if cls in kinds}
    return found.pop() if len(found) == 1 else None


# What makes the water a loop carries: a chiller, a boiler, a heat pump or a
# plant of them (0.43.0). Matched on the class or any parent, by local name.
PRODUCERS = {"Chiller", "Boiler", "Heat_Pump", "Chiller_Plant", "Boiler_Plant", "Central_Plant"}


def _family(kinds: set[str]) -> str | None:
    """The water a loop carries, for joining loops: its medium, or plain
    water for a Water Loop that says no more. Air loops are never joined:
    an air handler on a chilled water loop and an air loop is not a district."""
    carries = _loop_carries(kinds)
    if carries == "air" or "Air_Loop" in kinds:
        return None
    return carries or ("water" if "Water_Loop" in kinds else None)


@dataclass
class Join:
    """Two loops joined by equipment on both (0.43.0): `up` supplies `down`
    across `via`. `stated` (0.45.0): a person said which way, and it is not
    worked out; `both`: the water goes both ways (each supplies the other)."""

    up: str
    down: str
    via: list[str]
    stated: bool = False
    both: bool = False


DIRECTIONS = ("supplied_by", "supplies", "both")


def loop_joins(
    members: dict[str, set[str]],
    family: dict[str, str | None],
    producers: set[str],
    spans: dict[str, int],
    stated: dict[frozenset[str], tuple[str, str, bool]] | None = None,
) -> list[Join]:
    """Which loop supplies which (0.43.0), from what is there: two loops of
    one water medium that share equipment (a heat exchanger, a building's
    entry pumps) are joined by it. The one with producing equipment (a
    chiller, a plant) of its own supplies the other; when both or neither
    have, the one reaching more buildings supplies; a tie says nothing.

    A direction a person stated for the pair (0.45.0, `stated`: pair ->
    (supplier, supplied, both ways)) wins over all of that, for any two
    loops that are joined."""
    stated = stated or {}
    out = []
    loops = sorted(members)
    for i, a in enumerate(loops):
        for b in loops[i + 1 :]:
            said = stated.get(frozenset((a, b)))
            if said is None and not (family.get(a) and family.get(b)):
                continue
            via = members[a] & members[b]
            if not via:
                continue
            if said is not None:
                up, down, both = said
                out.append(Join(up, down, sorted(via), stated=True, both=both))
                continue
            if family[a] != family[b] and "water" not in (family[a], family[b]):
                continue
            pa, pb = bool((members[a] - via) & producers), bool((members[b] - via) & producers)
            if pa != pb:
                up, down = (a, b) if pa else (b, a)
            elif spans.get(a, 0) != spans.get(b, 0):
                up, down = (a, b) if spans.get(a, 0) > spans.get(b, 0) else (b, a)
            else:
                continue
            out.append(Join(up, down, sorted(via)))
    return out


def supply_pairs(
    members: dict[str, set[str]],
    family: dict[str, str | None],
    producers: set[str],
    spans: dict[str, int],
    stated: dict[frozenset[str], tuple[str, str, bool]] | None = None,
) -> list[tuple[str, str, list[str]]]:
    """`loop_joins` as pairs: [(supplier, supplied, joint equipment ids)]. A
    join both ways is two pairs, one each way."""
    out = []
    for j in loop_joins(members, family, producers, spans, stated):
        out.append((j.up, j.down, j.via))
        if j.both:
            out.append((j.down, j.up, j.via))
    return out


def stated_directions(cur: psycopg.Cursor) -> dict[frozenset[str], tuple[str, str, bool]]:
    """The directions people stated on loop joins (0.45.0): pair -> (supplier,
    supplied, both ways)."""
    cur.execute("select supplier_id::text, supplied_id::text, both_ways from loop_supply")
    return {frozenset((s, d)): (s, d, both) for s, d, both in cur.fetchall()}


def _producers(cur: psycopg.Cursor, curies: dict[str, str]) -> set[str]:
    """The equipment (id -> class curie) that makes the water a loop carries."""
    kinds = _kinds(cur, set(curies.values()))
    return {
        eid
        for eid, curie in curies.items()
        if kinds.get(curie, set()) & PRODUCERS
        or any(k.endswith("_Plant") for k in kinds.get(curie, set()))
    }


def _kinds(cur: psycopg.Cursor, curies: set[str]) -> dict[str, set[str]]:
    """Each class with its parents, all the way up: curie -> local names."""
    if not curies:
        return {}
    cur.execute(
        """
        with recursive up as (
            select b.curie as start, b.iri, b.local_name
            from brick_class b where b.curie = any(%s)
            union
            select up.start, p.iri, p.local_name
            from up
            join brick_subclass s on s.class_iri = up.iri
            join brick_class p on p.iri = s.parent_iri
        )
        select start, local_name from up
        """,
        (list(curies),),
    )
    out: dict[str, set[str]] = {}
    for start, local in cur.fetchall():
        out.setdefault(start, set()).add(local)
    return out


@dataclass
class Point:
    """A model point as the mechanical tree lists it, under its owner."""

    id: str
    name: str  # the standard name: "Zone Air Temperature Sensor North"
    curie: str
    label: str  # the class in words, without the qualifier
    owner: str  # the equipment, the space, or the loop or system whose point it is
    owner_kind: str  # equipment | location | collection
    source_name: str | None = None  # what the device calls it
    connection: str | None = None  # the device it is read from
    unit: str | None = None
    located_in: Ref | None = None  # where an equipment's point physically is


@dataclass
class MechanicalResult(Result):
    """Every equipment in scope with its links, and where the tree starts.

    `roots` are the equipment nothing in scope feeds and nothing contains —
    the top of a top-down tree. An equipment fed by two others appears under
    both in the tree and once in `equipment`."""

    scope: Ref | None = None
    equipment: list[Equipment] = field(default_factory=list)
    roots: list[str] = field(default_factory=list)
    collections: list[Collection] = field(default_factory=list)  # systems, then loops, by name
    zones: list[Zone] = field(default_factory=list)  # the HVAC zones in scope, by name
    # with points=True: the points of that equipment, and the points spaces own
    points: list[Point] = field(default_factory=list)


def _class(cur: psycopg.Cursor, name: str, want: str = "Equipment") -> tuple[str, str, str]:
    cur.execute("select resolve_brick_class(%s)", (name,))
    iri = cur.fetchone()[0]
    if iri is None:
        raise ValueError(f"unknown brick class: {name}")
    cur.execute(
        "select curie, kind, coalesce(label, local_name) from brick_class where iri = %s", (iri,)
    )
    curie, kind, label = cur.fetchone()
    if kind != want:
        raise ValueError(f"{curie} is a {kind} class, not {want}")
    return iri, curie, label


_LOOPS = """
    with recursive loops as (
        select iri from brick_class where curie = 'brick:Loop'
        union
        select s.class_iri from brick_subclass s join loops l on s.parent_iri = l.iri
    )
    select iri from loops
"""


_BUILDINGS = """
    with recursive b as (
        select iri from brick_class where curie = 'rec:Building'
        union
        select s.class_iri from brick_subclass s join b on s.parent_iri = b.iri
    )
    select iri from b
"""


def _nearby(
    cur: psycopg.Cursor, ref: str, kinds: tuple[str, ...], near: str
) -> tuple[str, str, str] | None:
    """Of the equipment, loops and systems named `ref`, the one in the same
    building as the location `near` — None unless there is exactly one."""
    building = _buildings(cur, {near}).get(near)
    if building is None:
        return None
    cur.execute(
        "select e.id::text, e.name, b.curie, coalesce(q.location_id, c.location_id)::text "
        "from entity e join brick_class b on b.iri = e.brick_class "
        "left join equipment q on q.id = e.id left join collection c on c.id = e.id "
        "left join identifier i on i.entity_id = e.id "
        "where e.kind = any(%s) and (e.name = %s or i.external_id = %s "
        "or exists (select 1 from alt_name a "
        "where a.entity_id = e.id and lower(a.name) = lower(%s))) "
        "and e.origin <> 'operator-removed' "
        "group by e.id, e.name, b.curie, q.location_id, c.location_id",
        (list(kinds), ref, ref, ref),
    )
    rows = cur.fetchall()
    places = _buildings(cur, {loc for *_, loc in rows if loc})
    here = [
        (eid, name, curie)
        for eid, name, curie, loc in rows
        if loc in places and places[loc].id == building.id
    ]
    return here[0] if len(here) == 1 else None


def _buildings(cur: psycopg.Cursor, location_ids: set[str]) -> dict[str, Ref]:
    """location -> the building it is, or is inside. A location above any
    building (a site) is not in the answer."""
    if not location_ids:
        return {}
    cur.execute(
        f"""
        select x.loc::text, e.id::text, e.name, b.curie, coalesce(b.label, b.local_name)
        from (
            select id as loc, id as anc from location
            union
            select location_id, ancestor_id from location_ancestor
        ) x
        join entity e on e.id = x.anc
        join brick_class b on b.iri = e.brick_class
        where x.loc = any(%s::uuid[]) and e.brick_class in ({_BUILDINGS})
        """,  # noqa: S608
        (list(location_ids),),
    )
    return {
        loc: BuildingRef(bid, name, curie, "location", label)
        for loc, bid, name, curie, label in cur
    }


def _where(cur: psycopg.Cursor, entity_id: str) -> str | None:
    """The building (else the place) an equipment, loop or system is in, by
    name — to tell two VAV-101s apart."""
    cur.execute(
        "select coalesce(q.location_id, c.location_id)::text, e.name from entity x "
        "left join equipment q on q.id = x.id left join collection c on c.id = x.id "
        "left join entity e on e.id = coalesce(q.location_id, c.location_id) where x.id = %s",
        (entity_id,),
    )
    row = cur.fetchone()
    if not row or not row[0]:
        return None
    building = _buildings(cur, {row[0]}).get(row[0])
    return building.name if building else row[1]


def _resolve(
    cur: psycopg.Cursor,
    ref: str,
    kinds: tuple[str, ...] = ("location",),
    near: str | None = None,
) -> tuple[str, str, str]:
    """An entity by uuid, external id, exact name or one of its other names
    (an alias, in any case) -> (id, name, curie).

    Names repeat across buildings (every building has a VAV-101), so an
    equipment, loop or system can also be given as `Building/Name`. A bare
    name that matches several is refused with the buildings named, never
    guessed — unless `near` (a location: where the thing being made is) says
    which building is meant and exactly one of them is in it (0.12.2: a pump
    made in a building and put on "Hot Water Loop" means that building's)."""
    try:
        return _resolve_any(cur, ref, kinds=kinds)
    except Ambiguous:
        if near and "/" not in ref:
            here = _nearby(cur, ref, kinds, near)
            if here is not None:
                return here
    except ValueError:
        if "/" not in ref:
            raise
    mech = [k for k in kinds if k in ("equipment", "collection")]
    if "/" in ref and mech:
        place, _, name = ref.partition("/")
        try:
            place_id = _resolve_any(cur, place.strip())[0]
        except ValueError as exc:
            raise ValueError(f"no building or location matches {place.strip()!r}") from exc
        cur.execute(
            """
            select e.id::text, e.name, b.curie
            from entity e
            join brick_class b on b.iri = e.brick_class
            left join equipment q on q.id = e.id
            left join collection c on c.id = e.id
            where e.kind = any(%(kinds)s) and e.origin <> 'operator-removed'
              and (e.name = %(name)s
                   or exists (select 1 from alt_name a
                              where a.entity_id = e.id and lower(a.name) = lower(%(name)s)))
              and (coalesce(q.location_id, c.location_id) = %(place)s
                   or coalesce(q.location_id, c.location_id) in
                      (select location_id from location_ancestor where ancestor_id = %(place)s))
            """,
            {"kinds": mech, "name": name.strip(), "place": place_id},
        )
        rows = cur.fetchall()
        if len(rows) == 1:
            return rows[0]
        if not rows:
            raise ValueError(f"no {' or '.join(mech)} named {name.strip()!r} in {place.strip()}")
        raise Ambiguous(f"{ref!r} matches {len(rows)} in {place.strip()}: use the id")
    # a bare name that matched several: say where each one is
    cur.execute(
        "select e.id::text, e.name from entity e left join identifier i on i.entity_id = e.id "
        "where e.kind = any(%s) and (e.name = %s or i.external_id = %s "
        "or exists (select 1 from alt_name a "
        "where a.entity_id = e.id and lower(a.name) = lower(%s))) "
        "and e.origin <> 'operator-removed' group by e.id, e.name order by e.name",
        (list(kinds), ref, ref, ref),
    )
    found = [(eid, name, _where(cur, eid)) for eid, name in cur.fetchall()]
    found.sort(key=lambda f: (f[1], f[2] or ""))
    listing = ", ".join(
        f"{name} in {where}" if where else f"{name} ({eid[:8]})" for eid, name, where in found[:6]
    )
    hint = next((f"{where}/{name}" for _, name, where in found if where), None)
    say = f"say which, as {hint!r}, or use the id" if hint else "use the id"
    raise Ambiguous(f"{ref!r} matches {len(found)}: {listing}; {say}")


def _kind(cur: psycopg.Cursor, entity_id: str) -> str:
    cur.execute("select kind from entity where id = %s", (entity_id,))
    return cur.fetchone()[0]


def is_zone(cur: psycopg.Cursor, entity_id: str) -> bool:
    cur.execute(
        "select 1 from entity e join brick_class b on b.iri = e.brick_class "
        "where e.id = %s and b.curie = any(%s)",
        (entity_id, list(ZONE_CURIES)),
    )
    return cur.fetchone() is not None


def zone_of(cur: psycopg.Cursor, box_id: str) -> tuple[str, str] | None:
    """The zone a box supplies or exhausts -> (id, name)."""
    cur.execute(
        """
        select z.id::text, z.name from relationship r
        join entity z on z.id = case when r.subject_id = %(b)s then r.object_id
                                     else r.subject_id end
        join brick_class b on b.iri = z.brick_class
        where r.predicate = 'feeds' and %(b)s in (r.subject_id, r.object_id)
          and b.curie = any(%(z)s) and z.origin <> 'operator-removed'
        limit 1
        """,
        {"b": box_id, "z": list(ZONE_CURIES)},
    )
    return cur.fetchone()


def _common_place(cur: psycopg.Cursor, room_ids: list[str]) -> str | None:
    """The lowest place every room is in: their floor, else their building."""
    cur.execute(
        """
        select a.ancestor_id::text
        from location_ancestor a
        where a.location_id = any(%(r)s::uuid[])
        group by a.ancestor_id
        having count(distinct a.location_id) = %(n)s
        order by max(a.depth) limit 1
        """,
        {"r": room_ids, "n": len(set(room_ids))},
    )
    row = cur.fetchone()
    return row[0] if row else None


def _place_zone(cur: psycopg.Cursor, zone_id: str) -> None:
    """Keep a zone on the floor its rooms share (the building, across
    floors) as rooms are added to it and taken off."""
    cur.execute(
        "select object_id::text from relationship where subject_id = %s and predicate = 'hasPart'",
        (zone_id,),
    )
    rooms = [r[0] for r in cur.fetchall()]
    place = _common_place(cur, rooms) if rooms else None
    if place:
        cur.execute(
            "update location set parent_id = %s where id = %s and parent_id is distinct from %s",
            (place, zone_id, place),
        )


def _ref(cur: psycopg.Cursor, entity_id: str) -> Ref:
    """An entity as a Ref, with its class in words."""
    cur.execute(
        "select e.id::text, e.name, b.curie, e.kind, coalesce(b.label, b.local_name) "
        "from entity e join brick_class b on b.iri = e.brick_class where e.id = %s",
        (entity_id,),
    )
    return Ref(*cur.fetchone())


def mechanical(
    conn: psycopg.Connection, under: str | None = None, points: bool = False, meters: bool = False
) -> MechanicalResult:
    """The mechanical model: every equipment with its parts, what it feeds,
    what feeds it and the loops it is on, and the loops and systems
    themselves. `under` (a location: a building, say) narrows it to the
    equipment located there or linked to a space there, plus everything
    linked to those, so a chain is never shown cut off.

    What only a meter knows (an MRI, a transformer: `metered_only`, made in
    Utilities) is never here.
    Meters are Utilities' and are left out unless `meters=True`
    (0.11.0): a meter is wired to other meters and measures things, it does
    not feed them.

    `points=True` adds every point of that equipment and every point a space
    owns (in `under`, when given), each naming its owner: what the screen
    lists under an equipment or a space."""
    result = MechanicalResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select e.id::text, e.name, b.curie, coalesce(b.label, b.local_name),
                   q.location_id::text, le.name, lb.curie, coalesce(lb.label, lb.local_name),
                   (select count(*) from point p where p.equipment_id = e.id),
                   q.in_service, q.service_changed_on, q.service_note
            from equipment q
            join entity e on e.id = q.id
            join brick_class b on b.iri = e.brick_class
            left join entity le on le.id = q.location_id
            left join brick_class lb on lb.iri = le.brick_class
            where not q.metered_only
              and (%(meters)s or e.brick_class not in (
                with recursive mt as (
                    select iri from brick_class where curie = 'brick:Meter'
                    union
                    select s.class_iri from brick_subclass s join mt on s.parent_iri = mt.iri
                )
                select iri from mt))
            order by e.name
            """,
            {"meters": meters},
        )
        by_id: dict[str, Equipment] = {}
        for (
            eid, name, curie, label, loc, lname, lcurie, llabel, count, on, day, why
        ) in cur.fetchall():  # fmt: skip
            eq = Equipment(eid, name, curie, label, points=count)
            eq.in_service, eq.service_changed_on, eq.service_note = on, day, why
            if loc:
                eq.located_in = Ref(loc, lname, lcurie, "location", llabel)
            by_id[eid] = eq

        cur.execute(
            f"""
            select e.id::text, e.name, b.curie, coalesce(b.label, b.local_name),
                   e.brick_class in ({_LOOPS}),
                   c.location_id::text, le.name, lb.curie, coalesce(lb.label, lb.local_name)
            from entity e
            join brick_class b on b.iri = e.brick_class
            left join collection c on c.id = e.id
            left join entity le on le.id = c.location_id
            left join brick_class lb on lb.iri = le.brick_class
            where e.kind = 'collection'
            order by e.name
            """  # noqa: S608
        )
        colls: dict[str, Collection] = {}
        for cid, name, curie, label, is_loop, loc, lname, lcurie, llabel in cur.fetchall():
            coll = Collection(cid, name, curie, label, bool(is_loop))
            if loc:
                coll.located_in = Ref(loc, lname, lcurie, "location", llabel)
            colls[cid] = coll

        cur.execute(
            """
            select e.id::text, e.name, b.curie, coalesce(b.label, b.local_name),
                   l.parent_id::text, pe.name, pb.curie, coalesce(pb.label, pb.local_name)
            from location l
            join entity e on e.id = l.id
            join brick_class b on b.iri = e.brick_class
            left join entity pe on pe.id = l.parent_id
            left join brick_class pb on pb.iri = pe.brick_class
            where b.curie = any(%s) and e.origin <> 'operator-removed'
            order by e.name
            """,
            (list(ZONE_CURIES),),
        )
        zones: dict[str, Zone] = {}
        for zid, name, curie, label, par, pname, pcurie, plabel in cur.fetchall():
            zone = Zone(zid, name, curie, label)
            if par:
                zone.located_in = Ref(par, pname, pcurie, "location", plabel)
            zones[zid] = zone

        cur.execute(
            """
            select r.predicate,
                   s.id::text, s.name, sb.curie, s.kind, coalesce(sb.label, sb.local_name),
                   o.id::text, o.name, ob.curie, o.kind, coalesce(ob.label, ob.local_name),
                   m.local_name, m.label
            from relationship r
            join entity s on s.id = r.subject_id
            join brick_class sb on sb.iri = s.brick_class
            join entity o on o.id = r.object_id
            join brick_class ob on ob.iri = o.brick_class
            left join s223_class m on m.iri = r.medium
            where r.predicate = any(%s)
              and o.origin <> 'operator-removed' and s.origin <> 'operator-removed'
            order by (o.kind = 'location'), o.name, s.name
            """,
            (["feeds", *PARTS],),
        )
        for (
            pred, sid, sname, scurie, skind, slabel, oid, oname, ocurie, okind, olabel, med, medl
        ) in cur:  # fmt: skip
            subj: Ref = Ref(sid, sname, scurie, skind, slabel)
            obj: Ref = Ref(oid, oname, ocurie, okind, olabel)
            if pred == "feeds":
                subj = LinkRef(sid, sname, scurie, skind, slabel, medium=med, medium_label=medl)
                obj = LinkRef(oid, oname, ocurie, okind, olabel, medium=med, medium_label=medl)
            if pred == "feeds":
                if sid in by_id:
                    by_id[sid].feeds.append(obj)
                if oid in by_id:
                    by_id[oid].fed_by.append(subj)
                if oid in zones and sid in by_id:
                    zones[oid].supply.append(subj)
                if sid in zones and oid in by_id:
                    zones[sid].exhaust.append(obj)
            elif sid in zones:  # a zone and one of its rooms
                if okind == "location":
                    zones[sid].rooms.append(obj)
            elif sid in by_id and oid in by_id:  # an equipment and its part
                by_id[sid].parts.append(obj)
                by_id[oid].part_of = subj
            elif sid in colls and oid in by_id:  # a loop and an equipment on it
                colls[sid].members.append(obj)
                by_id[oid].loops.append(subj)
            elif sid in colls and oid in colls:  # a system and its loop
                colls[sid].loops.append(obj)
                colls[oid].part_of = subj

        everything = (*by_id.values(), *colls.values(), *zones.values())
        placed = {x.located_in.id for x in everything if x.located_in}
        buildings = _buildings(cur, placed)
        codes = building_codes(cur, {b.id for b in buildings.values()})
        for b in buildings.values():
            b.code = codes.get(b.id)
        real = {b.id for b in buildings.values()}  # buildings, not a site above them
        for x in everything:
            if x.located_in:  # the building it is in; above any building, the place itself
                x.building = buildings.get(x.located_in.id, x.located_in)

        kinds = _kinds(cur, {c.curie for c in colls.values() if c.is_loop})
        for c in colls.values():
            c.carries = _loop_carries(kinds.get(c.curie, set())) if c.is_loop else None
        loop_members = {c.id: {m.id for m in c.members} for c in colls.values() if c.is_loop}
        producers = _producers(
            cur,
            {
                e.id: e.curie
                for e in by_id.values()
                if any(e.id in m for m in loop_members.values())
            },
        )
        spans = {
            lid: len({by_id[m].building.id for m in ms if m in by_id and by_id[m].building})
            for lid, ms in loop_members.items()
        }
        family = {c.id: _family(kinds.get(c.curie, set())) for c in colls.values() if c.is_loop}
        for j in loop_joins(loop_members, family, producers, spans, stated_directions(cur)):
            u, d = colls[j.up], colls[j.down]
            joints = [
                Ref(v, by_id[v].name, by_id[v].curie, "equipment", by_id[v].label)
                for v in j.via
                if v in by_id
            ]

            def said(c: Collection, j: Join = j, joints: list[Ref] = joints) -> dict[str, Any]:
                return {
                    "loop": Ref(c.id, c.name, c.curie, "collection", c.label),
                    "via": joints,
                    "stated": j.stated,  # a person said which way (0.45.0)
                    "both": j.both,  # the water goes both ways
                }

            d.supplied_by.append(said(u))
            u.supplies.append(said(d))
            if j.both:
                u.supplied_by.append(said(d))
                d.supplies.append(said(u))

        keep, keep_colls = set(by_id), set(colls)
        inside: set[str] = set()
        if under is not None:
            uid, uname, ucurie = _resolve(cur, under)
            cur.execute(
                "select coalesce(b.label, b.local_name) from entity e "
                "join brick_class b on b.iri = e.brick_class where e.id = %s",
                (uid,),
            )
            result.scope = Ref(uid, uname, ucurie, "location", cur.fetchone()[0])
            cur.execute(
                "select location_id::text from location_ancestor where ancestor_id = %s", (uid,)
            )
            inside = {r[0] for r in cur.fetchall()} | {uid}
            cur.execute(
                "select ancestor_id::text from location_ancestor where location_id = %s", (uid,)
            )
            above = {r[0] for r in cur.fetchall()} - {uid}
            seed = {
                e.id
                for e in by_id.values()
                if (e.located_in and e.located_in.id in inside)
                or any(f.kind == "location" and f.id in inside for f in (*e.feeds, *e.fed_by))
            }

            # everything linked to it, both ways, so a chain is not cut off; but
            # equipment in another building is an edge (0.43.0): shown, and not
            # walked past, or one building on a campus loop shows the campus
            def outside(e: Equipment) -> bool:
                return e.building is not None and e.building.id not in inside

            keep, frontier = set(seed), list(seed)
            while frontier:
                e = by_id[frontier.pop()]
                linked = [r.id for r in (*e.parts, *e.feeds, *e.fed_by) if r.kind == "equipment"]
                if e.part_of:
                    linked.append(e.part_of.id)
                for other in linked:
                    if other in by_id and other not in keep:
                        keep.add(other)
                        if outside(by_id[other]):
                            by_id[other].edge = True
                        else:
                            frontier.append(other)
            # where the building's water comes from: the producers on a loop
            # that supplies one of its loops, as edges
            mine = {c.id for c in colls.values() if any(m.id in keep for m in c.members)}
            for c in colls.values():
                if c.id in mine:
                    for s in c.supplied_by:
                        for m in loop_members.get(s["loop"].id, ()):
                            if m in producers and m in by_id and m not in keep:
                                keep.add(m)
                                by_id[m].edge = outside(by_id[m])
            # a loop or system: placed here, or with something of this building on it.
            # A loop shared with other buildings shows; their equipment does not.
            keep_colls = {
                c.id
                for c in colls.values()
                if (c.located_in and c.located_in.id in inside)
                or any(m.id in keep for m in c.members)
                # a campus loop on the site above: there to join to (0.43.0)
                or (c.is_loop and c.located_in and c.located_in.id in above)
            }
            for c in colls.values():  # and the system above, the loops below
                if c.id in keep_colls and c.part_of:
                    keep_colls.add(c.part_of.id)
                if c.part_of and c.part_of.id in keep_colls:
                    keep_colls.add(c.id)
            for c in colls.values():
                c.members = [m for m in c.members if m.id in keep]
        cur.execute(
            "select entity_id::text, external_id from identifier where source_system = %s",
            (HISTORIAN,),
        )
        for eid, value in cur.fetchall():
            if eid in by_id:
                by_id[eid].historian_id = value
        cur.execute(
            "select a.entity_id::text, a.name from alt_name a "
            "join equipment q on q.id = a.entity_id order by a.created_at, a.name"
        )
        for eid, other in cur.fetchall():
            if eid in by_id:
                by_id[eid].aliases.append(other)
        cur.execute(
            "select entity_id::text, key, value, unit, source_system from attribute_current "
            "where entity_id = any(%s::uuid[])",
            (list(by_id),),
        )
        for eid, key, value, unit, source in cur.fetchall():
            by_id[eid].attributes[key] = {"value": value, "unit": unit, "source": source}
        result.equipment = [e for e in by_id.values() if e.id in keep]
        # a zone in scope, or one a kept box supplies or exhausts
        result.zones = [
            z
            for z in zones.values()
            if result.scope is None
            or z.id in inside
            or any(r.id in keep for r in (*z.supply, *z.exhaust))
        ]
        result.roots = _roots(result.equipment)
        for c in colls.values():
            # where a loop's members are in several buildings (a campus loop),
            # each is shown with its building in front
            home = {
                m.id: by_id[m.id].building
                for m in c.members
                if m.id in by_id and by_id[m.id].building and by_id[m.id].building.id in real
            }
            c.spans = mixes(b.id for b in home.values() if b)
            c.member_names = [
                with_building(m.name, home[m.id].code, home[m.id].name)
                if c.spans and home.get(m.id)
                else m.name
                for m in c.members
            ]
            if c.is_loop:
                joints = {v.id for s in c.supplied_by for v in s["via"]}
                c.sources = [m.id for m in c.members if m.id in producers or m.id in joints]
        shown = [c for c in colls.values() if c.id in keep_colls]
        result.collections = sorted(shown, key=lambda c: (c.is_loop, c.name))
        if points:
            cur.execute(
                """
                select e.id::text, e.name, b.curie,
                       coalesce(b.label, replace(b.local_name, '_', ' ')),
                       coalesce(p.equipment_id, p.location_id, p.collection_id)::text,
                       case when p.equipment_id is not null then 'equipment'
                            when p.collection_id is not null then 'collection'
                            else 'location' end,
                       cp.name, c.label, p.unit,
                       le.id::text, le.name, lb.curie, coalesce(lb.label, lb.local_name)
                from point p
                join entity e on e.id = p.id
                join brick_class b on b.iri = e.brick_class
                left join connection_point cp on cp.id = p.connection_point_id
                left join connection c on c.id = cp.connection_id
                left join entity le on le.id = p.located_in
                left join brick_class lb on lb.iri = le.brick_class
                where e.origin <> 'operator-removed'
                  and (p.equipment_id is not null or p.collection_id is not null or %(all)s
                       or p.location_id::text = any(%(inside)s))
                order by e.name
                """,
                {
                    "all": result.scope is None,
                    "inside": list(inside) if result.scope is not None else [],
                },
            )
            for row in cur.fetchall():
                pid, name, curie, label, owner, owner_kind, source, device, unit = row[:9]
                if owner_kind == "equipment" and owner not in keep:
                    continue
                if owner_kind == "collection" and owner not in keep_colls:
                    continue
                point = Point(
                    pid,
                    name,
                    curie,
                    label,
                    owner,
                    owner_kind,
                    source,
                    device,
                    unit,
                )
                if row[9]:
                    point.located_in = Ref(row[9], row[10], row[11], "location", row[12])
                result.points.append(point)
    conn.rollback()
    return result


def _exhaust_side(e: Equipment) -> bool:
    """A space feeds it: an exhaust or return box."""
    return any(f.kind == "location" for f in e.fed_by)


def _roots(equipment: list[Equipment]) -> list[str]:
    """Where a top-down tree starts: equipment that is nobody's part and that
    no equipment feeds. The exhaust side reads the other way: air goes room →
    exhaust box → fan, so the fan is the top and its boxes sit under it. An
    exhaust box (a space feeds it) that feeds equipment in scope is shown
    under that equipment and is not a root; a fan fed only by such boxes is
    one. A loop with no such start (tower feeds chiller feeds tower) still has
    to be reachable, so anything the roots do not reach becomes a root too, by
    name."""
    by_id = {e.id: e for e in equipment}

    def exhaust_feeder(r: Ref) -> bool:
        return r.kind == "equipment" and r.id in by_id and _exhaust_side(by_id[r.id])

    def feeds_in_scope(e: Equipment) -> bool:
        return any(f.kind == "equipment" and f.id in by_id for f in e.feeds)

    roots = [
        e.id
        for e in equipment
        if e.part_of is None
        and not any(f.kind == "equipment" and not exhaust_feeder(f) for f in e.fed_by)
        and not (_exhaust_side(e) and feeds_in_scope(e))
    ]
    seen: set[str] = set()

    def walk(eid: str) -> None:
        stack = [eid]
        while stack:
            x = stack.pop()
            if x in seen or x not in by_id:
                continue
            seen.add(x)
            e = by_id[x]
            stack.extend(r.id for r in (*e.parts, *e.feeds) if r.kind == "equipment")
            stack.extend(r.id for r in e.fed_by if exhaust_feeder(r))

    for r in roots:
        walk(r)
    for e in equipment:  # already ordered by name
        if e.id not in seen:
            roots.append(e.id)
            walk(e.id)
    return roots


def add_equipment(
    conn: psycopg.Connection,
    name: str,
    brick_class: str = "brick:Equipment",
    part_of: str | None = None,
    fed_by: str | None = None,
    located_in: str | None = None,
    on: list[str] | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    metered_only: bool = False,
) -> EditResult:
    """A new equipment. `part_of` makes it a part of another equipment
    (hasPart), `fed_by` puts it downstream of one (feeds); neither makes it
    a top-level equipment — a plant. `on` names the loops it is on (what it
    is fed with: the hot water loop, an air loop). `located_in` is where it
    physically is; left out, it is not set: being fed by a plant in a
    building says nothing about where the box hangs, and nothing is guessed.

    `metered_only` is for what a meter measures that is not mechanical
    equipment — an MRI, a transformer, a breaker panel. It is equipment all
    the same (it takes a Historian ID, and a meter measures it), made in
    Utilities and left out of Mechanical: no parts, no feeds,
    no loops."""
    name = name.strip()
    result = EditResult(action="create")
    if not name:
        result.problems.append("name is empty")
        return _finish(conn, result, commit)
    if part_of and fed_by:
        result.problems.append("give part_of or fed_by, not both: add the other link afterwards")
        return _finish(conn, result, commit)
    if metered_only and (part_of or fed_by or on):
        result.problems.append(
            "what only a meter measures has no parts, feeds or loops: "
            "build it in Mechanical if it has"
        )
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            iri, curie, _ = _class(cur, brick_class)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        if metered_only:
            cur.execute(
                "with recursive mt as (select iri from brick_class where curie = 'brick:Meter' "
                "union select s.class_iri from brick_subclass s join mt on s.parent_iri = mt.iri) "
                "select 1 from mt where iri = %s",
                (iri,),
            )
            if cur.fetchone():
                result.problems.append(f"{curie} is a meter: add it as a meter")
                return _finish(conn, result, commit)
        location_id = None
        if located_in:
            location_id, _, _ = _resolve(cur, located_in)
        parent_id = parent_name = None
        if part_of or fed_by:
            parent_id, parent_name, _ = _resolve(
                cur, part_of or fed_by or "", kinds=_EQ, near=location_id
            )
        cur.execute(
            "insert into entity (kind, brick_class, name, origin, name_origin) "
            "values ('equipment', %s, %s, 'operator', 'operator') returning id::text",
            (iri, name),
        )
        eid = cur.fetchone()[0]
        cur.execute(
            "insert into equipment (id, location_id, metered_only) values (%s, %s, %s)",
            (eid, location_id, metered_only),
        )
        result.after = {"name": name, "class": curie, "location_id": location_id}
        if metered_only:
            result.after["metered_only"] = True
        if parent_id:
            predicate = "hasPart" if part_of else "feeds"
            stored = part_predicate(cur, parent_id) if part_of else predicate
            cur.execute(
                "insert into relationship (subject_id, predicate, object_id, source_system) "
                "values (%s, %s, %s, %s)",
                (parent_id, stored, eid, OPERATOR),
            )
            result.after[predicate] = {"from": parent_name}
        loops = [
            _resolve(cur, ref, kinds=_COLL, near=location_id) for ref in dict.fromkeys(on or [])
        ]
        for loop_id, _, _ in loops:
            cur.execute(
                "insert into relationship (subject_id, predicate, object_id, source_system) "
                "values (%s, 'rec:includes', %s, %s)",
                (loop_id, eid, OPERATOR),
            )
        if loops:
            result.after["on"] = [loop_name for _, loop_name, _ in loops]
        _log(cur, eid, "create", {}, result.after, by, note)
        result.target = Sample(eid, name, curie)
    return _finish(conn, result, commit)


def add_collection(
    conn: psycopg.Connection,
    name: str,
    brick_class: str,
    part_of: str | None = None,
    located_in: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """A new loop or system — a Brick Collection class: Chilled Water Loop,
    Hot Water Loop, Air Loop; Chilled Water System, Heat Recovery Hot Water
    System. `part_of` puts a loop under its system. `located_in` is the
    building (or site) it belongs to."""
    name = name.strip()
    result = EditResult(action="create")
    if not name:
        result.problems.append("name is empty")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            iri, curie, _ = _class(cur, brick_class, "Collection")
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        location_id = _resolve(cur, located_in)[0] if located_in else None
        parent = _resolve(cur, part_of, kinds=_COLL, near=location_id) if part_of else None
        cur.execute(
            "insert into entity (kind, brick_class, name, origin, name_origin) "
            "values ('collection', %s, %s, 'operator', 'operator') returning id::text",
            (iri, name),
        )
        cid = cur.fetchone()[0]
        cur.execute("insert into collection (id, location_id) values (%s, %s)", (cid, location_id))
        result.after = {"name": name, "class": curie, "location_id": location_id}
        if parent:
            cur.execute(
                "insert into relationship (subject_id, predicate, object_id, source_system) "
                "values (%s, 'rec:includes', %s, %s)",
                (parent[0], cid, OPERATOR),
            )
            result.after["hasPart"] = {"from": parent[1]}
        _log(cur, cid, "create", {}, result.after, by, note)
        result.target = Sample(cid, name, curie)
    return _finish(conn, result, commit)


def set_equipment(
    conn: psycopg.Connection,
    target: str,
    brick_class: str | None = None,
    located_in: str | None = None,
    clear_location: bool = False,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Change what an equipment (or a loop or system) is — its Brick class —
    or where it is. Renaming is `rename`; what it feeds, and what is on a
    loop, is `relate`."""
    result = EditResult(action="set_equipment")
    with conn.cursor() as cur:
        eid, name, curie = _resolve(cur, target, kinds=_EQ_OR_COLL)
        is_collection = _kind(cur, eid) == "collection"
        table = "collection" if is_collection else "equipment"
        result.target = Sample(eid, name, curie)
        if brick_class is not None:
            try:
                want = "Collection" if is_collection else "Equipment"
                iri, new_curie, _ = _class(cur, brick_class, want)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
            if new_curie != curie:
                cur.execute("update entity set brick_class = %s where id = %s", (iri, eid))
                _restate_parts(cur, eid)
                _log(cur, eid, "set_class", {"class": curie}, {"class": new_curie}, by, note)
                result.before["class"], result.after["class"] = curie, new_curie
                result.target = Sample(eid, name, new_curie)
        if located_in is not None or clear_location:
            cur.execute(
                f"select q.location_id::text, e.name from {table} q "  # noqa: S608
                "left join entity e on e.id = q.location_id where q.id = %s",
                (eid,),
            )
            old_id, old_name = cur.fetchone() or (None, None)
            new_id = new_name = None
            if located_in is not None and not clear_location:
                new_id, new_name, _ = _resolve(cur, located_in)
            if new_id != old_id:
                cur.execute(
                    f"insert into {table} (id, location_id) values (%s, %s) "  # noqa: S608
                    "on conflict (id) do update set location_id = excluded.location_id",
                    (eid, new_id),
                )
                before, after = {"located_in": old_name}, {"located_in": new_name}
                _log(cur, eid, "set_location", before, after, by, note)
                result.before.update(before)
                result.after.update(after)
        if not result.after:
            result.problems.append("nothing to change")
    return _finish(conn, result, commit)


_PLANTS = """
    with recursive pl as (
        select iri from brick_class where curie = 'brick:Plant'
        union
        select s.class_iri from brick_subclass s join pl on s.parent_iri = pl.iri
    )
    select iri from pl"""


def part_predicate(cur: psycopg.Cursor, subject_id: str) -> str:
    """How Brick says `subject` has this member: rec:includes when the subject
    groups things (a loop, a system, a plant), brick:hasPart when it is an
    equipment made of other equipment (an air handler and its fans)."""
    cur.execute(
        f"select e.kind = 'collection' or e.brick_class in ({_PLANTS}) "  # noqa: S608
        "from entity e where e.id = %s",
        (subject_id,),
    )
    row = cur.fetchone()
    return INCLUDES if row and row[0] else PART


def _restate_parts(cur: psycopg.Cursor, subject_id: str) -> None:
    """After a class change: a subject that became (or stopped being) a plant
    says its members the other way."""
    want = part_predicate(cur, subject_id)
    cur.execute(
        "update relationship set predicate = %s "
        "where subject_id = %s and predicate = any(%s) and predicate <> %s",
        (want, subject_id, list(PARTS), want),
    )


def _reaches(cur: psycopg.Cursor, start: str, goal: str, predicate: str) -> bool:
    """Is `goal` downstream of `start` along `predicate`? `hasPart` follows
    both ways of saying part-of."""
    cur.execute(
        """
        with recursive down as (
            select object_id from relationship
            where subject_id = %(s)s and predicate = any(%(p)s)
            union
            select r.object_id from relationship r join down d on r.subject_id = d.object_id
            where r.predicate = any(%(p)s)
        )
        select 1 from down where object_id = %(g)s limit 1
        """,
        {"s": start, "g": goal, "p": list(PARTS) if predicate == PART else [predicate]},
    )
    return cur.fetchone() is not None


def _is_meter(cur: psycopg.Cursor, entity_id: str) -> bool:
    cur.execute(
        """
        with recursive mt as (
            select iri from brick_class where curie = 'brick:Meter'
            union
            select s.class_iri from brick_subclass s join mt on s.parent_iri = mt.iri
        )
        select 1 from entity where id = %s and brick_class in (select iri from mt)
        """,
        (entity_id,),
    )
    return cur.fetchone() is not None


def _link_kinds(cur: psycopg.Cursor, predicate: str, subject: str, obj: str):
    """Resolve both ends of a link and say, in words, if the two kinds cannot
    be linked that way. -> ((id, name, curie, kind), (id, name, curie, kind), problem)"""
    s = _resolve(cur, subject, kinds=_ANY)
    o = _resolve(cur, obj, kinds=_ANY)
    sk, ok = _kind(cur, s[0]), _kind(cur, o[0])
    problem = None
    ends = ((s, sk), (o, ok))
    meter = next((e for e, k in ends if k == "equipment" and _is_meter(cur, e[0])), None)
    if meter:
        # Mechanical leaves meters out, so a link written here would never be
        # seen: a meter's links (what it measures, its submeters) are Utilities'
        problem = (
            f"{meter[1]} is a meter: Mechanical does not show meters. Link it on "
            "Utilities instead (meter_link: what it measures, or hasSubMeter)"
        )
    elif predicate == "feeds":
        if "collection" in (sk, ok):
            c = s if sk == "collection" else o
            problem = (
                f"{c[1]} is a loop or system, not equipment: equipment is put on it "
                "(hasPart), it does not feed or get fed"
            )
        elif sk == ok == "location":
            problem = f"{s[1]} and {o[1]} are both spaces: a space feeds equipment, not a space"
        elif "location" in (sk, ok):
            # rooms are linked once, on the zone: a box with a zone has no rooms of its own
            box, space = (s, o) if sk == "equipment" else (o, s)
            zone = None if is_zone(cur, space[0]) else zone_of(cur, box[0])
            if zone:
                problem = (
                    f"{box[1]} is on {zone[1]}: a zone holds the rooms, "
                    f"so add {space[1]} to {zone[1]} instead"
                )
    elif sk == ok == "location":
        # the one part-of between spaces that is a link: a zone and its rooms
        # (a room's floor is its place in the tree, not a link)
        if not is_zone(cur, s[0]):
            problem = f"{s[1]} is not an HVAC zone: only a zone has rooms as parts"
        elif is_zone(cur, o[0]):
            problem = f"{o[1]} is a zone too: a zone holds rooms, not zones"
    elif sk == "location" or ok == "location":
        problem = "a space is not a part of equipment or of a loop: use feeds"
    elif sk == "equipment" and ok == "collection":
        problem = f"{o[1]} is a loop or system: put {s[1]} on it, not the other way round"
    return (*s, sk), (*o, ok), problem


def relate(
    conn: psycopg.Connection,
    subject: str,
    predicate: str,
    obj: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    medium: str | None = None,
    _keep: bool = False,
) -> EditResult:
    """One link.

    `medium`, on a `feeds` link only: what flows along it, as a medium of
    ASHRAE 223 (`Fluid-Air`, or its label `air`; `s223_mediums` lists them).

    `subject feeds obj`: equipment to equipment, equipment to a space (a
    supply box and its rooms), or a space to equipment (a room and its
    exhaust box). Never space to space.

    `subject hasPart obj`: an equipment and its part (a part has one whole);
    a loop and an equipment on it (an equipment may be on several loops); a
    system and its loop (a loop has one system)."""
    result = EditResult(action="relate")

    def _finish(conn, result, commit):  # noqa: ANN001 - `_keep`: a step of a larger edit
        return result if _keep else _edit_finish(conn, result, commit)

    if predicate == INCLUDES:
        predicate = PART
    if predicate not in PREDICATES:
        result.problems.append(f"unknown relationship {predicate!r}: use feeds or hasPart")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        (sid, sname, scurie, skind), (oid, oname, ocurie, okind), problem = _link_kinds(
            cur, predicate, subject, obj
        )
        result.target = Sample(sid, sname, scurie)
        result.after = {predicate: {"id": oid, "name": oname, "class": ocurie}}
        if problem:
            result.problems.append(problem)
            return _finish(conn, result, commit)
        if sid == oid:
            result.problems.append(f"{sname} cannot {_verb(predicate)} itself")
            return _finish(conn, result, commit)
        medium_iri = None
        if medium:
            if predicate != "feeds":
                result.problems.append("only a feeds link has a medium")
                return _finish(conn, result, commit)
            try:
                medium_iri, medium_id, _ = _medium(cur, medium)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
            result.after[predicate]["medium"] = medium_id
        said = list(PARTS) if predicate == PART else [predicate]
        cur.execute(
            "select 1 from relationship where subject_id = %s and predicate = any(%s) "
            "and object_id = %s",
            (sid, said, oid),
        )
        if cur.fetchone():
            result.problems.append(f"{sname} already {_verb(predicate, True)} {oname}")
            return _finish(conn, result, commit)
        if predicate == "feeds" and "location" in (skind, okind):
            box, space = (sid, oid) if skind == "equipment" else (oid, sid)
            bname = sname if skind == "equipment" else oname
            if is_zone(cur, space):
                other = zone_of(cur, box)
                if other:
                    result.problems.append(f"{bname} is already on {other[1]}: a box has one zone")
                    return _finish(conn, result, commit)
                cur.execute(
                    """
                    select count(*) from relationship r
                    join entity x on x.id = case when r.subject_id = %(b)s then r.object_id
                                                 else r.subject_id end
                    where r.predicate = 'feeds' and %(b)s in (r.subject_id, r.object_id)
                      and x.kind = 'location'
                    """,
                    {"b": box},
                )
                rooms = cur.fetchone()[0]
                if rooms:
                    result.problems.append(
                        f"{bname} is linked to {rooms} room{'s' if rooms != 1 else ''} "
                        "directly: move them to the zone (add_zone does it), or remove "
                        "those links first"
                    )
                    return _finish(conn, result, commit)
        if predicate == "hasPart" and skind == okind == "location":
            pass  # a room may be in two zones (an open area two boxes share)
        elif predicate == "hasPart" and skind == okind:
            # an equipment's part has one whole; a loop has one system. (An
            # equipment on a loop is neither: it may be on several.)
            cur.execute(
                "select e.name from relationship r join entity e on e.id = r.subject_id "
                "where r.predicate = any(%s) and r.object_id = %s and e.kind = %s",
                (list(PARTS), oid, skind),
            )
            whole = cur.fetchone()
            if whole:
                result.problems.append(
                    f"{oname} is already a part of {whole[0]}: remove that link first"
                )
                return _finish(conn, result, commit)
            if _reaches(cur, oid, sid, "hasPart"):
                result.problems.append(f"{sname} is itself a part of {oname}")
                return _finish(conn, result, commit)
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system, medium) "
            "values (%s, %s, %s, %s, %s)",
            (
                sid,
                part_predicate(cur, sid) if predicate == PART else predicate,
                oid,
                OPERATOR,
                medium_iri,
            ),
        )
        if predicate == PART and skind == okind == "location":
            _place_zone(cur, sid)
        _log(cur, sid, "relate", {}, result.after, by, note)
    return _finish(conn, result, commit)


def _medium(cur: psycopg.Cursor, medium: str) -> tuple[str, str, str]:
    from plenum.ops.s223 import resolve_medium
    from plenum.s223.load import ensure_loaded

    ensure_loaded(cur.connection)
    return resolve_medium(cur, medium)


def set_medium(
    conn: psycopg.Connection,
    subject: str,
    obj: str,
    medium: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Say what flows along one `subject feeds obj` link, or with `medium`
    None take that away. `medium` is a medium of ASHRAE 223, by the
    standard's name (`Fluid-Air`, `Water-ChilledWater`) or its label (`air`,
    `chilled water`); `s223_mediums` lists them. It is what a person knows
    about the link: Plenum never works one out. The published `serves` table
    carries it where every link of a chain has the same one."""
    result = EditResult(action="set_medium")
    with conn.cursor() as cur:
        sid, sname, scurie = _resolve(cur, subject, kinds=_ANY)
        oid, oname, ocurie = _resolve(cur, obj, kinds=_ANY)
        result.target = Sample(sid, sname, scurie)
        cur.execute(
            "select m.local_name from relationship r left join s223_class m on m.iri = r.medium "
            "where r.subject_id = %s and r.predicate = 'feeds' and r.object_id = %s for update "
            "of r",
            (sid, oid),
        )
        row = cur.fetchone()
        if row is None:
            result.problems.append(f"{sname} does not feed {oname}: add the link first")
            return _finish(conn, result, commit)
        link = {"id": oid, "name": oname, "class": ocurie}
        result.before = {"feeds": {**link, "medium": row[0]}}
        iri = medium_id = None
        if medium:
            try:
                iri, medium_id, _ = _medium(cur, medium)
            except ValueError as exc:
                result.problems.append(str(exc))
                return _finish(conn, result, commit)
        result.after = {"feeds": {**link, "medium": medium_id}}
        if medium_id == row[0]:
            result.notes.append("no change")
            return _finish(conn, result, commit)
        cur.execute(
            "update relationship set medium = %s where subject_id = %s and predicate = 'feeds' "
            "and object_id = %s",
            (iri, sid, oid),
        )
        _log(cur, sid, "set_medium", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def connect_loops(
    conn: psycopg.Connection,
    loop: str,
    supplied_by: str,
    via: str | list[str],
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    direction: str | None = None,
) -> EditResult:
    """Join a loop to the loop that supplies it (0.43.0): a building's chilled
    water loop to the campus loop, across a heat exchanger or directly. Brick
    joins two loops through equipment on both, never a loop feeding a loop, so
    `via` (the heat exchanger, or the equipment the campus water enters
    through: the building's pumps or valve) is put on both loops. Which loop
    supplies which is worked out from what is on them (the side with the
    chillers or the plant); the result says so, and notes when that reads the
    other way from `supplied_by`.

    `direction` (0.45.0) states it instead, and is stored: `supplied_by`
    (`loop` takes its water from the other), `supplies` (the other way),
    `both` (each supplies the other: a building with its own plant that
    feeds the campus loop and takes from it). Left out, nothing is stated
    and it is worked out; `set_loop_direction` changes it later."""
    result = EditResult(action="connect_loops")
    joints = [via] if isinstance(via, str) else list(via)
    if direction is not None and direction not in DIRECTIONS:
        result.problems.append(
            f"direction is one of {', '.join(DIRECTIONS)}, or left out to work it out"
        )
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            lid, lname, lcurie = _resolve(cur, loop, kinds=_COLL)
            sid, sname, scurie = _resolve(cur, supplied_by, kinds=_COLL)
            vias = [_resolve(cur, v, kinds=_EQ, near=lid) for v in joints if v.strip()]
        except (ValueError, Ambiguous) as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(lid, lname, lcurie)
        result.after = {"loop": lname, "supplied_by": sname, "via": [v[1] for v in vias]}
        if not vias:
            result.problems.append(
                "name the equipment that joins them: the heat exchanger, or the pumps or "
                "valve the supplying loop's water enters through"
            )
        elif lid == sid:
            result.problems.append(f"{lname} cannot supply itself")
        loops = _kinds(cur, {lcurie, scurie})
        for cid, cname, curie in ((lid, lname, lcurie), (sid, sname, scurie)):
            if _kind(cur, cid) != "collection" or "Loop" not in loops.get(curie, set()):
                result.problems.append(f"{cname} is a system, not a loop: join loops")
        if not result.problems and _family(loops.get(lcurie, set())) is None:
            result.problems.append(
                f"{lname} carries no water medium Plenum can tell (an air loop, or a "
                "loop of no water type): give it a Chilled, Hot or Condenser Water Loop type"
            )
        if result.problems:
            return _finish(conn, result, commit)
        added = 0
        for vid, vname, _ in vias:
            for cid, cname in ((sid, sname), (lid, lname)):
                cur.execute(
                    "select 1 from relationship where subject_id = %s and object_id = %s "
                    "and predicate = any(%s)",
                    (cid, vid, list(PARTS)),
                )
                if cur.fetchone():
                    continue
                one = relate(conn, cid, PART, vid, by=by, note=note, commit=False, _keep=True)
                if one.problems:
                    result.problems += [f"{vname} on {cname}: {p}" for p in one.problems]
                    return _finish(conn, result, commit)
                added += 1
        result.after["links_added"] = added
        if direction is not None:
            changed = _state_direction(cur, lid, sid, direction, by)
            result.after["direction"] = direction
            if changed:
                _log(cur, lid, "set_loop_direction", {}, {"direction": direction}, by, note)
        if not added and (direction is None or not changed):
            result.notes.append(f"{lname} and {sname} were already joined that way")
    if not result.problems and added and direction is None:
        # read it back the way Mechanical will show it
        pairs = {(up, down) for up, down, _ in _supply_pairs_now(conn)}
        if (lid, sid) in pairs and (sid, lid) in pairs:
            result.notes.append(f"stated earlier: {lname} and {sname} supply each other")
        elif (lid, sid) in pairs:
            result.notes.append(
                f"Plenum reads {lname} as the supplying side: it has the producing "
                "equipment (a chiller or a plant) or reaches more buildings. If that is "
                "wrong, state the direction (direction='supplied_by', or 'both')"
            )
        elif (sid, lid) not in pairs:
            result.notes.append(
                "joined; neither loop has a chiller or plant on it and they reach as many "
                "buildings, so Plenum does not say which supplies which: state it with "
                "direction='supplied_by'"
            )
    return _finish(conn, result, commit)


def _state_direction(
    cur: psycopg.Cursor, loop_id: str, other_id: str, direction: str | None, by: str | None
) -> bool:
    """Store (or with None clear) the stated direction of a pair. -> changed"""
    cur.execute(
        "select supplier_id::text, supplied_id::text, both_ways from loop_supply "
        "where least(supplier_id, supplied_id) = least(%(a)s::uuid, %(b)s::uuid) "
        "and greatest(supplier_id, supplied_id) = greatest(%(a)s::uuid, %(b)s::uuid)",
        {"a": loop_id, "b": other_id},
    )
    row = cur.fetchone()
    if direction is None:
        if row is None:
            return False
        cur.execute("delete from loop_supply where supplier_id = %s and supplied_id = %s", row[:2])
        return True
    up, down = (other_id, loop_id) if direction in ("supplied_by", "both") else (loop_id, other_id)
    want = (up, down, direction == "both")
    if row is not None and (tuple(row) == want or (row[2] and want[2])):
        return False
    if row is not None:
        cur.execute("delete from loop_supply where supplier_id = %s and supplied_id = %s", row[:2])
    cur.execute(
        "insert into loop_supply (supplier_id, supplied_id, both_ways, stated_by) "
        "values (%s, %s, %s, %s)",
        (*want, by),
    )
    return True


def _direction_words(lname: str, oname: str, row: tuple[str, str, bool] | None, lid: str) -> str:
    if row is None:
        return "worked out"
    if row[2]:
        return f"both ways: {lname} and {oname} supply each other"
    return f"{oname} supplies {lname}" if row[1] == lid else f"{lname} supplies {oname}"


def set_loop_direction(
    conn: psycopg.Connection,
    loop: str,
    other: str,
    direction: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Say which way the water goes between two joined loops (0.45.0):
    `supplied_by` (`loop` takes its water from `other`), `supplies` (the
    other way) or `both` (each supplies the other: a building plant that
    feeds the campus loop and takes from it). A stated direction wins over
    what Plenum works out. `direction` None (or `worked_out`) takes the
    statement away, and Plenum works it out again. The two loops must
    already be joined (`connect_loops`)."""
    result = EditResult(action="set_loop_direction")
    if direction in ("", "worked_out", "auto"):
        direction = None
    if direction is not None and direction not in DIRECTIONS:
        result.problems.append(
            f"direction is one of {', '.join(DIRECTIONS)}, or worked_out to clear it"
        )
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            lid, lname, lcurie = _resolve(cur, loop, kinds=_COLL)
            oid, oname, _ = _resolve(cur, other, kinds=_COLL)
        except (ValueError, Ambiguous) as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(lid, lname, lcurie)
        if lid == oid:
            result.problems.append(f"{lname} cannot supply itself")
            return _finish(conn, result, commit)
        cur.execute(
            "select count(*) from relationship a join relationship b on b.object_id = a.object_id "
            "where a.subject_id = %s and b.subject_id = %s and a.predicate = any(%s) "
            "and b.predicate = any(%s)",
            (lid, oid, list(PARTS), list(PARTS)),
        )
        if not cur.fetchone()[0]:
            result.problems.append(
                f"{lname} and {oname} are not joined: join them first (connect_loops), "
                "across the equipment both are on"
            )
            return _finish(conn, result, commit)
        was = stated_directions(cur).get(frozenset((lid, oid)))
        result.before = {"direction": _direction_words(lname, oname, was, lid)}
        changed = _state_direction(cur, lid, oid, direction, by)
        now = stated_directions(cur).get(frozenset((lid, oid)))
        result.after = {"direction": _direction_words(lname, oname, now, lid)}
        if not changed:
            result.notes.append("no change")
            return _finish(conn, result, commit)
        _log(cur, lid, "set_loop_direction", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def _supply_pairs_now(conn: psycopg.Connection) -> list[tuple[str, str, list[str]]]:
    """Which loop supplies which, as Mechanical works it out, in this
    transaction (before a commit)."""
    with conn.cursor() as cur:
        cur.execute(
            "select r.subject_id::text, r.object_id::text from relationship r "
            "join entity s on s.id = r.subject_id join entity o on o.id = r.object_id "
            "where r.predicate = any(%s) and s.kind = 'collection' and o.kind = 'equipment'",
            (list(PARTS),),
        )
        members: dict[str, set[str]] = {}
        for c, e in cur.fetchall():
            members.setdefault(c, set()).add(e)
        cur.execute(
            "select e.id::text, b.curie from entity e join brick_class b on b.iri = e.brick_class "
            "where e.id = any(%s::uuid[])",
            (list({*members, *(x for m in members.values() for x in m)}),),
        )
        curie = dict(cur.fetchall())
        kinds = _kinds(cur, {curie[c] for c in members if c in curie})
        family = {c: _family(kinds.get(curie.get(c, ""), set())) for c in members}
        producers = _producers(
            cur, {e: curie[e] for m in members.values() for e in m if e in curie}
        )
        cur.execute(
            "select q.id::text, la.ancestor_id::text from equipment q "
            "join location_ancestor la on la.location_id = q.location_id "
            "join entity a on a.id = la.ancestor_id join brick_class b on b.iri = a.brick_class "
            "where b.curie in ('rec:Building', 'rec:Hospital') "
            "union select q.id::text, q.location_id::text from equipment q "
            "join entity a on a.id = q.location_id join brick_class b on b.iri = a.brick_class "
            "where b.curie in ('rec:Building', 'rec:Hospital')"
        )
        home = dict(cur.fetchall())
        stated = stated_directions(cur)
    spans = {c: len({home[e] for e in m if e in home}) for c, m in members.items()}
    return supply_pairs(members, family, producers, spans, stated)


def unrelate(
    conn: psycopg.Connection,
    subject: str,
    predicate: str,
    obj: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take one `feeds` or `hasPart` link away. Neither end is removed."""
    result = EditResult(action="unrelate")
    if predicate == INCLUDES:
        predicate = PART
    if predicate not in PREDICATES:
        result.problems.append(f"unknown relationship {predicate!r}: use feeds or hasPart")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        sid, sname, scurie = _resolve(cur, subject, kinds=_ANY)
        oid, oname, ocurie = _resolve(cur, obj, kinds=_ANY)
        result.target = Sample(sid, sname, scurie)
        result.before = {predicate: {"id": oid, "name": oname, "class": ocurie}}
        cur.execute(
            "delete from relationship where subject_id = %s and predicate = any(%s) "
            "and object_id = %s",
            (sid, list(PARTS) if predicate == PART else [predicate], oid),
        )
        if cur.rowcount == 0:
            result.problems.append(f"{sname} does not {_verb(predicate)} {oname}")
            return _finish(conn, result, commit)
        if predicate == PART and is_zone(cur, sid):
            _place_zone(cur, sid)
        _log(cur, sid, "unrelate", result.before, {}, by, note)
    return _finish(conn, result, commit)


def remove_mechanical(
    conn: psycopg.Connection,
    target: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take an equipment, a loop or a system out of the model. `target` may
    be `Building/Name`. An equipment's points go with it; its parts, what it
    fed and what was on a loop stay, each without that link."""
    from plenum.ops.edit import remove

    with conn.cursor() as cur:
        try:
            eid, name, curie = _resolve(cur, target, kinds=_EQ_OR_COLL)
        except ValueError as exc:
            conn.rollback()
            result = EditResult(action="remove")
            result.problems.append(str(exc))
            return result
        cur.execute(
            "select count(*) from relationship where subject_id = %s or object_id = %s", (eid, eid)
        )
        links = cur.fetchone()[0]
    conn.rollback()
    result = remove(conn, eid, by=by, note=note, commit=commit)
    result.before["links"] = links
    return result


def _verb(predicate: str, third_person: bool = False) -> str:
    if predicate == "feeds":
        return "feeds" if third_person else "feed"
    return "has as a part" if third_person else "have as a part"


@dataclass
class FedByResult(Result):
    """What feeds a room or an equipment, and what it feeds.

    `chains` read upward: each starts with what feeds the target directly
    and ends at a source nothing feeds — [VAV-201, AHU-1, Chiller Plant]. An
    AHU fed by two plants gives two chains. `feeds` read downward the same
    way and stop at the first space: a room's exhaust path is [EAV-201,
    EF-1]. A room on an HVAC zone is fed through it, and the zone is in the
    chain: [Zone 201, VAV-201, AHU-1]."""

    target: Ref | None = None
    chains: list[list[Ref]] = field(default_factory=list)
    feeds: list[list[Ref]] = field(default_factory=list)
    truncated: bool = False


MAX_CHAINS = 50


def fed_by(conn: psycopg.Connection, target: str) -> FedByResult:
    """Everything upstream of a location or an equipment, and what is
    downstream of it."""
    result = FedByResult()
    with conn.cursor() as cur:
        tid = _resolve(cur, target, kinds=_EQ_OR_LOC)[0]
        result.target = _ref(cur, tid)

        def linked(entity_id: str, upstream: bool) -> list[Ref]:
            mine, other = ("object_id", "subject_id") if upstream else ("subject_id", "object_id")
            cur.execute(
                f"""
                select e.id::text, e.name, b.curie, e.kind, coalesce(b.label, b.local_name)
                from relationship r
                join entity e on e.id = r.{other}
                join brick_class b on b.iri = e.brick_class
                where r.predicate = 'feeds' and r.{mine} = %s
                  and e.origin <> 'operator-removed'
                order by e.name
                """,  # noqa: S608
                (entity_id,),
            )
            return [Ref(*row) for row in cur.fetchall()]

        def zones_of(room_id: str) -> list[Ref]:
            cur.execute(
                """
                select e.id::text, e.name, b.curie, e.kind, coalesce(b.label, b.local_name)
                from relationship r
                join entity e on e.id = r.subject_id
                join brick_class b on b.iri = e.brick_class
                where r.predicate = 'hasPart' and r.object_id = %s
                  and b.curie = any(%s) and e.origin <> 'operator-removed'
                order by e.name
                """,
                (room_id, list(ZONE_CURIES)),
            )
            return [Ref(*row) for row in cur.fetchall()]

        def walk(entity_id: str, path: list[Ref], upstream: bool, out: list[list[Ref]]) -> None:
            if len(out) >= MAX_CHAINS:
                result.truncated = True
                return
            seen = {tid, *(p.id for p in path)}  # a loop ends where it would repeat
            # downstream stops at the first space reached from equipment: what a
            # room is fed by is its own question
            stop = (
                not upstream
                and bool(path)
                and path[-1].kind == "location"
                and not (room and len(path) == 1)  # a room's own zone is on the way
            )
            nxt = [] if stop else [r for r in linked(entity_id, upstream) if r.id not in seen]
            if not path and room:
                # a room is supplied and exhausted through its zone
                nxt += [z for z in zones_of(entity_id) if z.id not in seen]
            if not nxt:
                if path:
                    out.append(path)
                return
            for r in nxt:
                walk(r.id, [*path, r], upstream, out)

        room = result.target.kind == "location" and not is_zone(cur, tid)
        walk(tid, [], True, result.chains)
        walk(tid, [], False, result.feeds)
    conn.rollback()
    return result


@dataclass
class ClassOption:
    curie: str
    label: str
    parent: str | None = None  # the parent class in words, to tell near-twins apart
    own: bool = False  # added by the owner under a Brick class, not Brick's own
    definition: str | None = None  # the ontology's own words for what the class is


@dataclass
class ClassesResult(Result):
    kind: str = "Equipment"
    classes: list[ClassOption] = field(default_factory=list)
    loaded: bool = True  # False: only the seed classes are there; run `plenum brick-load`
    # nothing matched `q` (0.45.0): the nearest classes to use instead, and
    # what to say: there is no such class, or Brick is not loaded
    suggestions: list[ClassOption] = field(default_factory=list)
    message: str | None = None


def brick_classes(
    conn: psycopg.Connection,
    kind: str = "Equipment",
    q: str | None = None,
    limit: int = 60,
    under: str | None = None,
    own_only: bool = False,
) -> ClassesResult:
    """Brick's classes of one kind, to pick from — never typed. `q` matches
    any of its words against the class in words ("chill pl" finds Chiller
    Plant); the shortest names come first, so "chiller" leads with Chiller.
    With nothing typed there is nothing to rank by, so the list is in
    alphabetical order: a list a person reads, not a search result.
    `under` keeps only a class and what descends from it: `brick:Loop` for
    the loops, `brick:System` for the systems. `own_only` lists the names
    the owner added (`own: true` on each), to review them. Each carries the
    ontology's `definition` where it has one: a class is chosen by what it
    means, not by how its name reads. The bare root
    `brick:Point` is never offered: it says nothing about what a point is."""
    result = ClassesResult(kind=kind)
    words = [w for w in (q or "").lower().replace("_", " ").split() if w]
    with conn.cursor() as cur:
        root = None
        if under:
            cur.execute("select resolve_brick_class(%s)", (under,))
            root = cur.fetchone()[0]
            if root is None:
                raise ValueError(f"unknown brick class: {under}")
        cur.execute("select count(*) from brick_class where kind = %s", (kind,))
        result.loaded = cur.fetchone()[0] > 5
        cur.execute(
            """
            select b.curie, coalesce(b.label, b.local_name),
                   (select min(coalesce(p.label, p.local_name))
                    from brick_subclass s join brick_class p on p.iri = s.parent_iri
                    where s.class_iri = b.iri),
                   b.definition
            from brick_class b
            where b.kind = %(kind)s and not b.deprecated
              and b.curie <> 'brick:Point'
              and (not %(own)s or b.curie like 'own:%%')
              and (%(root)s::text is null or b.iri in (
                    with recursive d as (
                        select %(root)s::text as iri
                        union
                        select s.class_iri from brick_subclass s join d on s.parent_iri = d.iri
                    )
                    select iri from d))
              and (select bool_and(
                       lower(replace(coalesce(b.label, ''), '_', ' ')) like '%%' || w || '%%'
                       or lower(replace(b.local_name, '_', ' ')) like '%%' || w || '%%')
                   from unnest(%(words)s::text[]) w) is not false
            order by case when cardinality(%(words)s::text[]) > 0
                          then length(coalesce(b.label, b.local_name)) end,
                     2
            limit %(limit)s
            """,
            {"kind": kind, "words": words, "limit": limit, "root": root, "own": own_only},
        )
        result.classes = [
            ClassOption(c, lb, p, c.startswith("own:"), d) for c, lb, p, d in cur.fetchall()
        ]
        if words and not result.classes:
            if not result.loaded:
                result.message = (
                    f"no {kind.lower()} class matches {q!r}: Brick is not loaded "
                    "(plenum brick-load)"
                )
            else:
                result.suggestions = _nearest_classes(cur, kind, words, root, own_only)
                result.message = f"Brick has no {kind.lower()} class {q.strip()!r}" + (
                    ": the nearest are " + ", ".join(c.label for c in result.suggestions[:5])
                    if result.suggestions
                    else ""
                )
    conn.rollback()
    return result


def _nearest_classes(
    cur: psycopg.Cursor, kind: str, words: list[str], root: str | None, own_only: bool, n: int = 8
) -> list[ClassOption]:
    """The classes nearest to words that match none (0.45.0): those with the
    most of the words, or a word close to one (a typo, a plural), ranked by
    how many and then by the shortest name, so "glycol chiller" leads with
    Chiller, the sensible parent. Then names close to the whole, as typed."""
    import difflib

    cur.execute(
        """
        select b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')),
               (select min(coalesce(p.label, p.local_name))
                from brick_subclass s join brick_class p on p.iri = s.parent_iri
                where s.class_iri = b.iri),
               b.definition
        from brick_class b
        where b.kind = %(kind)s and not b.deprecated and b.curie <> 'brick:Point'
          and (not %(own)s or b.curie like 'own:%%')
          and (%(root)s::text is null or b.iri in (
                with recursive d as (
                    select %(root)s::text as iri
                    union
                    select s.class_iri from brick_subclass s join d on s.parent_iri = d.iri
                )
                select iri from d))
        """,
        {"kind": kind, "root": root, "own": own_only},
    )
    rows = cur.fetchall()

    def close(w: str, x: str) -> bool:
        return w == x or (
            min(len(w), len(x)) >= 4
            and (
                x.startswith(w)
                or w.startswith(x)
                or difflib.SequenceMatcher(None, w, x).ratio() >= 0.8
            )
        )

    scored = []
    for curie, label, parent, definition in rows:
        own = label.lower().replace("_", " ").split()
        hits = sum(1 for w in words if any(close(w, x) for x in own))
        if hits:
            scored.append((-hits, len(label), label, (curie, label, parent, definition)))
    scored.sort()
    picked = [row for *_, row in scored[:n]]
    if len(picked) < n:
        labels = {r[1].lower(): r for r in rows}
        for lb in difflib.get_close_matches(" ".join(words), list(labels), n=n, cutoff=0.6):
            if labels[lb] not in picked:
                picked.append(labels[lb])
    return [ClassOption(c, lb, p, c.startswith("own:"), d) for c, lb, p, d in picked[:n]]
