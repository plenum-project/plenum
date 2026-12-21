"""Load the Brick release (with bundled REC) into `brick_class` / `brick_subclass`.

The source of truth is the ontology shipped inside the `brickschema` package,
not anything typed by hand. Re-running upserts: a Brick upgrade is `pip
install -U brickschema && plenum brick-load`.
"""

from __future__ import annotations

import gzip
import hashlib
from dataclasses import dataclass
from pathlib import Path

import psycopg
from rdflib import OWL, RDF, RDFS, SKOS, Namespace, URIRef

BRICK = Namespace("https://brickschema.org/schema/Brick#")
REC = Namespace("https://w3id.org/rec#")
TAG = Namespace("https://brickschema.org/schema/BrickTag#")
QUDT = Namespace("http://qudt.org/schema/qudt/")
DIMENSIONLESS = URIRef("http://qudt.org/vocab/quantitykind/Dimensionless")
PREFIXES = {str(BRICK): "brick", str(REC): "rec"}

KIND_ROOTS = [
    ("Location", {REC.Space, BRICK.Location}),
    ("Equipment", {BRICK.Equipment}),
    ("Point", {BRICK.Point}),
    ("Collection", {BRICK.Collection, REC.Collection}),
]


@dataclass
class LoadStats:
    brick_version: str
    classes: int
    subclass_edges: int
    deprecated: int


def _curie(iri: URIRef) -> str | None:
    s = str(iri)
    for ns, prefix in PREFIXES.items():
        if s.startswith(ns):
            return f"{prefix}:{s[len(ns) :]}"
    return None


def _ontology(path: str | Path | None = None):
    """The Brick graph: the copy that ships with `brickschema`, or a Brick
    release file (Brick.ttl from Brick's own releases page). The packaged copy
    can trail the published release of the same version number — the 1.5.0 in
    brickschema 0.8.0 predates the Plant classes that the published 1.5.0
    has — so a named file is how a deployment takes the release as published."""
    if path is not None:
        if not Path(path).is_file():
            raise FileNotFoundError(f"no Brick file at {path}")
        return parse_release(Path(path).read_bytes(), str(path))
    import brickschema  # heavy import; only when loading

    return brickschema.Graph(load_brick=True)


# Kinds of meter Brick does not have, offered to every owner (0.11.8): water
# meters by what the water is for. Additions to Brick, each under the Brick
# class it is a kind of, stored and marked like a class an owner adds
# (`urn:plenum:own#…`, brick_version 'owner'), so the export says each is a
# subclass of its Brick parent. Migration 0035 adds the same seven to a
# database whose Brick is already loaded.
# 0.30.5: steam. Brick has no steam meter, and every owner with district or
# plant steam was adding one by hand under a name of their own. Steam Meter
# sits directly under Meter, so steam is a utility like gas; Building Steam
# Meter is also a Building Meter, which is what makes a meter the one a
# building's total is read from. A class is added after its parents, so the
# order below matters. Migration 0071 adds the two to a loaded database.
STARTER_CLASSES: tuple[tuple[str, str, str | tuple[str, ...]], ...] = (
    ("Irrigation_Water_Meter", "Irrigation Water Meter", "brick:Water_Meter"),
    ("Domestic_Water_Meter", "Domestic Water Meter", "brick:Water_Meter"),
    ("Fire_Water_Meter", "Fire Water Meter", "brick:Water_Meter"),
    ("Reclaimed_Water_Meter", "Reclaimed Water Meter", "brick:Water_Meter"),
    ("Makeup_Water_Meter", "Makeup Water Meter", "brick:Water_Meter"),
    ("Heating_Hot_Water_Meter", "Heating Hot Water Meter", "brick:Hot_Water_Meter"),
    ("Domestic_Hot_Water_Meter", "Domestic Hot Water Meter", "brick:Hot_Water_Meter"),
    ("Steam_Meter", "Steam Meter", "brick:Meter"),
    ("Building_Steam_Meter", "Building Steam Meter", ("own:Steam_Meter", "brick:Building_Meter")),
)
OWN_IRI = "urn:plenum:own#"


def _add_starter_classes(conn: psycopg.Connection) -> None:
    """Each starter class whose parents are all loaded and which is not there
    yet. One an owner already added under that name is left as it is."""
    with conn.cursor() as cur:
        for local, label, parent in STARTER_CLASSES:
            parents = (parent,) if isinstance(parent, str) else parent
            cur.execute(
                "select iri from brick_class where curie = any(%s) and not deprecated",
                (list(parents),),
            )
            iris = [r[0] for r in cur.fetchall()]
            if len(iris) < len(parents):
                continue
            cur.execute(
                "insert into brick_class (iri, curie, local_name, label, kind, brick_version) "
                "values (%s, %s, %s, %s, 'Equipment', 'owner') on conflict (iri) do nothing",
                (OWN_IRI + local, "own:" + local, local, label),
            )
            if cur.rowcount:
                for iri in iris:
                    cur.execute(
                        "insert into brick_subclass (class_iri, parent_iri) values (%s, %s)",
                        (OWN_IRI + local, iri),
                    )


def parse_release(raw: bytes, name: str, validating: bool = False):
    """A Brick release file's graph. Refuses a file that is not Turtle or is
    not Brick. `validating`: a `brickschema.Graph`, which a check needs; the
    class table only needs to read it."""
    if validating:
        import brickschema  # heavy import; only when validating

        g = brickschema.Graph()
    else:
        from rdflib import Graph

        g = Graph()
    try:
        g.parse(data=raw.decode("utf-8"), format="turtle")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{name} is not a Brick release: it is not text") from exc
    except Exception as exc:  # noqa: BLE001 - rdflib raises its parser's own errors
        raise ValueError(f"{name} is not a Brick release: it is not Turtle ({exc})") from exc
    missing = [c for c in ("Equipment", "Point", "Location") if (BRICK[c], None, None) not in g]
    if missing:
        raise ValueError(
            f"{name} is not a Brick release: it does not define "
            + ", ".join(f"brick:{c}" for c in missing)
        )
    return g


def _keep_release(conn: psycopg.Connection, path: str | Path | None, version: str) -> None:
    """Keep the release file that was loaded, so the model is validated against
    the Brick it was built from (`stored_release`). The packaged copy is not
    kept: it is on the host already, and loading it means it is the one in use."""
    with conn.cursor() as cur:
        cur.execute("delete from brick_release")
        if path is None:
            return
        _insert_release(cur, version, Path(path).name, Path(path).read_bytes())


def _insert_release(
    cur: psycopg.Cursor,
    version: str,
    source: str,
    raw: bytes,
    by: str | None = None,
    previous: str | None = None,
    summary: str | None = None,  # JSON text
) -> None:
    cur.execute(
        "insert into brick_release (version, source, sha256, turtle, loaded_by, previous, summary) "
        "values (%s, %s, %s, %s, %s, %s, %s::jsonb)",
        (
            version,
            source,
            hashlib.sha256(raw).hexdigest(),
            gzip.compress(raw),
            by,
            previous,
            summary,
        ),
    )


def stored_release(conn: psycopg.Connection):
    """-> (graph, "Brick 1.5.0 (Brick.ttl, loaded 2026-11-13)") for the release
    file that is loaded, or None when the packaged copy is the one in use."""
    with conn.cursor() as cur:
        cur.execute("select version, source, turtle, loaded_at::date from brick_release")
        row = cur.fetchone()
    if row is None:
        return None
    version, source, turtle, loaded = row
    import brickschema  # heavy import; only when validating

    g = brickschema.Graph()
    g.parse(data=gzip.decompress(bytes(turtle)).decode("utf-8"), format="turtle")
    return g, f"Brick {version} ({source}, loaded {loaded})"


def release_classes(g) -> tuple[str, dict[URIRef, dict], dict[URIRef, set[URIRef]]]:
    """What a Brick graph says: its version, its classes (as `brick_class`
    rows) and each class's parents. Nothing is written."""
    version = str(
        g.value(URIRef("https://brickschema.org/schema/1.5/Brick"), OWL.versionInfo) or ""
    )
    if not version:
        for s, _, o in g.triples((None, OWL.versionInfo, None)):
            if str(s).startswith("https://brickschema.org/schema/"):
                version = str(o)
                break

    # Brick declares its classes owl:Class; REC declares most of its room
    # classes rdfs:Class (+ sh:NodeShape). Take both, plus anything in our
    # namespaces that participates in rdfs:subClassOf.
    candidates = set(g.subjects(RDF.type, OWL.Class)) | set(g.subjects(RDF.type, RDFS.Class))
    candidates |= set(g.subjects(RDFS.subClassOf, None))
    classes: dict[URIRef, dict] = {}
    for c in candidates:
        curie = _curie(c)
        if curie is None or not isinstance(c, URIRef):
            continue
        classes[c] = {
            "iri": str(c),
            "curie": curie,
            "local_name": curie.split(":", 1)[1],
            "label": str(g.value(c, RDFS.label) or curie.split(":", 1)[1]),
            # Brick defines a class with skos:definition, REC with rdfs:comment
            "definition": (lambda v: " ".join(str(v).split()) if v is not None else None)(
                g.value(c, SKOS.definition) or g.value(c, RDFS.comment)
            ),
            "deprecated": bool(g.value(c, OWL.deprecated)),
            "replaced_by": (lambda v: str(v) if v is not None else None)(
                g.value(c, BRICK.isReplacedBy)
            ),
        }

    parents: dict[URIRef, set[URIRef]] = {c: set() for c in classes}
    for c in classes:
        for p in g.objects(c, RDFS.subClassOf):
            if p in classes:
                parents[c].add(p)

    def ancestors(c: URIRef) -> set[URIRef]:
        seen: set[URIRef] = set()
        stack = [c]
        while stack:
            x = stack.pop()
            for p in parents.get(x, ()):
                if p not in seen:
                    seen.add(p)
                    stack.append(p)
        return seen

    for c, row in classes.items():
        lineage = ancestors(c) | {c}
        row["kind"] = next((k for k, roots in KIND_ROOTS if lineage & roots), "Other")
        quantity = g.value(c, BRICK.hasQuantity)
        row["quantity"] = _last(quantity) if quantity is not None else None
        row["no_unit"] = True if _is_count(g, c, quantity) else None
    return version, classes, parents


def _last(iri: URIRef) -> str:
    """`http://qudt.org/vocab/quantitykind/Temperature` -> `Temperature`."""
    return str(iri).rstrip("/#").replace("#", "/").rsplit("/", 1)[-1]


def _is_count(g, c: URIRef, quantity) -> bool:
    """Whether the ontology says a class is a count, a number with no unit
    (0.45.4): Brick gives it its Count tag (Occupancy Count Sensor, On Off
    Cycle Count Sensor), or its quantity is one Brick defines as a kind of
    Dimensionless with no unit it may be given (Occupancy Count). Brick's
    Dimensionless quantity alone says nothing: Brick puts energy usage
    sensors and deadband setpoints under it, and those have units."""
    if (c, BRICK.hasAssociatedTag, TAG.Count) in g:
        return True
    if quantity is None or not str(quantity).startswith(str(BRICK)):
        return False
    return (quantity, SKOS.broader, DIMENSIONLESS) in g and not any(
        g.objects(quantity, QUDT.applicableUnit)
    )


def _store_classes(
    conn: psycopg.Connection,
    version: str,
    classes: dict[URIRef, dict],
    parents: dict[URIRef, set[URIRef]],
) -> int:
    """Upsert the classes and replace the release's own subclass edges ->
    the number of edges. Classes are added and updated, never removed."""
    with conn.cursor() as cur:
        cur.executemany(
            """
            insert into brick_class
                (iri, curie, local_name, label, kind, brick_version, deprecated, replaced_by,
                 definition, quantity, no_unit)
            values (%(iri)s, %(curie)s, %(local_name)s, %(label)s, %(kind)s, %(v)s,
                    %(deprecated)s, %(replaced_by)s, %(definition)s, %(quantity)s, %(no_unit)s)
            on conflict (iri) do update set
                curie = excluded.curie, local_name = excluded.local_name,
                label = excluded.label, kind = excluded.kind,
                brick_version = excluded.brick_version,
                deprecated = excluded.deprecated, replaced_by = excluded.replaced_by,
                definition = excluded.definition, quantity = excluded.quantity,
                no_unit = excluded.no_unit
            """,
            [dict(row, v=version) for row in classes.values()],
        )
        edges = [(str(c), str(p)) for c, ps in parents.items() for p in ps]
        # the release's own edges are replaced; an owner-added class keeps its place
        # under its Brick parent (ops.points.add_point_class)
        cur.execute("delete from brick_subclass where class_iri not like 'urn:plenum:own#%'")
        cur.executemany("insert into brick_subclass (class_iri, parent_iri) values (%s, %s)", edges)
    return len(edges)


def load_ontology(conn: psycopg.Connection, path: str | Path | None = None) -> LoadStats:
    version, classes, parents = release_classes(_ontology(path))
    edges = _store_classes(conn, version, classes, parents)
    _keep_release(conn, path, version)
    _add_starter_classes(conn)
    conn.commit()
    return LoadStats(
        brick_version=version,
        classes=len(classes),
        subclass_edges=edges,
        deprecated=sum(1 for r in classes.values() if r["deprecated"]),
    )


def load_release(
    conn: psycopg.Connection,
    raw: bytes,
    source: str,
    by: str,
    previous: str | None,
    summary: str | None,
) -> LoadStats:
    """Load a release from its text, as `load_ontology` loads a file, and
    record who loaded it, what it replaced and what it changed for the model
    (`ops.brick_upgrade`). Does not commit: the caller's transaction also
    clears the pending release."""
    version, classes, parents = release_classes(parse_release(raw, source))
    edges = _store_classes(conn, version, classes, parents)
    with conn.cursor() as cur:
        cur.execute("delete from brick_release")
        _insert_release(cur, version, source, raw, by, previous, summary)
    _add_starter_classes(conn)
    return LoadStats(
        brick_version=version,
        classes=len(classes),
        subclass_edges=edges,
        deprecated=sum(1 for r in classes.values() if r["deprecated"]),
    )
