"""Export the model as a Brick graph (RDF, Turtle).

This is what makes "Brick-modeled" checkable: the output validates against the
Brick SHACL shapes and loads into any Brick-aware tool (BuildingMOTIF, a
triplestore, a SPARQL client) without that tool knowing Postgres exists.

Entities become `<site-ns>/<uuid> a brick:<Class> ; rdfs:label "name"`.
A building's other names (its aliases) become skos:altLabel beside that label,
the vocabulary Brick itself uses for labels and definitions.
Location containment becomes brick:hasPart / brick:isPartOf. Relationships
become the Brick predicate they're stored under. Area and height attributes
become Brick entity properties with QUDT units where the unit is known.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from rdflib import OWL, RDF, RDFS, SKOS, XSD, BNode, Graph, Literal, Namespace, URIRef

BRICK = Namespace("https://brickschema.org/schema/Brick#")
REC = Namespace("https://w3id.org/rec#")
UNIT = Namespace("http://qudt.org/vocab/unit/")
PREDICATE_NS = {"brick": BRICK, "rec": REC}


def predicate_iri(name: str) -> URIRef:
    """`feeds` -> brick:feeds; `rec:includes` -> rec:includes."""
    prefix, _, local = name.rpartition(":")
    return PREDICATE_NS.get(prefix or "brick", BRICK)[local]


UNIT_IRIS = {
    "ft2": UNIT["FT2"],
    "ft²": UNIT["FT2"],
    "sqft": UNIT["FT2"],
    "sq ft": UNIT["FT2"],
    "sf": UNIT["FT2"],
    "m2": UNIT["M2"],
    "m²": UNIT["M2"],
    "sqm": UNIT["M2"],
    "ft": UNIT["FT"],
    "m": UNIT["M"],
    "in": UNIT["IN"],
}
ENTITY_PROPERTIES = {"area": BRICK.area, "height": BRICK.height}


@dataclass(frozen=True)
class EntityRow:
    id: str
    brick_class: str  # full IRI
    name: str


@dataclass(frozen=True)
class ParentRow:
    child_id: str
    parent_id: str


@dataclass(frozen=True)
class RelationshipRow:
    subject_id: str
    predicate: str  # Brick local name, or a CURIE such as rec:includes
    object_id: str


@dataclass(frozen=True)
class AttributeRow:
    entity_id: str
    key: str
    value: object
    unit: str | None


def build_graph(
    base: str,
    entities: Iterable[EntityRow],
    parents: Iterable[ParentRow] = (),
    relationships: Iterable[RelationshipRow] = (),
    attributes: Iterable[AttributeRow] = (),
    alt_names: Iterable[tuple[str, str]] = (),
) -> Graph:
    """Assemble a Brick graph from rows. Pure: no database access.

    `alt_names` are (entity id, other name) pairs."""
    ns = Namespace(base if base.endswith(("/", "#", ":")) else base + "/")
    g = Graph()
    g.bind("brick", BRICK)
    g.bind("rec", REC)
    g.bind("unit", UNIT)
    g.bind("bldg", ns)

    for e in entities:
        node = ns[e.id]
        g.add((node, RDF.type, URIRef(e.brick_class)))
        g.add((node, RDFS.label, Literal(e.name)))

    for entity_id, other in alt_names:
        g.add((ns[entity_id], SKOS.altLabel, Literal(other)))

    for p in parents:
        g.add((ns[p.parent_id], BRICK.hasPart, ns[p.child_id]))
        g.add((ns[p.child_id], BRICK.isPartOf, ns[p.parent_id]))

    for r in relationships:
        g.add((ns[r.subject_id], predicate_iri(r.predicate), ns[r.object_id]))

    for a in attributes:
        if a.key == "virtual_meter":
            # Brick's isVirtualMeter: an entity property whose value is a boolean
            if a.value is True:
                shape = BNode()
                g.add((ns[a.entity_id], BRICK.isVirtualMeter, shape))
                g.add((shape, BRICK.value, Literal(True)))
            continue
        prop = ENTITY_PROPERTIES.get(a.key)
        if prop is None:
            continue
        shape = BNode()
        g.add((ns[a.entity_id], prop, shape))
        g.add((shape, BRICK.value, Literal(a.value, datatype=XSD.decimal)))
        unit_iri = UNIT_IRIS.get((a.unit or "").strip().lower())
        if unit_iri is not None:
            g.add((shape, BRICK.hasUnit, unit_iri))

    return g


def export_graph(conn, base: str) -> Graph:
    """Read the whole model from Postgres and build the graph."""
    with conn.cursor() as cur:
        cur.execute("select id::text, brick_class, name from entity")
        entities = [EntityRow(*row) for row in cur.fetchall()]
        cur.execute("select id::text, parent_id::text from location where parent_id is not null")
        parents = [ParentRow(*row) for row in cur.fetchall()]
        cur.execute("select subject_id::text, predicate, object_id::text from relationship")
        relationships = [RelationshipRow(*row) for row in cur.fetchall()]
        # where an equipment physically is: Brick's hasLocation (what it serves is `feeds`)
        cur.execute(
            "select id::text, 'hasLocation', location_id::text from equipment "
            "where location_id is not null union all "
            "select id::text, 'hasLocation', location_id::text from collection "
            "where location_id is not null"
        )
        relationships += [RelationshipRow(*row) for row in cur.fetchall()]
        # whose point it is (an equipment's, or a space's own). An equipment's
        # point that sits in one room is a point of that room as well: Brick's
        # shapes refuse hasLocation on a point ("Points cannot have locations;
        # use 'isPointOf' instead"), and a point may be a point of both.
        # A loop's or a system's point is one of the things it groups, not its
        # point: Brick keeps isPointOf for equipment, locations and spaces, and
        # (1.5) lists Point among what a Loop `rec:includes` — the same word
        # its equipment are grouped with (`part_predicate`). 0.18.3 wrote
        # `hasPart`, which Brick 1.5 warns about on a loop.
        cur.execute(
            "select coalesce(equipment_id, location_id)::text, 'hasPoint', id::text from point "
            "where collection_id is null "
            "union all select collection_id::text, 'rec:includes', id::text from point "
            "where collection_id is not null "
            "union all select id::text, 'isPointOf', located_in::text from point "
            "where located_in is not null"
        )
        relationships += [RelationshipRow(*row) for row in cur.fetchall()]
        cur.execute("select entity_id::text, key, value, unit from attribute_current")
        attributes = [AttributeRow(*row) for row in cur.fetchall()]
        # names the owner added under a Brick class, where something uses one: the
        # graph says what they are (a subclass of that Brick class), Brick's way to extend
        cur.execute(
            """
            select b.iri, b.label, s.parent_iri from brick_class b
            join brick_subclass s on s.class_iri = b.iri
            where b.brick_version = 'owner'
              and exists (select 1 from entity e where e.brick_class = b.iri)
            """
        )
        own = cur.fetchall()
        cur.execute("select entity_id::text, name from alt_name order by entity_id, name")
        alt_names = cur.fetchall()
    g = build_graph(base, entities, parents, relationships, attributes, alt_names)
    for iri, label, parent_iri in own:
        g.add((URIRef(iri), RDF.type, OWL.Class))
        g.add((URIRef(iri), RDFS.subClassOf, URIRef(parent_iri)))
        if label:
            g.add((URIRef(iri), RDFS.label, Literal(label)))
    return g
