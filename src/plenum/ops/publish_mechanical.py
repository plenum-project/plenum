"""The mechanical area of a publish: equipment, zones, loops, and what serves what.

Each building's rows are its own equipment (located in it), its HVAC zones
and its loops and systems, with the links between them. An equipment that is
located in no building belongs to no publish: it is counted and named, never
guessed into one.

`serves` is not kept per building. Each building keeps the *nodes* and the
*direct links* it owns (`_serves_node`, `_serves_edge`), and the table is
worked out from every published building's nodes and links each time the
store is loaded. A chain that crosses buildings — a central plant, an air
handler serving the building next door — is therefore right whenever both
are published, whichever was published last, and absent until both are.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from itertools import pairwise
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops import service
from plenum.ops.mechanical import (
    HISTORIAN,
    INCLUDES,
    PART,
    _family,
    _kinds,
    _producers,
    loop_joins,
    stated_directions,
)

NODE, EDGE = "_serves_node", "_serves_edge"  # kept in Postgres; not store tables
PASSES = "*"  # an edge's medium when the edge is not a link of its own


@dataclass
class _Place:
    id: str
    parent: str | None
    name: str
    curie: str
    label: str
    iri: str
    building: str | None = None  # itself, or the building it is inside
    floor: str | None = None  # itself, or the floor it is on
    kind: str = "room"  # site | building | floor | zone | room
    site: str | None = None  # itself, or the nearest site above it (0.49.1)


@dataclass
class _Thing:
    id: str
    name: str
    curie: str
    label: str
    iri: str
    place: str | None  # where it is: a location id
    building: str | None = None


@dataclass
class Unplaced:
    """What is in the mechanical model and in no building, so in no publish."""

    equipment: list[str] = field(default_factory=list)
    zones: list[str] = field(default_factory=list)
    loops: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.equipment) + len(self.zones) + len(self.loops)


@dataclass
class Model:
    scopes: dict[str, core._Scope]  # by building, for the buildings asked for
    counts: dict[str, int]  # by building: equipment, zones, loops and systems
    unplaced: Unplaced


def _places(cur: psycopg.Cursor) -> dict[str, _Place]:
    buildings = set(core._class_set(cur, "rec:Building"))
    levels = set(core._class_set(cur, "rec:Level"))
    sites = set(core._class_set(cur, "rec:Site"))
    cur.execute(
        """
        select l.id::text, l.parent_id::text, e.name, b.curie,
               coalesce(b.label, replace(b.local_name, '_', ' ')), e.brick_class
        from location l join entity e on e.id = l.id
        join brick_class b on b.iri = e.brick_class
        where e.origin <> 'operator-removed'
        """
    )
    places = {r[0]: _Place(*r) for r in cur.fetchall()}
    for p in places.values():
        if p.iri in core.ZONE_CLASSES:
            p.kind = "zone"
        elif p.iri in buildings:
            p.kind = "building"
        elif p.iri in levels:
            p.kind = "floor"
        elif p.iri in sites:
            p.kind = "site"
    for p in places.values():
        seen, at = set(), p
        while at is not None and at.id not in seen:
            seen.add(at.id)
            if at.kind == "floor" and p.floor is None:
                p.floor = at.id
            if at.kind == "building":
                p.building = at.id
                break
            at = places.get(at.parent) if at.parent else None
        if p.building is None and p.kind == "room":
            p.kind = "site"  # above every building: a region, a campus
        seen, at = set(), p
        while at is not None and at.id not in seen and p.site is None:
            seen.add(at.id)
            if at.iri in sites:
                p.site = at.id
            at = places.get(at.parent) if at.parent else None
    return places


def _media(cur: psycopg.Cursor, iris: set[str]) -> dict[str, str | None]:
    """What a loop carries, from its type: the nearest Brick loop class it is
    or is a kind of. `Chilled_Water_Loop` is chilled water; a plain `Loop`,
    or a system, says nothing."""
    out: dict[str, str | None] = {}
    if not iris:
        return out
    cur.execute(
        """
        with recursive up as (
            select iri as start, iri, 0 as depth from brick_class where iri = any(%s)
            union
            select up.start, s.parent_iri, up.depth + 1
            from up join brick_subclass s on s.class_iri = up.iri
        )
        select distinct on (up.start) up.start, b.local_name
        from up join brick_class b on b.iri = up.iri
        where b.curie like 'brick:%%' and b.local_name like '%%\\_Loop'
        order by up.start, up.depth, b.local_name
        """,
        (sorted(iris),),
    )
    for start, local in cur.fetchall():
        out[start] = local[: -len("_Loop")].replace("_", " ").lower() or None
    return out


def load(cur: psycopg.Cursor, building_ids: list[str]) -> Model:
    """The whole mechanical model, sorted by building; rows for those asked."""
    places = _places(cur)
    cur.execute(
        """
        with recursive mt as (
            select iri from brick_class where curie = 'brick:Meter'
            union
            select s.class_iri from brick_subclass s join mt on s.parent_iri = mt.iri
        )
        select e.id::text, e.name, b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')),
               e.brick_class, q.location_id::text
        from equipment q join entity e on e.id = q.id
        join brick_class b on b.iri = e.brick_class
        where not q.metered_only and e.origin <> 'operator-removed'
          and e.brick_class not in (select iri from mt)
        order by e.name, e.id
        """
    )
    equipment = {r[0]: _Thing(*r) for r in cur.fetchall()}
    cur.execute(
        f"""
        select e.id::text, e.name, b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')),
               e.brick_class, c.location_id::text, e.brick_class in ({_LOOPS})
        from entity e join brick_class b on b.iri = e.brick_class
        left join collection c on c.id = e.id
        where e.kind = 'collection' and e.origin <> 'operator-removed'
        order by e.name, e.id
        """  # noqa: S608 - a constant
    )
    loops: dict[str, _Thing] = {}
    is_loop: dict[str, bool] = {}
    for *thing, loop in cur.fetchall():
        loops[thing[0]] = _Thing(*thing)
        is_loop[thing[0]] = bool(loop)
    zones = {
        p.id: _Thing(p.id, p.name, p.curie, p.label, p.iri, p.parent)
        for p in places.values()
        if p.kind == "zone"
    }
    for t in (*equipment.values(), *loops.values(), *zones.values()):
        t.building = places[t.place].building if t.place in places else None
    media = _media(cur, {t.iri for t in loops.values()})

    known = set(equipment) | set(loops) | set(places)
    cur.execute(
        "select r.predicate, r.subject_id::text, r.object_id::text, lower(m.label) "
        "from relationship r left join s223_class m on m.iri = r.medium "
        "where r.predicate = any(%s) order by 1, 2, 3",
        (["feeds", PART, INCLUDES],),
    )
    feeds: list[tuple[str, str]] = []
    # what a person recorded as flowing along a feeds link (0.36.0), in the
    # words of ASHRAE 223's medium: "air", "chilled water"
    recorded: dict[tuple[str, str], str] = {}
    part_of: dict[str, str] = {}  # equipment -> the equipment it is a part of
    system_of: dict[str, str] = {}  # loop -> its system
    members: dict[str, list[str]] = {}  # loop or system -> equipment
    on_loops: dict[str, list[str]] = {}  # equipment -> loops
    zone_rooms: dict[str, list[str]] = {}
    for pred, s, o, medium in cur.fetchall():
        if s not in known or o not in known:
            continue  # an end that is removed, a meter, or metered only
        if pred == "feeds":
            feeds.append((s, o))
            if medium:
                recorded[(s, o)] = medium
        elif s in zones:
            if o in places:
                zone_rooms.setdefault(s, []).append(o)
        elif s in equipment and o in equipment:
            part_of[o] = s
        elif s in loops and o in equipment:
            members.setdefault(s, []).append(o)
            on_loops.setdefault(o, []).append(s)
        elif s in loops and o in loops:
            system_of[o] = s
    supplies: dict[str, str] = {}  # box -> the zone it supplies
    exhausts: dict[str, str] = {}  # box -> the zone it exhausts
    for s, o in feeds:
        if s in equipment and o in zones:
            supplies.setdefault(s, o)
        elif s in zones and o in equipment:
            exhausts.setdefault(o, s)
    fed_zones, feeding_zones = set(supplies.values()), set(exhausts.values())

    # the direct links `serves` is the closure of: (upstream, downstream, side)
    #   E  between two equipment
    #   S  onto the supply side of a space: equipment to a space, a zone to its room
    #   X  off the exhaust side: a space to equipment, a room to its zone
    edges: list[tuple[str, str, str]] = []
    made: set[tuple[str, str]] = set()  # a zone and its room: not a link anyone recorded
    for s, o in feeds:
        if s in equipment and o in equipment:
            edges.append((s, o, "E"))
        elif s in equipment and o in places:
            edges.append((s, o, "S"))
        elif s in places and o in equipment:
            edges.append((s, o, "X"))
    for z, rooms in zone_rooms.items():
        for room in rooms:
            if z in fed_zones:
                edges.append((z, room, "S"))
                made.add((z, room))
            if z in feeding_zones:
                edges.append((room, z, "X"))
                made.add((room, z))
    linked = {n for s, o, _ in edges for n in (s, o)}

    def building_of(node: str) -> str | None:
        if node in equipment:
            return equipment[node].building
        return places[node].building if node in places else None

    def where(node: str) -> str | None:
        return loops[node].building if node in loops else building_of(node)

    # a loop placed on a site (0.43.0): a campus loop, above its buildings. It
    # is published once, with no building, by every building it reaches
    on_site = {
        lid
        for lid, t in loops.items()
        if not t.building and t.place in places and places[t.place].kind == "site"
    }
    reaches = {
        lid: {equipment[m].building for m in members.get(lid, []) if equipment[m].building}
        for lid in loops
    }
    # which loop supplies which, worked out the way Mechanical shows it
    loop_kinds = _kinds(cur, {loops[lid].curie for lid in loops if is_loop[lid]})
    family = {
        lid: _family(loop_kinds.get(loops[lid].curie, set())) for lid in loops if is_loop[lid]
    }
    producers = _producers(cur, {m: equipment[m].curie for ms in members.values() for m in ms})
    # loop -> (its supplier, the joints, stated, both ways). A direction a person
    # stated wins (0.45.0); a join both ways gives each loop's row the other
    supplier: dict[str, tuple[str, list[str], bool, bool]] = {}
    joins = loop_joins(
        {lid: set(members.get(lid, [])) for lid in family},
        family,
        producers,
        {lid: len(b) for lid, b in reaches.items()},
        stated_directions(cur),
    )
    pairs = []
    for j in joins:
        pairs.append((j.up, j.down, j))
        if j.both:
            pairs.append((j.down, j.up, j))
    for up, down, j in sorted(pairs, key=lambda x: (loops[x[0]].name, x[0])):
        via = sorted(j.via, key=lambda v: (equipment[v].name, v))
        supplier.setdefault(down, (up, via, j.stated, j.both))

    model = Model(
        scopes={},
        counts={},
        unplaced=Unplaced(
            [t.name for t in equipment.values() if not t.building],
            [t.name for t in zones.values() if not t.building],
            [
                t.name
                for lid, t in loops.items()
                if not t.building and not (lid in on_site and reaches[lid])
            ],
        ),
    )
    for t in (*equipment.values(), *zones.values(), *loops.values()):
        if t.building:
            model.counts[t.building] = model.counts.get(t.building, 0) + 1
    asked = [b for b in building_ids if b in places]
    if not asked:
        return model

    statuses = service.status_of(cur)  # in service or not (0.45.0)
    mine: dict[str, list[_Thing]] = {b: [] for b in asked}
    for t in (*equipment.values(), *zones.values(), *loops.values()):
        if t.building in mine:
            mine[t.building].append(t)
    for lid in sorted(on_site, key=lambda i: (loops[i].name, i)):
        for b in reaches[lid] & set(mine):
            mine[b].append(loops[lid])
    # every place a row names: where things are, the rooms of zones, link ends
    touched = set(asked)
    for b in asked:
        for t in mine[b]:
            if t.place:
                touched.add(t.place)
                touched.add(places[t.place].floor or t.place)
        touched |= {n for n in linked if n in places and places[n].building == b}
    for z in zones.values():
        if z.building in mine:
            touched |= set(zone_rooms.get(z.id, []))
    for s, o in feeds:  # the other end of a link may be in another building
        if building_of(s) in mine:
            touched |= {x for x in (building_of(s), building_of(o)) if x}
    for loop, on in members.items():
        if loops[loop].building in mine or (loop in on_site and reaches[loop] & set(mine)):
            touched |= {equipment[m].building for m in on if equipment[m].building}
    touched = {p for p in touched if p in places}
    touched |= {places[p].floor for p in touched if places[p].floor}
    touched |= {places[p].building for p in touched if places[p].building}
    touched |= {places[p].site for p in touched if places[p].site}
    details = core._details(cur, sorted(touched | {t.id for b in asked for t in mine[b]}))
    labels = core._labels(cur)

    def code(place: str | None) -> str | None:
        return details[place].code if place in details else None

    def name(node: str) -> str:
        if node in equipment:
            return equipment[node].name
        if node in loops:
            return loops[node].name
        return places[node].name

    used: list[set[str]] = []
    for b in asked:
        scope = model.scopes[b] = core._Scope(area="mechanical")
        bcode, bname = code(b), places[b].name
        scope.building = (b, bcode, bname)
        used.append(set())

        def ends(s: str, o: str) -> dict[str, Any]:
            sb, ob = where(s), where(o)
            return {
                "subject_building_id": sb,
                "subject_building_code": code(sb),
                "object_building_id": ob,
                "object_building_code": code(ob),
            }

        def link(
            s: str, predicate: str, o: str, scope: core._Scope = scope, medium: str | None = None
        ) -> None:
            scope.add(
                "relationship",
                {
                    "subject_id": s,
                    "subject_name": name(s),
                    "predicate": predicate,
                    "object_id": o,
                    "object_name": name(o),
                    "medium": medium,
                }
                | ends(s, o),
            )

        for t in mine[b]:
            used[-1].add(t.iri)
            d = details[t.id]
            # a campus loop's rows name no building: it is on the site
            rb, rcode, rname = (None, None, None) if t.id in on_site else (b, bcode, bname)
            at = places.get(t.place) if t.place else None
            floor = at.floor if at else None
            if t.id in equipment:
                kind = "equipment"
                zone = supplies.get(t.id) or exhausts.get(t.id)
                whole = part_of.get(t.id)
                room = at.id if at is not None and at.kind == "room" else None
                historian = next((v for system, v, _ in d.ids if system == HISTORIAN), None)
                scope.add(
                    "equipment",
                    {
                        "equipment_id": t.id,
                        "equipment_name": t.name,
                        "class_id": t.curie,
                        "class_label": t.label,
                        "building_id": b,
                        "building_code": bcode,
                        "building_name": bname,
                        "floor_id": floor,
                        "floor_code": code(floor),
                        "room_id": room,
                        "room_code": code(room),
                        "zone_id": zone,
                        "zone_name": zones[zone].name if zone else None,
                        "zone_role": ("supply" if t.id in supplies else "exhaust")
                        if zone
                        else None,
                        "part_of_id": whole,
                        "part_of_name": equipment[whole].name if whole else None,
                        "historian_id": historian,
                        **service.store_columns(statuses, t.id),
                    },
                )
                if t.place:
                    link(t.id, "hasLocation", t.place)
                if whole:
                    link(whole, "hasPart", t.id)
            elif t.id in zones:
                kind = "zone"
                scope.add(
                    "zone",
                    {
                        "zone_id": t.id,
                        "zone_name": t.name,
                        "building_id": b,
                        "building_code": bcode,
                        "building_name": bname,
                        "floor_id": floor,
                        "floor_code": code(floor),
                    },
                )
                if t.place:
                    link(t.id, "isPartOf", t.place)
                for room in zone_rooms.get(t.id, []):
                    scope.add(
                        "room_zone",
                        {
                            "zone_id": t.id,
                            "zone_name": t.name,
                            "room_id": room,
                            "room_code": code(room),
                            "room_name": places[room].name,
                            "building_id": b,
                            "building_code": bcode,
                        },
                    )
                    link(t.id, "hasPart", room)
            else:
                kind = "loop" if is_loop[t.id] else "system"
                system = system_of.get(t.id)
                medium = media.get(t.iri) if is_loop[t.id] else None
                site = places[t.place].site if t.place in places else None
                up, via, stated, both = supplier.get(t.id, (None, [], False, False))
                scope.add(
                    "loop",
                    {
                        "loop_id": t.id,
                        "loop_name": t.name,
                        "class_id": t.curie,
                        "class_label": t.label,
                        "kind": kind,
                        "medium": medium,
                        "building_id": rb,
                        "building_code": rcode,
                        "building_name": rname,
                        "site_id": site,
                        "site_code": code(site),
                        "site_name": places[site].name if site else None,
                        "part_of_id": system,
                        "part_of_name": loops[system].name if system else None,
                        "supplied_by_loop_id": up,
                        "supplied_by_loop_name": loops[up].name if up else None,
                        "via_equipment_id": via[0] if via else None,
                        "via_equipment_name": equipment[via[0]].name if via else None,
                        "supply_stated": stated if up else None,
                        "supply_both_ways": both if up else None,
                    },
                )
                if system:
                    link(system, "includes", t.id)
                for member in members.get(t.id, []):
                    scope.add(
                        "loop_member",
                        {
                            "loop_id": t.id,
                            "loop_name": t.name,
                            "medium": medium,
                            "equipment_id": member,
                            "equipment_name": equipment[member].name,
                            "class_label": equipment[member].label,
                            "building_id": rb,
                            "building_code": rcode,
                        },
                    )
                    link(t.id, "includes", member)
            scope.add(
                "entity",
                {
                    "entity_id": t.id,
                    "entity_name": t.name,
                    "kind": kind,
                    "class_id": t.curie,
                    "class_label": t.label,
                    "building_id": rb,
                    "building_code": rcode,
                    "area": "mechanical",
                },
            )
            scope.items += 1
            taken = set()
            core._attribute_rows(scope, t.id, t.name, d, taken, labels)
            core._lookup_rows(
                scope, t.id, "loop" if kind == "system" else kind, t.name, d, rb, rcode
            )
        for s, o in feeds:  # as stored; owned by the building of the upstream end
            if building_of(s) == b:
                link(s, "feeds", o, medium=recorded.get((s, o)))

        # what `serves` is worked out from when the store is loaded
        for node in sorted(n for n in linked if building_of(n) == b):
            if node in equipment:
                t = equipment[node]
                kind, label = "equipment", t.label
                on = sorted(
                    {
                        (loop, media[loops[loop].iri])
                        for loop in on_loops.get(node, [])
                        if is_loop[loop] and media.get(loops[loop].iri)
                    }
                )
            else:
                p = places[node]
                kind, label, on = p.kind, p.label, []
            scope.add(
                NODE,
                {
                    "id": node,
                    "name": name(node),
                    "kind": kind,
                    "class_label": label,
                    "building_code": bcode,
                    "loops": [list(x) for x in on],
                },
            )
        for s, o, side in sorted(edges):
            if building_of(s) == b:
                # `medium`: what was recorded on the link; PASSES for a zone
                # and its room, which carry whatever reached the zone
                medium = PASSES if (s, o) in made else recorded.get((s, o))
                scope.add(EDGE, {"up": s, "down": o, "side": side, "medium": medium})
    core._class_rows(cur, [model.scopes[b] for b in asked], used)
    return model


_LOOPS = """
    with recursive loops as (
        select iri from brick_class where curie = 'brick:Loop'
        union
        select s.class_iri from brick_subclass s join loops l on s.parent_iri = l.iri
    )
    select iri from loops
"""


def serves(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Every upstream-to-downstream pair, from the published nodes and their
    direct links. A link whose other end is not published is left out, and
    comes in when it is.

    A chain follows the flow and stops at a room: it never runs from
    equipment through a space and on to equipment (supply air is not
    followed into the exhaust), and never from a room through its zone to
    the room next door. The shortest chain is the one kept as `path`;
    `routes` says how many chains there are (0.15.1), so a reader does not
    take the one shown for the only one: a box fed by two air handlers has
    one plant-to-box row, with two routes and one of them as its path.
    """
    by_id = {n["id"]: n for n in nodes}
    out_of: dict[str, list[tuple[str, str]]] = {}
    along: dict[tuple[str, str], str | None] = {}  # what was recorded on each link
    for e in edges:
        if e["up"] in by_id and e["down"] in by_id:
            out_of.setdefault(e["up"], []).append((e["down"], e["side"]))
            along[(e["up"], e["down"])] = e.get("medium")
    for links in out_of.values():
        links.sort(key=lambda x: (by_id[x[0]]["name"], x[0]))
    rows: list[dict[str, Any]] = []
    for start in sorted(out_of, key=lambda i: (by_id[i]["name"], i)):
        # state: how the node was reached. At a space reached on its supply
        # side only supply links go on; reached on its exhaust side, only
        # exhaust links. Equipment (E) and the start (None) go anywhere.
        seen: set[tuple[str, str | None]] = {(start, None)}
        found: dict[str, list[str]] = {}
        queue: deque[tuple[str, str | None, list[str]]] = deque([(start, None, [start])])
        into: dict[tuple[str, str | None], list[tuple[str, str | None]]] = {}
        while queue:
            at, how, path = queue.popleft()
            for nxt, side in out_of.get(at, ()):
                if how in ("S", "X") and side != how:
                    continue
                if nxt == start:
                    continue
                state = (nxt, side if by_id[nxt]["kind"] != "equipment" else "E")
                into.setdefault(state, []).append((at, how))
                if state in seen:
                    continue
                seen.add(state)
                found.setdefault(nxt, [*path, nxt])
                queue.append((nxt, state[1], [*path, nxt]))
        routes = _routes((start, None), into)
        up = by_id[start]
        for end, path in found.items():
            down = by_id[end]
            rows.append(
                {
                    "upstream_id": start,
                    "upstream_name": up["name"],
                    "upstream_kind": up["kind"],
                    "upstream_class_label": up["class_label"],
                    "upstream_building_code": up["building_code"],
                    "downstream_id": end,
                    "downstream_name": down["name"],
                    "downstream_kind": down["kind"],
                    "downstream_class_label": down["class_label"],
                    "downstream_building_code": down["building_code"],
                    "medium": _medium(
                        [by_id[n] for n in path], [along.get(h) for h in pairwise(path)]
                    ),
                    "hops": len(path) - 1,
                    "routes": max(1, sum(n for (node, _), n in routes.items() if node == end)),
                    "path": " > ".join(by_id[n]["name"] for n in path),
                    "publish_no": up["publish_no"],
                }
            )
    return rows


_State = tuple[str, str | None]
_WALK_LIMIT = 200_000  # steps spent counting chains in a model that has a circle in it


def _routes(start: _State, into: dict[_State, list[_State]]) -> dict[_State, int]:
    """How many chains reach each state from `start`, given every link into
    it. A chain never passes the same thing twice.

    What feeds what is almost always without circles, and then the count is
    one pass: the chains into a state are the chains into what is before it.
    Where the model does have a circle (two units that feed each other), the
    chains are walked one by one instead, up to a limit, so the count there
    is exact for anything a person would build and never less than 1."""
    ways: dict[_State, int] = {start: 1}
    walking: set[_State] = set()
    circle = False

    def count(state: _State) -> int:
        nonlocal circle
        if state in ways:
            return ways[state]
        if state in walking:
            circle = True
            return 0
        walking.add(state)
        n = sum(count(before) for before in into.get(state, ()))
        walking.discard(state)
        ways[state] = n
        return n

    for state in into:
        count(state)
    if not circle:
        return ways

    out_of: dict[_State, list[_State]] = {}
    for state, befores in into.items():
        for before in befores:
            out_of.setdefault(before, []).append(state)
    ways = dict.fromkeys(into, 0)
    steps = 0
    stack: list[tuple[_State, frozenset[str]]] = [(start, frozenset({start[0]}))]
    while stack and steps < _WALK_LIMIT:
        at, passed = stack.pop()
        for nxt in out_of.get(at, ()):
            if nxt[0] in passed:
                continue
            steps += 1
            ways[nxt] += 1
            stack.append((nxt, passed | {nxt[0]}))
    return ways


def _medium(path: list[dict[str, Any]], links: list[str | None] | None = None) -> str | None:
    """What flows along the whole chain.

    Where a person recorded a medium on every link of the chain and they are
    all the same one, that medium (0.36.0): it is what was said, link by
    link. Otherwise what one loop carries along it: the medium of the loops
    every equipment on it shares, when they agree on exactly one."""
    said = [m for m in links or () if m != PASSES]
    if said and all(said) and len(set(said)) == 1:
        return said[0]
    shared: set[tuple[str, str]] | None = None
    for n in path:
        if n["kind"] != "equipment":
            continue
        on = {(loop, medium) for loop, medium in n.get("loops", [])}
        shared = on if shared is None else shared & on
    media = {medium for _, medium in shared or ()}
    return media.pop() if len(media) == 1 else None
