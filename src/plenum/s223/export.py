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
- equipment that feeds equipment: `s223:connectedTo`, in the direction of flow, said on
  the unit when an end is a part inside one (see `_outside`).

223 describes far more than that: the inlets and outlets of each equipment,
the ducts and pipes between them and what flows in each. Plenum does not
hold those yet and writes none of them: nothing here is made up to satisfy
the standard. The 223 check says what is absent.
"""

from __future__ import annotations

import re

import psycopg
from rdflib import RDF, RDFS, BNode, Graph, Literal, Namespace, URIRef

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
    g: Graph, conn: psycopg.Connection, base: str, building: str | None = None
) -> dict[str, int]:
    """Add the 223 statements to `g` -> counts: things given a 223 class, and
    things whose Brick class has none (`untyped`)."""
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
        of = classes_of(cur, sorted({r[1] for r in things}))
        family: dict[str, str] = {}
        untyped = 0
        for eid, brick, name, _kind, value_kind in things:
            found = of.get(brick)
            if found is None:
                untyped += 1
                continue
            iri, fam = found
            local = iri[len(str(S223)) :]
            if fam == "Property" and value_kind == "number":
                local = _NUMBER.get(local, local)
            family[eid] = fam
            g.add((ns[eid], RDF.type, S223[local]))
            g.add((ns[eid], RDFS.label, Literal(name)))

        def link(s: str, relation: str, o: str, sf: tuple[str, ...], of_: tuple[str, ...]) -> None:
            if family.get(s) in sf and family.get(o) in of_:
                g.add((ns[s], S223[relation], ns[o]))

        space, equip, system = ("PhysicalSpace",), ("Equipment",), ("System",)
        cur.execute("select parent_id::text, id::text from location where parent_id is not null")
        for parent, child in cur.fetchall():
            link(parent, "contains", child, space, space)
        cur.execute(
            "select id::text, location_id::text from equipment where location_id is not null"
        )
        for eid, loc in cur.fetchall():
            link(eid, "hasPhysicalLocation", loc, equip, space)
        cur.execute("select subject_id::text, predicate, object_id::text from relationship")
        rows = cur.fetchall()
        inside: dict[str, str] = {}
        for s, predicate, o in rows:
            if predicate in ("hasPart", "rec:includes"):
                link(s, "contains", o, equip, equip)
                link(s, "hasMember", o, system, (*equip, *system))
                if family.get(s) in equip and family.get(o) in equip:
                    inside.setdefault(o, s)
        for s, predicate, o in rows:
            if predicate == "feeds":
                ends = _outside(s, o, inside)
                if ends:
                    link(ends[0], "connectedTo", ends[1], equip, equip)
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
            if family.get(owner) in (*equip, *space, *system, "Zone"):
                g.add((ns[owner], S223.hasProperty, ns[pid]))
            if unit:
                g.add((ns[pid], QUDT.hasUnit, URIRef(unit)))
            if conn_kind == "bacnet" and external_id:
                ref = BNode()
                g.add((ns[pid], S223.hasExternalReference, ref))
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
    return {"typed": len(family), "untyped": untyped}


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
    conn: psycopg.Connection, base: str, building: str | None = None
) -> tuple[Graph, dict[str, int]]:
    """The model, or one building of it, in 223 alone."""
    g = Graph()
    g.bind("bldg", Namespace(base if base.endswith(("/", "#", ":")) else base + "/"))
    return g, add_223(g, conn, base, building)
