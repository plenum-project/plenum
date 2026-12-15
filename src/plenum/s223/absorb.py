"""Read a 223 model in: a project's file becomes rows of one building.

A 223 file names equipment, their inlets and outlets, the ducts and pipes
between them, junctions, the spaces served, and the properties with what
they measure and where. `absorb` puts each of those where Plenum keeps it:

- a physical space, a zone       -> a location (the zone has its rooms as parts);
- an equipment                   -> an equipment, a part of the one that contains it;
- a property                     -> a point of what it is a property of;
- a sensor                       -> not a thing of its own in Plenum: what it
                                    observes is the point, and the sensor and
                                    where it looks are kept on that point;
- a connection point             -> `s223_port`;
- a connection                   -> `s223_connection`;
- a junction, a domain space     -> `s223_node`.

Then it works out what Plenum's own model says of the same building: an
outlet joined to an inlet through a duct, across any junctions between, is a
`feeds` link with the duct's medium. So Mechanical, the fed-by chains and the
published `serves` rows fill from a handed-over file with no one drawing them.

A thing already in the building is matched, not made twice: an equipment or a
space by its name, a point by the BACnet object the file gives for it.

Nothing is thrown away. Whatever the file says that the tables above do not
hold (control functions, roles, enumerations, a project's own relations) is
kept as it was said and written back out by the export: see `rest`.

`absorb` only writes; the caller commits, or rolls back for a dry run.
"""

from __future__ import annotations

import gzip
import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import psycopg
from rdflib import RDF, RDFS, Graph, URIRef

from plenum.s223.load import S223

QUDT = "http://qudt.org/schema/qudt/"
BACNET = "http://data.ashrae.org/bacnet/2020#"
BRICK_NS = ("https://brickschema.org/schema/Brick#", "https://w3id.org/rec#")
MAX_BYTES = 64 * 1024 * 1024
# which family a thing is when its classes are of several
_ORDER = (
    "ConnectionPoint",
    "Connection",
    "Junction",
    "DomainSpace",
    "Zone",
    "PhysicalSpace",
    "Property",
    "Equipment",
)
_DIRECTION = (
    ("InletConnectionPoint", "in"),
    ("OutletConnectionPoint", "out"),
    ("BidirectionalConnectionPoint", "both"),
)
# 223 classes a walk of what feeds what starts from, in a loop with no start
_SOURCES = frozenset(
    {
        "Chiller",
        "Boiler",
        "HeatPump",
        "Furnace",
        "CoolingTower",
        "AirHandlingUnit",
        "SolarThermalCollector",
        "PhotovoltaicModule",
        "Generator",
        "ElectricityMeter",
        "Transformer",
    }
)
SOURCE = "s223"  # `relationship.source_system` of a link read or worked out from a file


class NotAModel(ValueError):
    """The file is not a 223 model Plenum can read."""


def parse(raw: bytes, name: str) -> Graph:
    """The file as a graph. Turtle, or what its extension says."""
    if len(raw) > MAX_BYTES:
        raise NotAModel(f"{name} is larger than {MAX_BYTES // (1024 * 1024)} MB")
    low = name.lower()
    fmt = (
        "xml"
        if low.endswith((".rdf", ".xml", ".owl"))
        else "json-ld"
        if low.endswith((".jsonld", ".json"))
        else "nt"
        if low.endswith(".nt")
        else "turtle"
    )
    g = Graph()
    try:
        g.parse(data=raw, format=fmt)
    except Exception as exc:  # rdflib raises many kinds
        raise NotAModel(f"{name} could not be read as RDF ({fmt}): {exc}") from exc
    return g


@dataclass
class Classes:
    """The 223 release in use, as the import needs it."""

    family: dict[str, str]
    parents: dict[str, set[str]]
    _up: dict[str, list[str]] = field(default_factory=dict)

    @classmethod
    def load(cls, cur: psycopg.Cursor) -> Classes:
        cur.execute("select iri, family from s223_class where not removed")
        family = dict(cur.fetchall())
        parents: dict[str, set[str]] = defaultdict(set)
        cur.execute("select class_iri, parent_iri from s223_subclass")
        for c, p in cur.fetchall():
            parents[c].add(p)
        return cls(family, parents)

    def up(self, iri: str) -> list[str]:
        """The class and everything it is a kind of, nearest first."""
        if iri not in self._up:
            out, todo = [], [iri]
            while todo:
                c = todo.pop(0)
                if c not in out:
                    out.append(c)
                    todo.extend(sorted(self.parents.get(c, ())))
            self._up[iri] = out
        return self._up[iri]

    def is_a(self, iri: str | None, local: str) -> bool:
        return iri is not None and str(S223[local]) in self.up(iri)


def _known(g: Graph, classes: Classes, t: URIRef, seen: frozenset = frozenset()) -> list[str]:
    """The 223 classes a class of the file is, or is a kind of: itself when
    the standard has it, else through the file's own subclass statements."""
    if str(t) in classes.family:
        return [str(t)]
    out: list[str] = []
    for parent in g.objects(t, RDFS.subClassOf):
        if isinstance(parent, URIRef) and parent not in seen:
            out.extend(_known(g, classes, parent, seen | {t}))
    return out


@dataclass
class Thing:
    iri: str
    family: str
    s223_class: str  # the most exact class of that family the standard has
    name: str
    types: list[str]  # every class the file gives it
    sensor: bool = False


def things_of(g: Graph, classes: Classes) -> dict[str, Thing]:
    """Every named thing of the file that is one of the kinds Plenum holds."""
    out: dict[str, Thing] = {}
    for node in set(g.subjects(RDF.type, None)):
        if not isinstance(node, URIRef) or str(node).startswith(str(S223)):
            continue
        types = [t for t in g.objects(node, RDF.type) if isinstance(t, URIRef)]
        known = sorted({k for t in types for k in _known(g, classes, t)})
        families = {classes.family[k] for k in known}
        fam = next((f for f in _ORDER if f in families), None)
        if fam is None:
            continue
        of_family = [k for k in known if classes.family[k] == fam]
        # the most exact: one that no other of them is a kind of
        exact = next(
            (k for k in of_family if not any(k in classes.up(o)[1:] for o in of_family)),
            of_family[0],
        )
        label = g.value(node, RDFS.label)
        name = " ".join(str(label).split()) if label else _local(str(node))
        out[str(node)] = Thing(
            str(node),
            fam,
            exact,
            name or _local(str(node)),
            [str(t) for t in types],
            sensor=fam == "Equipment" and any(classes.is_a(k, "Sensor") for k in of_family),
        )
    return out


def _local(iri: str) -> str:
    return re.split(r"[#/:]", iri.rstrip("#/:"))[-1] or iri


def _pairs(g: Graph, relation: str) -> list[tuple[str, str]]:
    return [
        (str(s), str(o))
        for s, o in g.subject_objects(S223[relation])
        if isinstance(s, URIRef) and isinstance(o, URIRef)
    ]


def _object_key(text: str) -> str | None:
    """`analog-input,3`, `analogInput:3`, `AI 3` -> `analoginput,3`."""
    m = re.fullmatch(r"\s*([A-Za-z][A-Za-z -]*?)[\s,:]+(\d+)\s*", text)
    return f"{re.sub(r'[^a-z]', '', m.group(1).lower())},{m.group(2)}" if m else None


def _device_number(text: str) -> int | None:
    m = re.fullmatch(r"\s*(?:device[\s,:]+)?(\d+)\s*", text, re.I)
    return int(m.group(1)) if m else None


@dataclass
class Absorbed:
    """What reading the file made, matched and kept."""

    import_id: str = ""
    statements: int = 0
    made: Counter = field(default_factory=Counter)
    matched: Counter = field(default_factory=Counter)
    connections: int = 0
    ports: int = 0
    junctions: int = 0
    domain_spaces: int = 0
    feeds: int = 0  # links worked out from the connections
    feeds_already: int = 0
    loops: int = 0  # ways back (a return duct): held as connections, no link made
    parts: int = 0
    kept: int = 0  # statements kept as said
    kept_kinds: dict[str, int] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)  # what could not be placed, in words
    examples: dict[str, list[str]] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "statements": self.statements,
            "made": dict(self.made),
            "matched": dict(self.matched),
            "connections": self.connections,
            "ports": self.ports,
            "junctions": self.junctions,
            "domain_spaces": self.domain_spaces,
            "feeds": self.feeds,
            "feeds_already": self.feeds_already,
            "loops": self.loops,
            "parts": self.parts,
            "kept": self.kept,
            "kept_kinds": self.kept_kinds,
            "skipped": self.skipped,
            "examples": self.examples,
        }


def _brick_classes(cur: psycopg.Cursor) -> dict[str, str]:
    cur.execute("select iri, kind from brick_class where not deprecated")
    return dict(cur.fetchall())


def _first(cur: psycopg.Cursor, *curies: str) -> str:
    cur.execute(
        "select iri from brick_class where curie = any(%s) order by array_position(%s, curie) "
        "limit 1",
        (list(curies), list(curies)),
    )
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"none of {curies} is a Brick class here: load Brick first")
    return row[0]


def _reverse_crosswalk(cur: psycopg.Cursor) -> dict[str, str]:
    """223 class -> the Brick class written as it, the most general where
    several are (a 223 Fan is a brick:Fan, not one kind of fan)."""
    cur.execute(
        """
        select x.s223_iri, x.brick_iri,
               (select count(*) from brick_s223 y
                join brick_subclass s on s.class_iri = y.brick_iri and s.parent_iri = x.brick_iri
                where y.s223_iri = x.s223_iri) as below
        from brick_s223 x join brick_class b on b.iri = x.brick_iri
        where b.kind = 'Equipment'
        order by x.s223_iri, below desc, x.brick_iri
        """
    )
    out: dict[str, str] = {}
    for s223, brick, _below in cur.fetchall():
        out.setdefault(s223, brick)
    return out


def _scope_names(cur: psycopg.Cursor, building: str) -> tuple[dict, dict]:
    """What is in the building already, by lowered name: locations and
    equipment. A name two things share matches neither."""
    from plenum.s223.export import _scope

    ids = sorted(_scope(cur, building) or ())
    cur.execute(
        "select id::text, kind, lower(name) from entity "
        "where id = any(%s::uuid[]) and origin <> 'operator-removed'",
        (ids,),
    )
    seen: dict[tuple[str, str], list[str]] = defaultdict(list)
    for eid, kind, name in cur.fetchall():
        seen[(kind, name)].append(eid)
    locations = {n: v[0] for (k, n), v in seen.items() if k == "location" and len(v) == 1}
    equipment = {n: v[0] for (k, n), v in seen.items() if k == "equipment" and len(v) == 1}
    return locations, equipment


def absorb(
    conn: psycopg.Connection,
    g: Graph,
    building: str,
    source: str,
    raw: bytes,
    by: str | None = None,
) -> Absorbed:
    """Write the file's model into `building` (a location id). Does not commit."""
    from plenum.ops.mechanical import INCLUDES, PART

    result = Absorbed(statements=len(g))
    with conn.cursor() as cur:
        classes = Classes.load(cur)
        things = things_of(g, classes)
        if not any(t.family in ("Equipment", "PhysicalSpace", "Zone") for t in things.values()):
            raise NotAModel(
                f"{source} names no equipment, space or zone of ASHRAE 223: "
                "nothing in it is a model Plenum can read"
            )
        brick = _brick_classes(cur)
        space_class = _first(cur, "rec:Space", "brick:Space", "brick:Location")
        zone_class = _first(cur, "rec:HVACZone", "brick:HVAC_Zone")
        equipment_class = _first(cur, "brick:Equipment")
        point_classes = {
            "ObservableProperty": _first(cur, "brick:Sensor", "brick:Point"),
            "ActuatableProperty": _first(cur, "brick:Command", "brick:Point"),
            "Property": _first(cur, "brick:Point"),
        }
        reverse = _reverse_crosswalk(cur)
        have_location, have_equipment = _scope_names(cur, building)
        cur.execute(
            "insert into s223_import (building_id, source, sha256, statements, summary, loaded_by) "
            "values (%s, %s, %s, %s, '{}', %s) returning id::text",
            (building, source, hashlib.sha256(raw).hexdigest(), len(g), by),
        )
        imp = result.import_id = cur.fetchone()[0]
        ids: dict[str, str] = {}  # the file's IRI -> the entity it is
        given: list[str] = []  # IRIs that got a row of any kind

        def brick_of(t: Thing, kind: str) -> str | None:
            return next((c for c in t.types if brick.get(c) == kind), None)

        def entity(t: Thing, kind: str, cls: str, noun: str, have: dict | None = None) -> str:
            found = (have or {}).get(t.name.lower())
            if found and found not in ids.values():
                ids[t.iri] = found
                result.matched[noun] += 1
                made = False
            else:
                cur.execute(
                    "insert into entity (kind, brick_class, name, origin, name_origin) "
                    "values (%s, %s, %s, 'operator', 'operator') returning id::text",
                    (kind, cls, t.name),
                )
                ids[t.iri] = cur.fetchone()[0]
                result.made[noun] += 1
                made = True
            cur.execute(
                "insert into s223_thing (entity_id, import_id, iri, s223_class, made) "
                "values (%s, %s, %s, %s, %s) on conflict (entity_id) do nothing",
                (ids[t.iri], imp, t.iri, t.s223_class, made),
            )
            given.append(t.iri)
            return ids[t.iri] if made else ""

        # --- spaces, parents first --------------------------------------
        inside = {o: s for s, o in _pairs(g, "contains")}
        spaces = [t for t in things.values() if t.family == "PhysicalSpace"]

        def depth(iri: str, seen: tuple = ()) -> int:
            parent = inside.get(iri)
            if parent is None or parent in seen or things.get(parent) is None:
                return 0
            return 1 + depth(parent, (*seen, iri))

        for t in sorted(spaces, key=lambda t: (depth(t.iri), t.name)):
            new = entity(
                t, "location", brick_of(t, "Location") or space_class, "spaces", have_location
            )
            if new:
                parent = inside.get(t.iri)
                above = things.get(parent) if parent else None
                cur.execute(
                    "insert into location (id, parent_id, parent_origin) "
                    "values (%s, %s, 'operator')",
                    (
                        new,
                        ids.get(parent) if above and above.family == "PhysicalSpace" else building,
                    ),
                )
        for t in sorted((t for t in things.values() if t.family == "Zone"), key=lambda t: t.name):
            new = entity(t, "location", zone_class, "zones", have_location)
            if new:
                cur.execute(
                    "insert into location (id, parent_id, parent_origin) "
                    "values (%s, %s, 'operator')",
                    (new, building),
                )

        # --- equipment ---------------------------------------------------
        observes = defaultdict(list)
        for s, o in _pairs(g, "observes"):
            observes[s].append(o)
        located = dict(_pairs(g, "hasPhysicalLocation"))
        equipment = [
            t
            for t in things.values()
            if t.family == "Equipment" and not (t.sensor and observes.get(t.iri))
        ]
        for t in sorted(equipment, key=lambda t: t.name):
            cls = brick_of(t, "Equipment") or next(
                (reverse[c] for c in classes.up(t.s223_class) if c in reverse), equipment_class
            )
            new = entity(t, "equipment", cls, "equipment", have_equipment)
            if new:
                place = things.get(located.get(t.iri, ""))
                cur.execute(
                    "insert into equipment (id, location_id) values (%s, %s)",
                    (new, ids[place.iri] if place and place.iri in ids else building),
                )
        whole_of: dict[str, str] = {}
        for s, o in sorted(_pairs(g, "contains")):
            a, b = things.get(s), things.get(o)
            if not (a and b and a.family == b.family == "Equipment"):
                continue
            if s not in ids or o not in ids:
                continue
            if o in whole_of or s == o:
                continue
            whole_of[o] = s
            cur.execute(
                "select 1 from relationship where object_id = %s and predicate = any(%s)",
                (ids[o], [PART, INCLUDES]),
            )
            if cur.fetchone():
                continue  # a part has one whole, and it has one already
            result.parts += _link(cur, imp, ids[s], PART, ids[o])

        # --- junctions and domain spaces ---------------------------------
        def known_class(iri: str | None, family: str) -> str | None:
            return iri if iri and classes.family.get(iri) == family else None

        def one(subject: str, relation: str) -> str | None:
            v = g.value(URIRef(subject), S223[relation])
            return str(v) if isinstance(v, URIRef) else None

        nodes: dict[str, str] = {}
        encloses = {o: s for s, o in _pairs(g, "encloses")}
        zone_has = {o: s for s, o in _pairs(g, "hasDomainSpace")}
        for t in sorted(things.values(), key=lambda t: t.name):
            if t.family not in ("Junction", "DomainSpace"):
                continue
            kind = "junction" if t.family == "Junction" else "domain_space"
            cur.execute(
                "insert into s223_node (building_id, import_id, kind, s223_class, name, iri, "
                "medium, domain, space_id, zone_id) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "returning id::text",
                (
                    building,
                    imp,
                    kind,
                    t.s223_class,
                    t.name,
                    t.iri,
                    known_class(one(t.iri, "hasMedium"), "Medium"),
                    known_class(one(t.iri, "hasDomain"), "Domain"),
                    ids.get(encloses.get(t.iri, "")),
                    ids.get(zone_has.get(t.iri, "")),
                ),
            )
            nodes[t.iri] = cur.fetchone()[0]
            given.append(t.iri)
            if kind == "junction":
                result.junctions += 1
            else:
                result.domain_spaces += 1
        # a zone has the rooms that enclose its domain spaces
        for ds, zone in sorted(zone_has.items()):
            room = encloses.get(ds)
            if zone in ids and room in ids and ids[zone] != ids[room]:
                _link(cur, imp, ids[zone], PART, ids[room])

        # --- connections -------------------------------------------------
        conns: dict[str, str] = {}
        conn_medium: dict[str, str | None] = {}
        for t in sorted(things.values(), key=lambda t: t.name):
            if t.family != "Connection":
                continue
            medium = known_class(one(t.iri, "hasMedium"), "Medium")
            cur.execute(
                "insert into s223_connection "
                "(building_id, import_id, s223_class, name, iri, medium) "
                "values (%s, %s, %s, %s, %s, %s) returning id::text",
                (building, imp, t.s223_class, t.name, t.iri, medium),
            )
            conns[t.iri] = cur.fetchone()[0]
            conn_medium[t.iri] = medium
            given.append(t.iri)
            result.connections += 1

        # --- connection points -------------------------------------------
        owner: dict[str, str] = {}
        on: dict[str, str] = {}
        links = _pairs(g, "cnx")
        links += [(o, s) for s, o in links]
        links += _pairs(g, "hasConnectionPoint") + _pairs(g, "connectsAt")
        links += _pairs(g, "hasOptionalConnectionPoint") + _pairs(g, "hasBoundaryConnectionPoint")
        links += [(o, s) for s, o in _pairs(g, "isConnectionPointOf")]
        links += [(o, s) for s, o in _pairs(g, "connectsThrough")]
        for a, b in sorted(links):
            x, cp = things.get(a), things.get(b)
            if not (x and cp and cp.family == "ConnectionPoint"):
                continue
            if x.family == "Connection":
                on.setdefault(b, a)
            elif x.family in ("Equipment", "Junction", "DomainSpace", "Zone", "PhysicalSpace"):
                owner.setdefault(b, a)
        ports: dict[str, str] = {}
        port_dir: dict[str, str] = {}
        unowned = 0
        for t in sorted(things.values(), key=lambda t: t.name):
            if t.family != "ConnectionPoint":
                continue
            who = owner.get(t.iri)
            if who is None or (who not in ids and who not in nodes):
                unowned += 1
                continue
            direction = next(
                (d for local, d in _DIRECTION if classes.is_a(t.s223_class, local)), "both"
            )
            cur.execute(
                "insert into s223_port (building_id, import_id, entity_id, node_id, s223_class, "
                "direction, name, iri, medium, connection_id) "
                "values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) returning id::text",
                (
                    building,
                    imp,
                    ids.get(who),
                    None if who in ids else nodes[who],
                    t.s223_class,
                    direction,
                    t.name,
                    t.iri,
                    known_class(one(t.iri, "hasMedium"), "Medium"),
                    conns.get(on.get(t.iri, "")),
                ),
            )
            ports[t.iri] = cur.fetchone()[0]
            port_dir[t.iri] = direction
            given.append(t.iri)
            result.ports += 1
        if unowned:
            result.skipped.append(
                f"{unowned} connection point(s) belong to nothing Plenum holds "
                "(no equipment, junction or domain space is said to have them): kept as said"
            )
        for s, o in sorted(_pairs(g, "mapsTo")):
            if s in ports and o in ports:
                cur.execute("update s223_port set maps_to = %s where id = %s", (ports[o], ports[s]))

        # --- points ------------------------------------------------------
        cur.execute("select qudt_iri, symbol from unit where qudt_iri is not null")
        units = dict(cur.fetchall())
        cur.execute(
            """
            select c.device_instance, cp.external_id, p.id::text
            from point p join connection_point cp on cp.id = p.connection_point_id
            join connection c on c.id = cp.connection_id
            where c.kind = 'bacnet' and c.device_instance is not null
            """
        )
        bound = {
            (dev, _object_key(ext)): pid for dev, ext, pid in cur.fetchall() if _object_key(ext)
        }
        has_property = defaultdict(list)
        for s, o in sorted(_pairs(g, "hasProperty")):
            has_property[o].append(s)
        sensor_of: dict[str, str] = {}
        for s in sorted(observes):
            for p in observes[s]:
                sensor_of.setdefault(p, s)
        container = {o: s for s, o in _pairs(g, "contains")}
        watch = dict(_pairs(g, "hasObservationLocation"))

        def place_of(iri: str | None) -> dict[str, str | None]:
            """Where in Plenum something of the file is: the owner a point can
            have, and which 223 thing it is exactly."""
            none = {"equipment": None, "location": None, "port": None, "conn": None, "node": None}
            if iri is None:
                return none
            if iri in ids:
                kind = (
                    "location" if things[iri].family in ("PhysicalSpace", "Zone") else "equipment"
                )
                return {**none, kind: ids[iri]}
            if iri in ports:
                who = owner[iri]
                return {**place_of(who), "port": ports[iri], "node": None}
            if iri in nodes:
                where = ids.get(zone_has.get(iri, "")) or ids.get(encloses.get(iri, ""))
                return {**none, "location": where, "node": nodes[iri]}
            if iri in conns:
                return {**none, "conn": conns[iri]}
            return none

        unplaced = 0
        for t in sorted(things.values(), key=lambda t: t.name):
            if t.family != "Property":
                continue
            said = [place_of(o) for o in has_property.get(t.iri, [])]
            sensor = sensor_of.get(t.iri)
            if sensor:
                # the equipment the sensor is in, else what it looks at, else where it is
                said += [
                    place_of(container.get(sensor)),
                    place_of(watch.get(sensor)),
                    place_of(located.get(sensor)),
                ]
            where = next((p for p in said if p["equipment"]), None) or next(
                (p for p in said if p["location"]), None
            )
            if where is None and any(p["port"] or p["conn"] or p["node"] for p in said):
                # of a duct, a pipe or an opening no equipment owns: a point of the
                # building, with which of those it is of kept beside it
                where = {**place_of(None), "location": building}
            if where is None:
                unplaced += 1
                continue
            pid = None
            ref = g.value(URIRef(t.iri), S223.hasExternalReference)
            if ref is not None:
                dev = g.value(ref, URIRef(BACNET + "device-identifier"))
                obj = g.value(ref, URIRef(BACNET + "object-identifier"))
                key = (_device_number(str(dev or "")), _object_key(str(obj or "")))
                pid = bound.get(key) if None not in key else None
            if pid and pid not in ids.values():
                ids[t.iri] = pid
                result.matched["points"] += 1
                made = False
            else:
                kind = (
                    "number"
                    if classes.is_a(t.s223_class, "QuantifiableProperty")
                    else "enum"
                    if classes.is_a(t.s223_class, "EnumerableProperty")
                    else "string"
                )
                cls = brick_of(t, "Point") or next(
                    point_classes[local]
                    for local in ("ObservableProperty", "ActuatableProperty", "Property")
                    if local == "Property" or classes.is_a(t.s223_class, local)
                )
                cur.execute(
                    "insert into entity (kind, brick_class, name, origin, name_origin) "
                    "values ('point', %s, %s, 'operator', 'operator') returning id::text",
                    (cls, t.name),
                )
                pid = ids[t.iri] = cur.fetchone()[0]
                unit = g.value(URIRef(t.iri), URIRef(QUDT + "hasUnit"))
                cur.execute(
                    "insert into point (id, equipment_id, location_id, kind, unit, unit_origin, "
                    "writable) values (%s, %s, %s, %s, %s, 'operator', %s)",
                    (
                        pid,
                        where["equipment"],
                        None if where["equipment"] else where["location"],
                        kind,
                        units.get(str(unit)) if unit is not None else None,
                        classes.is_a(t.s223_class, "ActuatableProperty"),
                    ),
                )
                result.made["points"] += 1
                made = True
            cur.execute(
                "insert into s223_thing (entity_id, import_id, iri, s223_class, made) "
                "values (%s, %s, %s, %s, %s) on conflict (entity_id) do nothing",
                (pid, imp, t.iri, t.s223_class, made),
            )
            given.append(t.iri)
            qk = g.value(URIRef(t.iri), URIRef(QUDT + "hasQuantityKind"))
            at = place_of(watch.get(sensor)) if sensor else place_of(None)
            st = things.get(sensor) if sensor else None
            # the file says it of a port, a connection or a domain space: keep which
            direct = [place_of(o) for o in has_property.get(t.iri, [])]
            of = next((p for p in direct if p["port"] or p["conn"] or p["node"]), place_of(None))
            cur.execute(
                """
                insert into s223_point (point_id, quantity_kind, sensor_iri, sensor_name,
                    sensor_class, at_port, at_connection, at_node, at_entity,
                    of_port, of_connection, of_node)
                values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (point_id) do nothing
                """,
                (
                    pid,
                    str(qk) if isinstance(qk, URIRef) else None,
                    sensor,
                    st.name if st else None,
                    st.s223_class if st else None,
                    at["port"],
                    at["conn"],
                    None if at["port"] else at["node"],
                    None
                    if (at["port"] or at["conn"] or at["node"])
                    else (at["equipment"] or at["location"]),
                    of["port"],
                    of["conn"],
                    None if of["port"] else of["node"],
                ),
            )
            if sensor:
                given.append(sensor)
        if unplaced:
            result.skipped.append(
                f"{unplaced} propert{'y' if unplaced == 1 else 'ies'} belong to nothing Plenum "
                "holds a point for (no equipment, space or zone has them): kept as said"
            )

        # --- what feeds what, worked out from the connections --------------
        result.feeds, result.feeds_already, result.loops = _feeds(
            cur, imp, things, ids, nodes, owner, on, port_dir, conn_medium, zone_has, encloses
        )

        cur.execute("update s223_import set things = %s where id = %s", (sorted(set(given)), imp))
    return result


def _link(cur, imp: str, s: str, predicate: str, o: str, medium: str | None = None) -> int:
    """Make a link unless the model has it already -> 1 when made."""
    cur.execute(
        "insert into relationship (subject_id, predicate, object_id, source_system, medium) "
        "values (%s, %s, %s, %s, %s) on conflict do nothing",
        (s, predicate, o, SOURCE, medium),
    )
    if not cur.rowcount:
        return 0
    cur.execute(
        "insert into s223_link (import_id, subject_id, predicate, object_id) values (%s,%s,%s,%s)",
        (imp, s, predicate, o),
    )
    return 1


def _feeds(cur, imp, things, ids, nodes, owner, on, port_dir, conn_medium, zone_has, encloses):
    """An outlet joined to an inlet by a connection is a feeds link, with the
    connection's medium; a junction between passes the flow on. A two-way
    connection point says no direction, and no link is made from it.

    Plenum's feeds run one way, from the plant down to the rooms, and that is
    what the fed-by chains and the published `serves` rows read. A building's
    air and water come back, though: the return duct, the return pipe. A link
    that would lead back to where it started is therefore not made -> it is
    counted (`loops`); the connections still hold it."""
    from plenum.ops.mechanical import _reaches

    at: dict[str, list[str]] = defaultdict(list)  # connection -> its points
    of: dict[str, list[str]] = defaultdict(list)  # owner -> its points
    for cp in port_dir:
        if cp in on:
            at[on[cp]].append(cp)
        of[owner[cp]].append(cp)

    def target(iri: str) -> str | None:
        """What a link to this owner is a link to in Plenum."""
        if iri in ids:
            return ids[iri]
        if iri in nodes and things[iri].family == "DomainSpace":
            return ids.get(zone_has.get(iri, "")) or ids.get(encloses.get(iri, ""))
        return None

    def downstream(start_cp: str) -> set[tuple[str, str | None]]:
        """Owners reached from an outlet, through junctions -> (owner, medium)."""
        found: set[tuple[str, str | None]] = set()
        seen: set[str] = set()
        todo = [start_cp]
        while todo:
            cp = todo.pop()
            if cp in seen or cp not in on:
                continue
            seen.add(cp)
            c = on[cp]
            for other in at[c]:
                if other == cp or port_dir[other] != "in":
                    continue
                who = owner[other]
                if things[who].family == "Junction":
                    todo.extend(p for p in of[who] if port_dir[p] == "out")
                else:
                    found.add((who, conn_medium.get(c)))
        return found

    # every link the connections say, then made in an order that keeps what
    # feeds what running one way
    wanted: dict[tuple[str, str], str | None] = {}
    for cp, direction in sorted(port_dir.items()):
        src = owner[cp]
        if direction != "out" or things[src].family == "Junction":
            continue
        s = target(src)
        for who, medium in sorted(downstream(cp), key=lambda x: (x[0], x[1] or "")):
            o = target(who)
            if s is not None and o is not None and s != o:
                wanted.setdefault((s, o), medium)
    kinds: dict[str, str] = {}
    rank: dict[str, tuple] = {}
    ends = sorted({e for pair in wanted for e in pair})
    cur.execute(
        "select e.id::text, e.kind, e.name, t.s223_class from entity e "
        "left join s223_thing t on t.entity_id = e.id where e.id = any(%s::uuid[])",
        (ends,),
    )
    fed = {o for _s, o in wanted}
    for eid, kind, name, cls in cur.fetchall():
        kinds[eid] = kind
        local = (cls or "").rpartition("#")[2]
        # where a walk starts: what nothing feeds, then what makes heat or cold,
        # then equipment before spaces
        rank[eid] = (eid in fed, local not in _SOURCES, kind == "location", name, eid)
    out: dict[str, list[str]] = defaultdict(list)
    for s, o in sorted(wanted):
        out[s].append(o)
    order: list[tuple[str, str]] = []
    seen: set[str] = set()
    for start in sorted(ends, key=lambda e: rank[e]):
        todo = [start]
        while todo:
            at = todo.pop(0)
            if at in seen:
                continue
            seen.add(at)
            for nxt in sorted(out[at], key=lambda e: rank[e]):
                order.append((at, nxt))
                todo.append(nxt)
    made = already = loops = 0
    for s, o in order:
        if kinds[s] == kinds[o] == "location":
            continue  # a space never feeds a space
        cur.execute(
            "select 1 from relationship where subject_id = %s and predicate = 'feeds' "
            "and object_id = %s",
            (s, o),
        )
        if cur.fetchone():
            already += 1
            if wanted[(s, o)]:
                # the link is a person's; what flows along it, where nobody said, is the file's
                cur.execute(
                    "update relationship set medium = %s where subject_id = %s "
                    "and predicate = 'feeds' and object_id = %s and medium is null",
                    (wanted[(s, o)], s, o),
                )
                if cur.rowcount:
                    cur.execute(
                        "insert into s223_link (import_id, subject_id, predicate, object_id, "
                        "medium_only) values (%s, %s, 'feeds', %s, true)",
                        (imp, s, o),
                    )
        elif _reaches(cur, o, s, "feeds"):
            loops += 1  # the way back: a return duct, the return side of a water loop
        else:
            made += _link(cur, imp, s, "feeds", o, wanted[(s, o)])
    return made, already, loops


def rest_of(source: Graph, said: Graph) -> tuple[bytes, int, dict[str, int]]:
    """What the file says that Plenum's own export of it does not -> (gzip
    N-Triples, how many statements, how many by relation)."""
    rest = Graph()
    kinds: Counter = Counter()
    for t in source:
        if t not in said:
            rest.add(t)
            kinds[_short(str(t[1]))] += 1
    data = rest.serialize(format="nt", encoding="utf-8") if len(rest) else b""
    return gzip.compress(data, mtime=0), len(rest), dict(kinds.most_common(12))


def _short(iri: str) -> str:
    for ns, prefix in (
        (str(S223), "s223:"),
        (QUDT, "qudt:"),
        (str(RDFS), "rdfs:"),
        (str(RDF), "rdf:"),
        (BACNET, "bacnet:"),
    ):
        if iri.startswith(ns):
            return prefix + iri[len(ns) :]
    return iri
