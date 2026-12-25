"""Say the model in ASHRAE 223: types and relations on the same things.

Every thing keeps its IRI (`<base><uuid>`), so the same node can carry its
Brick class and its 223 class in one file. What is written is only what the
model holds:

- a thing's 223 class, from its Brick class through the crosswalk
  (`brick_s223`, and an owner's own answers in `brick_s223_own`): the nearest
  class it is, or is a kind of, that has one;
- a space inside a space, a part inside an equipment: `s223:contains`;
- where an equipment is: `s223:hasPhysicalLocation`;
- what is on a loop or in a system: `s223:hasMember`;
- a point as a 223 property of what owns it (`s223:hasProperty`), with its
  unit, and where it is read from a BACnet device, the reference to it;
- a sensor and the setpoint it is held to (0.44.0, `ops.setpoints`):
  `s223:hasSetpoint`;
- an equipment's design facts (0.49.0, `_design`): each a quantifiable
  property with its value, unit, quantity kind and aspects;
- equipment that feeds equipment: `s223:connectedTo`, in the direction of flow, said on
  the unit when an end is a part inside one (see `_outside`).

223 describes far more than that: the inlets and outlets of each equipment,
the ducts and pipes between them and what flows in each. Plenum does not
hold those yet and writes none of them: nothing here is made up to satisfy
the standard. The 223 check says what is absent.
"""

from __future__ import annotations

import re
from decimal import Decimal

import psycopg
from rdflib import RDF, RDFS, XSD, BNode, Graph, Literal, Namespace, URIRef

from plenum.s223.load import S223

QUDT = Namespace("http://qudt.org/schema/qudt/")
BACNET = Namespace("http://data.ashrae.org/bacnet/2020#")
_NUMBER = {
    "ObservableProperty": "QuantifiableObservableProperty",
    "ActuatableProperty": "QuantifiableActuatableProperty",
    "Property": "QuantifiableProperty",
}


def classes_of(cur: psycopg.Cursor, brick_iris: list[str]) -> dict[str, tuple[str, str]]:
    """Brick class -> (223 class IRI, its family): the answer for the nearest
    class it is or is a kind of that has one. An owner's answer for a class
    wins over the shipped one for that class, and an owner's "none" ends the
    search. A class with no answer anywhere above it is left out."""
    if not brick_iris:
        return {}
    cur.execute(
        """
        with recursive up as (
            select iri as start, iri, 0 as depth from brick_class where iri = any(%s)
            union
            select up.start, s.parent_iri, up.depth + 1
            from up join brick_subclass s on s.class_iri = up.iri
        )
        select distinct on (up.start) up.start, c.iri, c.family
        from up
        left join brick_s223_own o on o.brick_iri = up.iri
        left join brick_s223 x on x.brick_iri = up.iri and o.brick_iri is null
        left join s223_class c on c.iri = coalesce(o.s223_iri, x.s223_iri) and not c.removed
        where o.brick_iri is not null or x.brick_iri is not null
        order by up.start, up.depth, up.iri
        """,
        (brick_iris,),
    )
    return {start: (iri, family) for start, iri, family in cur.fetchall() if iri}


def _scope(cur: psycopg.Cursor, building: str | None) -> set[str] | None:
    """The ids of everything in one building, or None for the whole model: the
    building and the spaces in it, the equipment and loops placed there, their
    parts and members, and the points of all of those."""
    if building is None:
        return None
    cur.execute(
        """
        with recursive place as (
            select id from location where id = %(b)s
            union
            select l.id from location l join place p on l.parent_id = p.id
        ), thing as (
            select id from place
            union select e.id from equipment e join place p on e.location_id = p.id
            union select c.id from collection c join place p on c.location_id = p.id
        ), whole as (
            select id from thing
            union
            select r.object_id from relationship r join whole w on r.subject_id = w.id
            where r.predicate in ('hasPart', 'rec:includes')
        )
        select id::text from whole
        union
        select p.id::text from point p
        join whole w on w.id in (p.equipment_id, p.location_id, p.collection_id)
        """,
        {"b": building},
    )
    return {r[0] for r in cur.fetchall()}


def _object_id(external_id: str) -> str | None:
    """`analogInput,3` -> `analog-input,3`, the way 223 writes a BACnet object."""
    m = re.fullmatch(r"([A-Za-z][A-Za-z-]*)[,:](\d+)", external_id.strip())
    if not m:
        return None
    kind = re.sub(r"(?<=[a-z])(?=[A-Z])", "-", m.group(1)).lower()
    return f"{kind},{m.group(2)}"


def add_223(
    g: Graph,
    conn: psycopg.Connection,
    base: str,
    building: str | None = None,
    iris: str = "plenum",
) -> dict[str, int]:
    """Add the 223 statements to `g` -> counts: things given a 223 class, and
    things whose Brick class has none (`untyped`).

    `iris="file"` writes a thing that was read from a 223 file under the IRI
    it had there (what a round trip needs); the default writes everything
    under Plenum's own, so the Brick and the 223 statements meet on one node."""
    ns = Namespace(base if base.endswith(("/", "#", ":")) else base + "/")
    g.bind("s223", S223)
    g.bind("qudt", QUDT)
    g.bind("bacnet", BACNET)
    with conn.cursor() as cur:
        ids = _scope(cur, building)

        def within(*nodes: str) -> bool:
            return ids is None or all(n in ids for n in nodes)

        cur.execute(
            "select e.id::text, e.brick_class, e.name, e.kind, p.kind from entity e "
            "left join point p on p.id = e.id where e.origin <> 'operator-removed'"
        )
        things = [r for r in cur.fetchall() if within(r[0])]
        # what a 223 file said of a thing: its IRI there and its exact class
        cur.execute(
            "select t.entity_id::text, t.iri, t.s223_class, c.family from s223_thing t "
            "left join s223_class c on c.iri = t.s223_class and not c.removed"
        )
        said = {eid: (iri, cls, fam) for eid, iri, cls, fam in cur.fetchall()}
        name: dict[str, URIRef] = {}  # a row's id -> the node it is written as
        from_file: dict[str, URIRef] = {}  # a file's IRI -> that node

        def node(row_id: str, iri: str | None = None) -> URIRef:
            if row_id not in name:
                name[row_id] = URIRef(iri) if iri and iris == "file" else ns[row_id]
                if iri:
                    from_file[iri] = name[row_id]
            return name[row_id]

        of = classes_of(cur, sorted({r[1] for r in things}))
        family: dict[str, str] = {}
        untyped = 0
        for eid, brick, label, _kind, value_kind in things:
            iri, exact, exact_family = said.get(eid, (None, None, None))
            found = (exact, exact_family) if exact_family else of.get(brick)
            if found is None:
                untyped += 1
                continue
            cls, fam = found
            local = cls[len(str(S223)) :]
            if fam == "Property" and value_kind == "number" and not exact_family:
                local = _NUMBER.get(local, local)
            family[eid] = fam
            g.add((node(eid, iri), RDF.type, S223[local]))
            g.add((node(eid, iri), RDFS.label, Literal(label)))

        def link(s: str, relation: str, o: str, sf: tuple[str, ...], of_: tuple[str, ...]) -> None:
            if family.get(s) in sf and family.get(o) in of_:
                g.add((node(s), S223[relation], node(o)))

        space, equip, system = ("PhysicalSpace",), ("Equipment",), ("System",)
        cur.execute("select parent_id::text, id::text from location where parent_id is not null")
        for parent, child in cur.fetchall():
            link(parent, "contains", child, space, space)
        cur.execute(
            "select id::text, location_id::text from equipment where location_id is not null"
        )
        for eid, loc in cur.fetchall():
            link(eid, "hasPhysicalLocation", loc, equip, space)
        cur.execute(
            "select subject_id::text, predicate, object_id::text, source_system from relationship"
        )
        rows = cur.fetchall()
        inside: dict[str, str] = {}
        for s, predicate, o, _source in rows:
            if predicate in ("hasPart", "rec:includes"):
                link(s, "contains", o, equip, equip)
                link(s, "hasMember", o, system, (*equip, *system))
                if family.get(s) in equip and family.get(o) in equip:
                    inside.setdefault(o, s)
        for s, predicate, o, _source in rows:
            if predicate == "hasSetpoint":  # 0.44.0: a sensor and the setpoint it is held to
                link(s, "hasSetpoint", o, ("Property",), ("Property",))
        for s, predicate, o, source in rows:
            # a link worked out from a file's connections is said by them, below
            if predicate == "feeds" and source != "s223":
                ends = _outside(s, o, inside)
                if ends:
                    link(ends[0], "connectedTo", ends[1], equip, equip)
        stored = _stored(g, cur, building, node, family)
        cur.execute(
            """
            select p.id::text, coalesce(p.equipment_id, p.location_id, p.collection_id)::text,
                   u.qudt_iri, c.kind, c.device_instance, cp.external_id, cp.name, cp.property
            from point p
            left join unit u on u.symbol = p.unit
            left join connection_point cp on cp.id = p.connection_point_id
            left join connection c on c.id = cp.connection_id
            """
        )
        for pid, owner, unit, conn_kind, device, external_id, source_name, prop in cur.fetchall():
            if family.get(pid) != "Property":
                continue
            if pid not in stored["owned"] and family.get(owner) in (
                *equip,
                *space,
                *system,
                "Zone",
            ):
                g.add((node(owner), S223.hasProperty, node(pid)))
            if unit:
                g.add((node(pid), QUDT.hasUnit, URIRef(unit)))
            # a point read from a file has the file's own reference, kept as said
            if conn_kind == "bacnet" and external_id and pid not in said:
                ref = BNode()
                g.add((node(pid), S223.hasExternalReference, ref))
                g.add((ref, RDF.type, S223.BACnetExternalReference))
                if device is not None:
                    g.add((ref, BACNET["device-identifier"], Literal(f"device,{device}")))
                obj = _object_id(external_id)
                if obj:
                    g.add((ref, BACNET["object-identifier"], Literal(obj)))
                if source_name:
                    g.add((ref, BACNET["object-name"], Literal(source_name)))
                if prop and prop != "presentValue":
                    g.add((ref, BACNET["property-identifier"], Literal(prop)))
        design = _design(g, cur, node, family, ns)
        _rest(g, cur, building, from_file, iris)
    return {"typed": len(family), "untyped": untyped, "design": design, **stored["counts"]}


def _design(g: Graph, cur: psycopg.Cursor, node, family: dict, ns: Namespace) -> int:
    """An equipment's design facts (0.49.0) -> how many were written. 223 has
    no named property for a design capacity or a rated power: it says one as a
    quantifiable property with a fixed value, a unit, a quantity kind and the
    aspects that say what the value is (nominal for a design value, rated for
    a nameplate one). The fact's name is the property's label and its key ends
    the property's IRI, so a reader finds one the same way in every model."""
    cur.execute(
        """
        select a.entity_id::text, a.key, d.label, a.value, u.qudt_iri, d.quantity_kind, d.aspects
        from attribute_current a
        join attribute_def d on d.key = a.key and d.grp = 'design'
        left join unit u on u.symbol = coalesce(resolve_unit(a.unit), a.unit)
        where jsonb_typeof(a.value) = 'number'
        order by a.entity_id, d.ordinal, a.key
        """
    )
    written = 0
    for eid, key, label, value, unit, kind, aspects in cur.fetchall():
        if family.get(eid) not in ("Equipment", "System"):
            continue
        p = ns[f"{eid}/{key}"]
        g.add((node(eid), S223.hasProperty, p))
        g.add((p, RDF.type, S223.QuantifiableProperty))
        g.add((p, RDFS.label, Literal(label)))
        g.add((p, S223.hasValue, Literal(format(Decimal(str(value)), "f"), datatype=XSD.decimal)))
        # 223 wants a unit on every value: a ratio (a COP) is in QUDT's unit for no unit
        g.add((p, QUDT.hasUnit, URIRef(unit or "http://qudt.org/vocab/unit/UNITLESS")))
        if kind:
            g.add((p, QUDT.hasQuantityKind, URIRef(kind)))
        for aspect in aspects:
            g.add((p, S223.hasAspect, S223[f"Aspect-{aspect}"]))
        written += 1
    return written


def _stored(g: Graph, cur: psycopg.Cursor, building: str | None, node, family: dict) -> dict:
    """What 223 has that Brick does not, from the rows a file was read into:
    connection points, connections, junctions, domain spaces, and for a point
    its quantity kind, its sensor and where that looks."""
    arg = {"b": building}
    cur.execute(
        "select id::text, kind, s223_class, name, iri, medium, domain, space_id::text, "
        "zone_id::text from s223_node where %(b)s::uuid is null or building_id = %(b)s",
        arg,
    )
    nodes = cur.fetchall()
    for nid, _kind, cls, label, iri, medium, domain, space_id, zone_id in nodes:
        n = node(nid, iri)
        g.add((n, RDF.type, URIRef(cls)))
        g.add((n, RDFS.label, Literal(label)))
        if medium:
            g.add((n, S223.hasMedium, URIRef(medium)))
        if domain:
            g.add((n, S223.hasDomain, URIRef(domain)))
        if space_id and family.get(space_id) == "PhysicalSpace":
            g.add((node(space_id), S223.encloses, n))
        if zone_id and family.get(zone_id) == "Zone":
            g.add((node(zone_id), S223.hasDomainSpace, n))
    cur.execute(
        "select id::text, s223_class, name, iri, medium from s223_connection "
        "where %(b)s::uuid is null or building_id = %(b)s",
        arg,
    )
    connections = cur.fetchall()
    for cid, cls, label, iri, medium in connections:
        n = node(cid, iri)
        g.add((n, RDF.type, URIRef(cls)))
        g.add((n, RDFS.label, Literal(label)))
        if medium:
            g.add((n, S223.hasMedium, URIRef(medium)))
    cur.execute(
        "select id::text, coalesce(entity_id, node_id)::text, entity_id is not null, s223_class, "
        "name, iri, medium, connection_id::text, maps_to::text from s223_port "
        "where %(b)s::uuid is null or building_id = %(b)s",
        arg,
    )
    ports = cur.fetchall()
    written = set()
    for pid, owner, of_entity, cls, label, iri, medium, _connection, _maps in ports:
        if of_entity and family.get(owner) not in ("Equipment", "Zone", "PhysicalSpace"):
            continue  # its equipment is gone from view, or is no 223 equipment any more
        n = node(pid, iri)
        written.add(pid)
        g.add((n, RDF.type, URIRef(cls)))
        g.add((n, RDFS.label, Literal(label)))
        g.add((node(owner), S223.cnx, n))
        if medium:
            g.add((n, S223.hasMedium, URIRef(medium)))
    for pid, _owner, _of_entity, _cls, _label, _iri, _medium, connection, maps in ports:
        if pid not in written:
            continue
        if connection:
            g.add((node(pid), S223.cnx, node(connection)))
        if maps and maps in written:
            g.add((node(pid), S223.mapsTo, node(maps)))
    cur.execute(
        """
        select sp.point_id::text, sp.quantity_kind, sp.sensor_iri, sp.sensor_name,
               sp.sensor_class,
               coalesce(sp.at_port, sp.at_connection, sp.at_node, sp.at_entity)::text,
               coalesce(sp.of_port, sp.of_connection, sp.of_node)::text
        from s223_point sp
        """
    )
    owned: set[str] = set()
    sensors = 0
    others = {r[0] for r in nodes} | {r[0] for r in connections} | written
    for pid, quantity, s_iri, s_name, s_class, at, of in cur.fetchall():
        if family.get(pid) != "Property":
            continue
        p = node(pid)
        if quantity:
            g.add((p, QUDT.hasQuantityKind, URIRef(quantity)))
        if of and of in others:
            g.add((node(of), S223.hasProperty, p))
            owned.add(pid)
        if s_iri and s_class:
            s = node(pid + "-sensor", s_iri)
            sensors += 1
            g.add((s, RDF.type, URIRef(s_class)))
            g.add((s, RDFS.label, Literal(s_name or "")))
            g.add((s, S223.observes, p))
            if at and (at in family or at in others):
                g.add((s, S223.hasObservationLocation, node(at)))
    return {
        "owned": owned,
        "counts": {
            "ports": len(written),
            "connections": len(connections),
            "nodes": len(nodes),
            "sensors": sensors,
        },
    }


def _rest(
    g: Graph, cur: psycopg.Cursor, building: str | None, from_file: dict[str, URIRef], iris: str
) -> None:
    """What the files read into this building said that no table holds, as it
    was said. A statement about a thing that has since been taken out of the
    model is left out with it."""
    import gzip

    cur.execute(
        "select i.things, r.rest from s223_import i "
        "join s223_import_rest r on r.import_id = i.id "
        "where %(b)s::uuid is null or i.building_id = %(b)s order by i.loaded_at, i.id",
        {"b": building},
    )
    for things, blob in cur.fetchall():
        data = gzip.decompress(bytes(blob))
        if not data:
            continue
        kept = Graph()
        kept.parse(data=data, format="nt")
        gone = {URIRef(t) for t in things if t not in from_file}

        def as_written(term):
            return from_file.get(str(term), term) if isinstance(term, URIRef) else term

        for s, p, o in kept:
            if s in gone or o in gone:
                continue
            g.add((as_written(s), p, as_written(o)))


def _chain(node: str, inside: dict[str, str]) -> list[str]:
    chain = [node]
    while chain[-1] in inside and inside[chain[-1]] not in chain:
        chain.append(inside[chain[-1]])
    return chain


def _outside(s: str, o: str, inside: dict[str, str]) -> tuple[str, str] | None:
    """Where 223 says a feeds link between a part and something outside its unit.

    223 does not let equipment inside another equipment be connected straight to
    equipment outside it: the unit is what is connected, and the part is connected
    within it. Brick has no such rule, so a model may say that a fan inside one unit
    feeds a box that stands outside it. Each end is therefore raised to the
    outermost unit the other end is not inside. A link between a unit and its own
    part is not a connection in 223 and is left out.
    """
    up_s, up_o = _chain(s, inside), _chain(o, inside)
    if o in up_s or s in up_o:
        return None
    shared = next((n for n in up_s if n in up_o), None)
    a = up_s[up_s.index(shared) - 1] if shared else up_s[-1]
    b = up_o[up_o.index(shared) - 1] if shared else up_o[-1]
    return (a, b) if a != b else None


def export_graph(
    conn: psycopg.Connection, base: str, building: str | None = None, iris: str = "plenum"
) -> tuple[Graph, dict[str, int]]:
    """The model, or one building of it, in 223 alone."""
    g = Graph()
    g.bind("bldg", Namespace(base if base.endswith(("/", "#", ":")) else base + "/"))
    return g, add_223(g, conn, base, building, iris)
