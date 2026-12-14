"""Load an ASHRAE 223 release into `s223_class` / `s223_subclass`.

The source of truth is the standard's own ontology file, never anything typed
by hand. One copy ships inside Plenum (`data/223.ttl.gz`), so 223 works on a
host with no route out; a later release of the standard is a file to load
(`ops.s223.s223_load`). The file that is in use is the one every 223 check
and every 223 export reads its classes from.

223 writes its mediums, roles and domains as classes too (`s223:Fluid-Air` is
a class and an instance of itself), so they are rows of `s223_class` like the
equipment classes, told apart by `family`.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import re
from dataclasses import dataclass
from importlib import resources

import psycopg
from rdflib import OWL, RDF, RDFS, Graph, Namespace, URIRef

S223 = Namespace("http://data.ashrae.org/standard223#")
PACKAGED = "packaged"  # `s223_release.source` when the copy inside Plenum is in use

# The first root a class is, or is a kind of, names its family. The
# enumerations come first: a medium is also an EnumerationKind.
FAMILY_ROOTS: tuple[tuple[str, str], ...] = (
    ("Medium", "Substance-Medium"),
    ("Role", "EnumerationKind-Role"),
    ("Domain", "EnumerationKind-Domain"),
    ("Enumeration", "EnumerationKind"),
    ("Equipment", "Equipment"),
    ("Connection", "Connection"),
    ("ConnectionPoint", "ConnectionPoint"),
    ("Junction", "Junction"),
    ("Property", "Property"),
    ("PhysicalSpace", "PhysicalSpace"),
    ("DomainSpace", "DomainSpace"),
    ("Zone", "Zone"),
    ("System", "System"),
)
_REQUIRED = ("Equipment", "Connection", "ConnectionPoint", "Property")


@dataclass
class LoadStats:
    version: str
    classes: int
    subclass_edges: int
    mediums: int
    crosswalk: int  # Brick classes that have a 223 class


def packaged_bytes(name: str = "223.ttl.gz") -> bytes:
    """A file that ships inside Plenum, unzipped."""
    return gzip.decompress(resources.files("plenum.s223").joinpath("data", name).read_bytes())


def parse_release(raw: bytes, name: str) -> Graph:
    """A 223 release file's graph. Refuses a file that is not Turtle or is not
    the 223 ontology."""
    g = Graph()
    try:
        g.parse(data=raw.decode("utf-8"), format="turtle")
    except UnicodeDecodeError as exc:
        raise ValueError(f"{name} is not an ASHRAE 223 release: it is not text") from exc
    except Exception as exc:  # noqa: BLE001 - rdflib raises its parser's own errors
        raise ValueError(f"{name} is not an ASHRAE 223 release: it is not Turtle ({exc})") from exc
    missing = [c for c in _REQUIRED if (S223[c], RDFS.subClassOf, None) not in g]
    if missing:
        raise ValueError(
            f"{name} is not an ASHRAE 223 release: it does not define "
            + ", ".join(f"s223:{c}" for c in missing)
        )
    return g


def release_version(g: Graph) -> str:
    """The file's own `owl:versionInfo`, as written."""
    for s in g.subjects(RDF.type, OWL.Ontology):
        if str(s).startswith("http://data.ashrae.org/standard223"):
            v = g.value(s, OWL.versionInfo)
            if v is not None:
                return str(v)
    return ""


def in_words(version: str, source: str, loaded: object = None) -> str:
    """ "ASHRAE 223 of 2026-10-06 (packaged with Plenum)": the standard's file
    stamps itself with a date and a commit, not a release number."""
    date = re.search(r"date:(\d{4}-\d{2}-\d{2})", version)
    said = f"ASHRAE 223 of {date.group(1)}" if date else f"ASHRAE 223 ({version or 'no version'})"
    if source == PACKAGED:
        return f"{said} (packaged with Plenum)"
    return f"{said} ({source}, loaded {loaded})" if loaded else f"{said} ({source})"


def release_classes(g: Graph) -> tuple[str, dict[str, dict], dict[str, set[str]]]:
    """What a 223 graph says: its version, its classes (as `s223_class` rows,
    by IRI) and each class's parents. Nothing is written."""
    ns = str(S223)
    found = set(g.subjects(RDF.type, S223.Class)) | set(g.subjects(RDF.type, RDFS.Class))
    found |= set(g.subjects(RDFS.subClassOf, None))
    classes: dict[str, dict] = {}
    for c in found:
        if not isinstance(c, URIRef) or not str(c).startswith(ns):
            continue
        local = str(c)[len(ns) :]
        comment = g.value(c, RDFS.comment)
        classes[str(c)] = {
            "iri": str(c),
            "local_name": local,
            "label": str(g.value(c, RDFS.label) or local),
            "definition": " ".join(str(comment).split()) if comment is not None else None,
        }
    parents: dict[str, set[str]] = {c: set() for c in classes}
    for c in classes:
        for p in g.objects(URIRef(c), RDFS.subClassOf):
            if str(p) in classes and str(p) != c:
                parents[c].add(str(p))

    def lineage(c: str) -> set[str]:
        seen, stack = {c}, [c]
        while stack:
            for p in parents.get(stack.pop(), ()):
                if p not in seen:
                    seen.add(p)
                    stack.append(p)
        return seen

    for c, row in classes.items():
        up = lineage(c)
        row["family"] = next((f for f, root in FAMILY_ROOTS if ns + root in up), "Other")
    return release_version(g), classes, parents


def crosswalk_rows() -> list[tuple[str, str]]:
    """Plenum's own Brick-to-223 table, as shipped: (Brick curie, 223 local name)."""
    text = packaged_bytes("brick-223.csv.gz").decode("utf-8")
    return [
        (r["brick"], r["s223"])
        for r in csv.DictReader(io.StringIO(text))
        if r.get("brick") and not r["brick"].startswith("#")
    ]


_BRICK_NS = {"brick": "https://brickschema.org/schema/Brick#", "rec": "https://w3id.org/rec#"}


def _brick_iri(curie: str) -> str:
    prefix, _, local = curie.partition(":")
    return _BRICK_NS.get(prefix, _BRICK_NS["brick"]) + local


def _store(
    conn: psycopg.Connection, classes: dict[str, dict], parents: dict[str, set[str]]
) -> tuple[int, int]:
    """Upsert the classes, mark the ones the release no longer has, replace the
    subclass edges and the shipped crosswalk -> (edges, crosswalk rows)."""
    with conn.cursor() as cur:
        cur.executemany(
            """
            insert into s223_class (iri, local_name, label, definition, family, removed)
            values (%(iri)s, %(local_name)s, %(label)s, %(definition)s, %(family)s, false)
            on conflict (iri) do update set
                local_name = excluded.local_name, label = excluded.label,
                definition = excluded.definition, family = excluded.family, removed = false
            """,
            list(classes.values()),
        )
        cur.execute(
            "update s223_class set removed = true where not removed and iri <> all(%s)",
            (list(classes),),
        )
        edges = [(c, p) for c, ps in parents.items() for p in ps]
        cur.execute("delete from s223_subclass")
        cur.executemany("insert into s223_subclass (class_iri, parent_iri) values (%s, %s)", edges)
        rows = [
            (_brick_iri(brick), str(S223) + local)
            for brick, local in crosswalk_rows()
            if str(S223) + local in classes
        ]
        cur.execute("delete from brick_s223")
        cur.executemany("insert into brick_s223 (brick_iri, s223_iri) values (%s, %s)", rows)
    return len(edges), len(rows)


def load_release(
    conn: psycopg.Connection,
    raw: bytes | None = None,
    source: str = PACKAGED,
    by: str | None = None,
    previous: str | None = None,
    summary: str | None = None,  # JSON text
) -> LoadStats:
    """Load a release: the copy inside Plenum (`raw` None) or a file's bytes.
    A file is kept, so the checks use exactly it. Does not commit."""
    packaged = raw is None
    data = packaged_bytes() if raw is None else raw
    version, classes, parents = release_classes(parse_release(data, source))
    edges, crosswalk = _store(conn, classes, parents)
    with conn.cursor() as cur:
        cur.execute("delete from s223_release")
        cur.execute(
            "insert into s223_release (version, source, sha256, turtle, loaded_by, previous, "
            "summary) values (%s, %s, %s, %s, %s, %s, %s::jsonb)",
            (
                version,
                PACKAGED if packaged else source,
                hashlib.sha256(data).hexdigest(),
                None if packaged else gzip.compress(data),
                by,
                previous,
                summary,
            ),
        )
    return LoadStats(
        version=version,
        classes=len(classes),
        subclass_edges=edges,
        mediums=sum(1 for r in classes.values() if r["family"] == "Medium"),
        crosswalk=crosswalk,
    )


def ensure_loaded(conn: psycopg.Connection) -> bool:
    """Load the packaged release where no 223 release is loaded yet -> whether
    it did. What makes 223 need no step of its own after an upgrade. Does not
    commit."""
    with conn.cursor() as cur:
        cur.execute("select 1 from s223_release")
        if cur.fetchone():
            return False
    load_release(conn)
    return True


def stored_release(conn: psycopg.Connection) -> tuple[bytes, str]:
    """-> (the release file in use, which one in words)."""
    with conn.cursor() as cur:
        cur.execute("select version, source, turtle, loaded_at::date from s223_release")
        row = cur.fetchone()
    if row is None or row[2] is None:
        raw = packaged_bytes()
        version = row[0] if row else release_version(parse_release(raw, PACKAGED))
        return raw, in_words(version, PACKAGED)
    return gzip.decompress(bytes(row[2])), in_words(row[0], row[1], row[3])
