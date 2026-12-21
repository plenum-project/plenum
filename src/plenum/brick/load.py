"""Load the Brick release (with bundled REC) into `brick_class` / `brick_subclass`.

The source of truth is a Brick release, not anything typed by hand: the copy
shipped inside the `brickschema` package, or a release file, which is kept in
`brick_release`. Re-running upserts.

What Plenum works out of the ontology (a class's kind, its quantity, whether
it is a count) can grow in a release of Plenum. `refresh` works it out again
from the Brick already loaded, with no file to hand (0.46.0), and
`ops.migrate` does that by itself when `DERIVED` moved since the last load.
"""

from __future__ import annotations

import gzip
import hashlib
import urllib.request
from collections.abc import Callable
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
    source: str = ""  # which Brick, in words (`refresh`)


# What Plenum works out of a Brick release, by the Plenum release that last
# changed it. Move it when `release_classes` derives something new, so that
# `plenum migrate` (and `plenum upgrade`) works it out again from the Brick
# already loaded: 0.45.4 kept each class's quantity and whether it is a count.
DERIVED = "0.45.4"
DERIVED_SETTING = "brick_derived"

# Brick's own release files (github.com/BrickSchema/Brick/releases), by version
BRICK_RELEASE_URL = "https://github.com/BrickSchema/Brick/releases/download/v{version}/Brick.ttl"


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
    _mark_derived(conn)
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
    _mark_derived(conn)
    return LoadStats(
        brick_version=version,
        classes=len(classes),
        subclass_edges=edges,
        deprecated=sum(1 for r in classes.values() if r["deprecated"]),
    )


# --- working it out again, with no file to hand (0.46.0) -------------------


class RefreshError(RuntimeError):
    """The Brick in use could not be found again; the message says what to do."""


def _mark_derived(conn: psycopg.Connection) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "insert into setting (key, value) values (%s, %s) "
            "on conflict (key) do update set value = excluded.value, updated_at = now()",
            (DERIVED_SETTING, DERIVED),
        )


# The migrations seed a few dozen classes so that a model can be started
# before Brick is loaded; a Brick release has well over a thousand.
_LOADED_AT_LEAST = 500


def loaded_version(conn: psycopg.Connection) -> str | None:
    """The Brick version most of the loaded classes carry, or None when no
    Brick release is loaded. Classes are never removed, so a class an older
    release had and a newer one dropped keeps the older version: the most is
    the one loaded last."""
    with conn.cursor() as cur:
        cur.execute(
            "select brick_version, count(*) from brick_class where brick_version <> 'owner' "
            "group by brick_version order by count(*) desc, brick_version desc"
        )
        rows = cur.fetchall()
    if sum(n for _, n in rows) < _LOADED_AT_LEAST:
        return None
    return rows[0][0]


def needs_refresh(conn: psycopg.Connection) -> bool:
    """Whether Brick is loaded and was last worked out by an older Plenum
    than `DERIVED` says. Writes nothing."""
    if loaded_version(conn) is None:
        return False
    with conn.cursor() as cur:
        cur.execute("select value from setting where key = %s", (DERIVED_SETTING,))
        row = cur.fetchone()
    return row is None or row[0] != DERIVED


def _missing_classes(conn: psycopg.Connection, version: str, classes: dict) -> list[str]:
    """The loaded classes of `version` that `classes` does not have: a copy
    that lacks any is not the release that was loaded."""
    with conn.cursor() as cur:
        cur.execute(
            "select curie from brick_class where brick_version = %s and iri <> all(%s) "
            "order by curie",
            (version, [str(c) for c in classes]),
        )
        return [r[0] for r in cur.fetchall()]


def fetch_release(version: str, timeout: float = 60) -> bytes:
    """Brick's own release file of `version`, from its releases on GitHub.
    Honours HTTPS_PROXY. Raises OSError when it cannot be reached."""
    url = BRICK_RELEASE_URL.format(version=version)
    req = urllib.request.Request(url, headers={"User-Agent": "plenum"})  # noqa: S310 - https
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - a fixed https address
        return resp.read()


def refresh(conn: psycopg.Connection, fetch: Callable[[str], bytes] | None = None) -> LoadStats:
    """Work out again what Plenum derives from the Brick already loaded, with
    no file to hand. Commits. In order:

    1. the release file kept when it was loaded (`brick_release`), checked
       against the sha256 kept with it;
    2. where none is kept (the packaged copy was loaded, or a file before
       0.11.7), the copy packaged with brickschema, if it is the same version
       and has every class that was loaded;
    3. else Brick's own release file of that version from github.com
       (`fetch`), checked the same way, and kept from then on.

    Raises RefreshError, saying what to do, when none of them will serve."""
    version = loaded_version(conn)
    if version is None:
        raise RefreshError("no Brick is loaded yet: run `plenum brick-load` to load it")
    with conn.cursor() as cur:
        cur.execute("select version, source, sha256, turtle, loaded_at::date from brick_release")
        kept = cur.fetchone()
    if kept is not None and kept[3] is not None:
        kept_version, source, sha, turtle, loaded = kept
        raw = gzip.decompress(bytes(turtle))
        if sha and hashlib.sha256(raw).hexdigest() != sha:
            raise RefreshError(
                f"the kept copy of {source} does not match the sha256 kept with it: "
                "load the file again with `plenum brick-load --file Brick.ttl`"
            )
        words = f"the copy of {source} kept when it was loaded ({loaded})"
        found_version, classes, parents = release_classes(parse_release(raw, source))
        return _rederive(conn, found_version, classes, parents, words)

    tried: list[str] = []
    try:
        import brickschema  # noqa: F401 - the 'brick' extra
    except ImportError:
        tried.append("the copy packaged with brickschema is not installed (the 'brick' extra)")
    else:
        found_version, classes, parents = release_classes(_ontology(None))
        missing = _missing_classes(conn, version, classes) if found_version == version else []
        if found_version == version and not missing:
            words = f"the copy packaged with brickschema (Brick {version})"
            return _rederive(conn, version, classes, parents, words)
        tried.append(
            f"the packaged copy is Brick {found_version}"
            + (f" without {len(missing)} of the classes loaded" if missing else "")
        )

    url = BRICK_RELEASE_URL.format(version=version)
    try:
        raw = (fetch or fetch_release)(version)
    except OSError as exc:
        reason = getattr(exc, "reason", None) or exc
        raise RefreshError(
            f"Brick {version} was loaded from a file Plenum did not keep, and "
            + "; ".join(tried)
            + f". Fetching it from {url} failed ({reason}). Download that file on a "
            "machine that can, copy it here and run `plenum brick-load --file Brick.ttl`."
        ) from exc
    source = f"Brick.ttl (v{version}, github.com/BrickSchema/Brick)"
    found_version, classes, parents = release_classes(parse_release(raw, source))
    missing = _missing_classes(conn, version, classes)
    if found_version != version or missing:
        raise RefreshError(
            f"the file at {url} is Brick {found_version or 'of no version'}"
            + (f" and lacks {', '.join(missing[:5])}" if missing else "")
            + ": it is not the release that was loaded. Load the file you used with "
            "`plenum brick-load --file Brick.ttl`."
        )
    with conn.cursor() as cur:
        cur.execute("delete from brick_release")
        _insert_release(cur, version, source, raw)
    return _rederive(conn, version, classes, parents, f"{source}, fetched and kept")


def _rederive(
    conn: psycopg.Connection,
    version: str,
    classes: dict,
    parents: dict,
    words: str,
) -> LoadStats:
    edges = _store_classes(conn, version, classes, parents)
    _add_starter_classes(conn)
    _mark_derived(conn)
    conn.commit()
    return LoadStats(
        brick_version=version,
        classes=len(classes),
        subclass_edges=edges,
        deprecated=sum(1 for r in classes.values() if r["deprecated"]),
        source=words,
    )
