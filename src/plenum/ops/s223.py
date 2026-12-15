"""ASHRAE Standard 223 beside Brick (0.36.0).

Brick stays the model's ontology. 223 is a second standard the same model is
said in, and everything Plenum knows of it comes from the standard's own
release file: its classes, and its mediums, roles and domains (`s223_class`).

- `s223_release`    which 223 release is in use
- `s223_load`       load another release from its file: a dry run says what it
                    changes for this model before anything is replaced
- `s223_crosswalk`  which 223 class each Brick class in use is written as
- `set_s223_class`  an owner's own answer for one Brick class
- `s223_mediums`    what can flow along a `feeds` link (the standard's list)
- `set_medium`      what does flow along one (in `ops.mechanical`)
- `s223_check`      check one building against 223's own rules
- `export_223`      the model, or one building, as 223 Turtle

What 223 has and Plenum does not hold yet is not made up: the inlets and
outlets of each equipment, the ducts and pipes between them, sensors as
equipment. The check reports each as not recorded.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg
import psycopg.sql

from plenum.ops.edit import ACTOR, _resolve
from plenum.ops.results import Result, _plain
from plenum.s223 import load as _load
from plenum.s223.load import S223

MAX_RELEASE_BYTES = 64 * 1024 * 1024
# the mediums a building's links are nearly always one of, offered first
COMMON_MEDIUMS = (
    "Fluid-Air",
    "Water-ChilledWater",
    "Water-HotWater",
    "Fluid-Water",
    "Water-Steam",
    "Fluid-NaturalGas",
    "Electricity-AC",
)
BUILDINGS = ("brick:Building", "rec:Building")


def _ensure(conn: psycopg.Connection) -> None:
    """223 needs no step of its own after an upgrade: the first thing that
    reads it loads the copy inside Plenum."""
    if _load.ensure_loaded(conn):
        conn.commit()


# --- the release ----------------------------------------------------------------


@dataclass
class S223Release(Result):
    """The 223 release in use."""

    release: str = ""  # in words, as the check reports it
    packaged: bool = True  # the copy inside Plenum; no file was loaded
    version: str = ""  # the file's own owl:versionInfo
    source: str = ""
    sha256: str = ""
    loaded_at: dt.datetime | None = None
    loaded_by: str | None = None
    previous: str | None = None
    classes: int = 0
    by_family: dict[str, int] = field(default_factory=dict)
    crosswalk: int = 0  # Brick classes Plenum ships a 223 class for
    own: int = 0  # Brick classes an owner answered for
    validator: bool = False  # the `s223` extra is installed: the check can run


def s223_release(conn: psycopg.Connection) -> S223Release:
    """Which ASHRAE 223 release the model is written and checked against: the
    copy packaged with Plenum or a file that was loaded (its date, name, who
    loaded it, what it replaced), how many classes of each family it has,
    and whether the 223 check can run on this host."""
    from plenum.s223.validate import available

    _ensure(conn)
    info = S223Release(validator=available())
    with conn.cursor() as cur:
        cur.execute(
            "select version, source, sha256, loaded_at, loaded_by, previous from s223_release"
        )
        version, source, sha, at, by, previous = cur.fetchone()
        info.version, info.source, info.sha256 = version, source, sha
        info.loaded_at, info.loaded_by, info.previous = at, by, previous
        info.packaged = source == _load.PACKAGED
        info.release = _load.in_words(version, source, at.date())
        cur.execute(
            "select family, count(*) from s223_class where not removed group by 1 order by 1"
        )
        info.by_family = dict(cur.fetchall())
        info.classes = sum(info.by_family.values())
        cur.execute("select count(*) from brick_s223")
        info.crosswalk = cur.fetchone()[0]
        cur.execute("select count(*) from brick_s223_own")
        info.own = cur.fetchone()[0]
    conn.rollback()
    return info


@dataclass
class S223LoadResult(Result):
    committed: bool = False
    summary: dict[str, Any] | None = None  # what the release changes for this model
    release: S223Release | None = None  # the release in use after the call
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


def _summary(cur: psycopg.Cursor, version: str, source: str, sha: str, classes: dict) -> dict:
    """What a release changes, against the one in use: classes added and
    removed, and of the removed ones, those this model names."""
    cur.execute("select iri, local_name, family from s223_class where not removed")
    have = {iri: (local, family) for iri, local, family in cur.fetchall()}
    added = sorted(r["local_name"] for iri, r in classes.items() if iri not in have)
    removed = sorted(iri for iri in have if iri not in classes)
    cur.execute(
        "select c.local_name, count(*) from relationship r join s223_class c on c.iri = r.medium "
        "where r.medium = any(%s) group by 1 order by 1",
        (removed,),
    )
    mediums = [{"medium": m, "links": n} for m, n in cur.fetchall()]
    cur.execute(
        """
        select b.curie, c.local_name, (o.brick_iri is not null) as own
        from brick_class b
        left join brick_s223_own o on o.brick_iri = b.iri
        left join brick_s223 x on x.brick_iri = b.iri
        join s223_class c on c.iri = coalesce(o.s223_iri, x.s223_iri)
        where c.iri = any(%s) and exists (select 1 from entity e where e.brick_class = b.iri)
        order by 1
        """,
        (removed,),
    )
    crosswalk = [{"brick": b, "s223": c, "own": own} for b, c, own in cur.fetchall()]
    return {
        "version": version,
        "release": _load.in_words(version, source),
        "source": source,
        "sha256": sha,
        "classes": len(classes),
        "added": added,
        "removed": [have[i][0] for i in removed],
        # of what it removes, what this model names: these links keep their
        # medium (the class is kept, marked removed) and should be looked at
        "mediums_in_use_removed": mediums,
        # Brick classes in use whose 223 class it removes: written with the
        # class above after the load
        "classes_in_use_removed": crosswalk,
    }


def s223_load(
    conn: psycopg.Connection,
    file: str | Path | None = None,
    raw: bytes | None = None,
    source: str | None = None,
    by: str | None = None,
    commit: bool = False,
) -> S223LoadResult:
    """Load an ASHRAE 223 release: a file of the standard's ontology (Turtle,
    from data.ashrae.org), or with no file the copy packaged with Plenum.

    A dry run unless `commit`: it reads the file and says what it changes
    for this model (classes added and removed; mediums on links and 223
    classes in use that it removes). Loading replaces the class list (a
    class the release dropped is kept, marked removed, so nothing that names
    it breaks), reloads the Brick-to-223 table and keeps the file, which the
    223 check and export then read. Nothing of the model changes."""
    _ensure(conn)
    result = S223LoadResult()
    by = by if by not in (None, "agent") else (ACTOR.get() or by)
    if file is not None:
        path = Path(file)
        if not path.is_file():
            result.problems.append(f"no file at {file}")
            return result
        raw, source = path.read_bytes(), source or path.name
    packaged = raw is None
    source = _load.PACKAGED if packaged else Path(source or "223p.ttl").name
    data = _load.packaged_bytes() if raw is None else raw
    if not data:
        result.problems.append(f"{source} is empty")
        return result
    if len(data) > MAX_RELEASE_BYTES:
        result.problems.append(f"{source} is larger than {MAX_RELEASE_BYTES // 2**20} MB")
        return result
    sha = hashlib.sha256(data).hexdigest()
    with conn.cursor() as cur:
        cur.execute("select version, source, sha256, loaded_at::date from s223_release")
        v, s, in_use_sha, at = cur.fetchone()
        was = _load.in_words(v, s, at)
        if in_use_sha == sha and (s == _load.PACKAGED) == packaged:
            conn.rollback()
            result.problems.append(f"that is the release already in use: {was}")
            result.release = s223_release(conn)
            return result
        try:
            version, classes, _ = _load.release_classes(_load.parse_release(data, source))
        except ValueError as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        summary = _summary(cur, version, source, sha, classes)
        summary["was"] = was
    result.summary = _plain(summary)
    if commit:
        _load.load_release(conn, None if packaged else data, source, by, was, json.dumps(summary))
        conn.commit()
        result.committed = True
        result.notes.append("run the 223 check on a building: it now checks against this release")
    else:
        conn.rollback()
    result.release = s223_release(conn)
    return result


# --- mediums --------------------------------------------------------------------


@dataclass
class Medium:
    id: str  # the standard's own name: Fluid-Air
    label: str  # Air
    definition: str | None = None
    kind_of: str | None = None  # the medium it is a kind of: Fluid-Water
    common: bool = False  # one of the few most links are


@dataclass
class MediumsResult(Result):
    release: str = ""
    mediums: list[Medium] = field(default_factory=list)


def s223_mediums(conn: psycopg.Connection, q: str | None = None) -> MediumsResult:
    """What can flow along a `feeds` link: the mediums of the ASHRAE 223
    release in use (air, chilled water, hot water, steam, natural gas,
    electricity, each refrigerant ...), the common ones first. `q` filters
    by name. `id` is what `set_medium` takes."""
    _ensure(conn)
    result = MediumsResult()
    with conn.cursor() as cur:
        cur.execute("select version, source, loaded_at::date from s223_release")
        result.release = _load.in_words(*cur.fetchone())
        cur.execute(
            """
            select c.local_name, c.label, c.definition,
                   (select min(p.local_name) from s223_subclass s
                      join s223_class p on p.iri = s.parent_iri
                     where s.class_iri = c.iri and p.family = 'Medium')
            from s223_class c
            where c.family = 'Medium' and not c.removed
              and (%(q)s::text is null or c.label ilike '%%' || %(q)s || '%%'
                   or c.local_name ilike '%%' || %(q)s || '%%')
            order by c.label
            """,
            {"q": (q or "").strip() or None},
        )
        rows = [Medium(*r, common=r[0] in COMMON_MEDIUMS) for r in cur.fetchall()]
    conn.rollback()
    order = {m: i for i, m in enumerate(COMMON_MEDIUMS)}
    result.mediums = sorted(rows, key=lambda m: (order.get(m.id, len(order)), m.label.lower()))
    return result


def resolve_medium(cur: psycopg.Cursor, medium: str) -> tuple[str, str, str]:
    """A medium by the standard's name (`Fluid-Air`, `s223:Fluid-Air`), its IRI
    or its label (`Air`, `chilled water`) -> (iri, local name, label)."""
    said = medium.strip()
    local = said.removeprefix("s223:").removeprefix(str(S223))
    cur.execute(
        "select iri, local_name, label from s223_class where family = 'Medium' and not removed "
        "and (local_name = %s or lower(label) = lower(%s)) order by (local_name = %s) desc",
        (local, said, local),
    )
    rows = cur.fetchall()
    if not rows:
        raise ValueError(
            f"{medium!r} is not a medium of the ASHRAE 223 release in use: "
            "s223_mediums lists them (Fluid-Air, Water-ChilledWater, Water-HotWater ...)"
        )
    if len(rows) > 1 and rows[0][1] != local:
        names = ", ".join(r[1] for r in rows)
        raise ValueError(f"{medium!r} is the label of more than one medium: use one of {names}")
    return rows[0]


def medium_word(label: str | None) -> str | None:
    """A medium as the published tables say it: its label in lower case."""
    return label.lower() if label else None


# --- the crosswalk --------------------------------------------------------------


@dataclass
class CrosswalkRow:
    brick: str  # curie
    label: str
    kind: str  # Equipment | Location | Point | Collection
    entities: int
    s223: str | None = None  # the 223 class it is written as, None when it has none
    s223_label: str | None = None
    via: str | None = None  # the class the answer is for, when it is one above this one
    own: bool = False  # an owner's answer, not the shipped one
    note: str | None = None


@dataclass
class CrosswalkResult(Result):
    release: str = ""
    rows: list[CrosswalkRow] = field(default_factory=list)
    without: int = 0  # classes in use that have no 223 class


def s223_crosswalk(conn: psycopg.Connection, q: str | None = None) -> CrosswalkResult:
    """Each Brick class the model uses and the ASHRAE 223 class it is written
    as in the export and the 223 check. The answer is the nearest class it
    is, or is a kind of, that has one: a VAV is written as a TerminalUnit
    because Terminal Unit is (`via`). Plenum ships the table; `own` marks a
    class an owner answered for with `set_s223_class`. `q` filters by name."""
    _ensure(conn)
    result = CrosswalkResult()
    with conn.cursor() as cur:
        cur.execute("select version, source, loaded_at::date from s223_release")
        result.release = _load.in_words(*cur.fetchone())
        cur.execute(
            """
            with recursive used as (
                select e.brick_class as iri, count(*) as n from entity e
                where e.origin <> 'operator-removed' group by 1
            ), up as (
                select iri as start, iri, 0 as depth from used
                union
                select up.start, s.parent_iri, up.depth + 1
                from up join brick_subclass s on s.class_iri = up.iri
            ), answer as (
                select distinct on (up.start) up.start, up.iri as at,
                       coalesce(o.s223_iri, x.s223_iri) as s223,
                       (o.brick_iri is not null) as own, o.note
                from up
                left join brick_s223_own o on o.brick_iri = up.iri
                left join brick_s223 x on x.brick_iri = up.iri and o.brick_iri is null
                where o.brick_iri is not null or x.brick_iri is not null
                order by up.start, up.depth, up.iri
            )
            select b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')), b.kind, u.n,
                   c.local_name, c.label, case when a.at <> b.iri then ab.curie end,
                   coalesce(a.own, false), a.note
            from used u
            join brick_class b on b.iri = u.iri
            left join answer a on a.start = u.iri
            left join brick_class ab on ab.iri = a.at
            left join s223_class c on c.iri = a.s223 and not c.removed
            where %(q)s::text is null or b.curie ilike '%%' || %(q)s || '%%'
                  or b.label ilike '%%' || %(q)s || '%%'
            order by b.kind, b.curie
            """,
            {"q": (q or "").strip() or None},
        )
        result.rows = [CrosswalkRow(*r) for r in cur.fetchall()]
    conn.rollback()
    result.without = sum(1 for r in result.rows if r.s223 is None)
    return result


@dataclass
class CrosswalkEdit(Result):
    committed: bool = False
    brick: str = ""
    before: str | None = None  # the 223 class it was written as
    after: str | None = None
    entities: int = 0  # things of this class and the classes under it
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


def set_s223_class(
    conn: psycopg.Connection,
    brick_class: str,
    s223_class: str | None = None,
    clear: bool = False,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> CrosswalkEdit:
    """An owner's own answer for which ASHRAE 223 class one Brick class (and
    the classes under it that have no answer of their own) is written as.
    `s223_class`: the 223 class by its name (`Fan`, `s223:Fan`), or None for
    "this class has no 223 class here". `clear`: take the owner's answer
    away, back to what Plenum ships. Mediums, roles and connections are not
    classes a thing can be. A dry run unless `commit`."""
    from plenum.s223.export import classes_of

    _ensure(conn)
    result = CrosswalkEdit()
    by = by if by not in (None, "agent") else (ACTOR.get() or by)
    with conn.cursor() as cur:
        cur.execute("select resolve_brick_class(%s)", (brick_class,))
        iri = cur.fetchone()[0]
        cur.execute("select curie, kind from brick_class where iri = %s", (iri,))
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            result.problems.append(f"unknown Brick class: {brick_class}")
            return result
        result.brick, kind = row
        was = classes_of(cur, [iri]).get(iri)
        result.before = was[0][len(str(S223)) :] if was else None
        target = None
        if not clear and s223_class is not None:
            local = s223_class.strip().removeprefix("s223:").removeprefix(str(S223))
            cur.execute(
                "select iri, family from s223_class where not removed and "
                "(local_name = %s or lower(label) = lower(%s))",
                (local, s223_class.strip()),
            )
            found = cur.fetchall()
            if len(found) != 1:
                conn.rollback()
                result.problems.append(
                    f"{s223_class!r} is not a class of the ASHRAE 223 release in use"
                    if not found
                    else f"{s223_class!r} names more than one 223 class: use its own name"
                )
                return result
            target, family = found[0]
            fits = {
                "Equipment": ("Equipment",),
                "Point": ("Property",),
                "Location": ("PhysicalSpace", "DomainSpace", "Zone"),
                "Collection": ("System",),
            }.get(kind)
            if fits is None or family not in fits:
                conn.rollback()
                result.problems.append(
                    f"{result.brick} is a Brick {kind.lower()} class and "
                    f"s223:{target[len(str(S223)) :]} is a 223 {family}: "
                    + (f"use a 223 {' or '.join(fits)} class" if fits else "it has no 223 class")
                )
                return result
        if clear:
            cur.execute("delete from brick_s223_own where brick_iri = %s", (iri,))
            if cur.rowcount == 0:
                result.notes.append(f"{result.brick} has no answer of an owner's to take away")
        else:
            cur.execute(
                "insert into brick_s223_own (brick_iri, s223_iri, note, set_by) "
                "values (%s, %s, %s, %s) on conflict (brick_iri) do update set "
                "s223_iri = excluded.s223_iri, note = excluded.note, set_by = excluded.set_by, "
                "set_at = now()",
                (iri, target, note, by),
            )
        now = classes_of(cur, [iri]).get(iri)
        result.after = now[0][len(str(S223)) :] if now else None
        cur.execute(
            """
            with recursive down as (
                select %s::text as iri
                union
                select s.class_iri from brick_subclass s join down d on s.parent_iri = d.iri
            )
            select count(*) from entity e join down d on d.iri = e.brick_class
            where e.origin <> 'operator-removed'
            """,
            (iri,),
        )
        result.entities = cur.fetchone()[0]
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


# --- export and check -----------------------------------------------------------


def _building(cur: psycopg.Cursor, building: str) -> tuple[str, str]:
    bid, name, curie = _resolve(cur, building, kinds=("location",))
    if curie not in BUILDINGS:
        raise ValueError(f"{name} is a {curie}, not a building: the 223 check is per building")
    return bid, name


@dataclass
class Export223Result(Result):
    triples: int = 0
    path: str | None = None
    base: str = ""
    building: str | None = None
    typed: int = 0  # things written with a 223 class
    untyped: int = 0  # things whose Brick class has no 223 class
    release: str = ""


def export_223(
    conn: psycopg.Connection,
    out: str | Path | None = None,
    base: str = "urn:plenum:",
    building: str | None = None,
    as_read: bool = False,
) -> Export223Result:
    """The model, or one building of it, as ASHRAE 223 Turtle: each thing with
    its 223 class, spaces and parts by containment, where equipment is, what
    is on each loop and system, points as 223 properties with units and
    BACnet references, and equipment that feeds equipment as connected. To a
    file if `out` is given. For Brick and 223 on the same things in one file,
    use `export_brick` with `s223=True`.

    What a 223 file read in gave (connection points, connections, junctions,
    domain spaces, sensors, and every statement kept as said) is written too.
    `as_read=True` writes each thing that came from a file under the IRI it
    had there, so the file that comes out holds every statement that went in."""
    from plenum.s223.export import export_graph

    _ensure(conn)
    result = Export223Result(base=base)
    with conn.cursor() as cur:
        bid = None
        if building is not None:
            bid, result.building = _building(cur, building)
        cur.execute("select version, source, loaded_at::date from s223_release")
        result.release = _load.in_words(*cur.fetchone())
    graph, counts = export_graph(conn, base, bid, iris="file" if as_read else "plenum")
    conn.rollback()
    result.triples, result.typed, result.untyped = len(graph), counts["typed"], counts["untyped"]
    if out is not None:
        graph.serialize(destination=str(out), format="turtle")
        result.path = str(out)
    return result


@dataclass
class S223Check(Result):
    """One building checked against ASHRAE 223's rules."""

    building_id: str = ""
    building: str = ""
    ran: bool = False  # false: the last check kept, or none yet
    checked_at: dt.datetime | None = None
    checked_by: str | None = None
    release: str = ""
    statements: int = 0
    seconds: float = 0.0
    typed: int = 0
    untyped: int = 0
    # violations that say what the model has is wrong by the standard
    broken: int = 0
    # violations that say something 223 requires is not in the model: mostly
    # what Plenum does not hold yet (inlets, outlets, connections)
    missing: int = 0
    warnings: int = 0
    info: int = 0
    groups: list[dict[str, Any]] = field(default_factory=list)
    stale: bool = False  # the 223 release in use is not the one it was checked against
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and self.broken == 0

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


def _kept(cur: psycopg.Cursor, bid: str, name: str, release: str) -> S223Check | None:
    cur.execute(
        "select checked_at, checked_by, release, statements, seconds, result "
        "from s223_check where building_id = %s",
        (bid,),
    )
    row = cur.fetchone()
    if row is None:
        return None
    at, by, rel, statements, seconds, kept = row
    return S223Check(
        building_id=bid,
        building=name,
        checked_at=at,
        checked_by=by,
        release=rel,
        statements=statements,
        seconds=seconds,
        stale=rel != release,
        **{
            k: kept.get(k, 0) for k in ("typed", "untyped", "broken", "missing", "warnings", "info")
        },
        groups=kept.get("groups", []),
    )


def s223_check(
    conn: psycopg.Connection,
    building: str,
    by: str | None = None,
    base: str = "urn:plenum:",
    run: bool = True,
    keep: bool = True,
) -> S223Check:
    """Check one building against the rules of the ASHRAE 223 release in use,
    and keep the result. `broken`: what the model says that the standard
    refuses. `missing`: what the standard requires that the model does not
    hold; most are what Plenum does not record yet (each equipment's inlets
    and outlets, the connections between them), and they are not failures
    of the model. `groups` has each kind of finding with a count and a few
    of the things it is about. `run=False` returns the last check kept;
    `keep=False` runs the check without replacing it.
    Takes seconds on a building of a few thousand statements and needs the
    `s223` extra installed."""
    from plenum.s223 import validate
    from plenum.s223.export import export_graph

    _ensure(conn)
    by = by if by not in (None, "agent") else (ACTOR.get() or by)
    with conn.cursor() as cur:
        bid, name = _building(cur, building)
        raw, release = _load.stored_release(conn)
        if not run:
            kept = _kept(cur, bid, name, release)
            conn.rollback()
            return kept or S223Check(building_id=bid, building=name, release=release)
    result = S223Check(building_id=bid, building=name, release=release, checked_by=by)
    graph, counts = export_graph(conn, base, bid)
    conn.rollback()
    result.typed, result.untyped = counts["typed"], counts["untyped"]
    try:
        found = validate.check(graph, base, raw)
    except validate.ValidatorMissing as exc:
        result.problems.append(str(exc))
        return result
    result.ran = True
    result.statements, result.seconds = found.statements, found.seconds
    result.broken, result.missing = found.broken, found.missing
    result.warnings, result.info = found.warnings, found.info
    result.groups = _plain(found.groups)
    with conn.cursor() as cur:
        # the examples as names: a group shows a few of the things it is about
        ids = sorted({i for g in result.groups for i in g["examples"]})
        cur.execute(
            """
            select id::text, name from entity where id::text = any(%(i)s)
            union all
            select p.id::text, coalesce(e.name, n.name) || ', ' || p.name from s223_port p
            left join entity e on e.id = p.entity_id left join s223_node n on n.id = p.node_id
            where p.id::text = any(%(i)s)
            union all select id::text, name from s223_connection where id::text = any(%(i)s)
            union all select id::text, name from s223_node where id::text = any(%(i)s)
            union all
            select sp.point_id::text || '-sensor', coalesce(sp.sensor_name, e.name)
            from s223_point sp join entity e on e.id = sp.point_id
            where sp.point_id::text || '-sensor' = any(%(i)s)
            """,
            {"i": ids},
        )
        names = dict(cur.fetchall())
        for g in result.groups:
            g["examples"] = [{"id": i, "name": names.get(i, i)} for i in g["examples"]]
        if not keep:
            conn.rollback()
            return result
        kept = {
            k: getattr(result, k)
            for k in ("typed", "untyped", "broken", "missing", "warnings", "info", "groups")
        }
        cur.execute(
            "insert into s223_check (building_id, checked_by, release, statements, seconds, "
            "result) values (%s, %s, %s, %s, %s, %s::jsonb) on conflict (building_id) do update "
            "set checked_at = now(), checked_by = excluded.checked_by, release = excluded.release, "
            "statements = excluded.statements, seconds = excluded.seconds, "
            "result = excluded.result returning checked_at",
            (bid, by, release, result.statements, result.seconds, json.dumps(kept)),
        )
        result.checked_at = cur.fetchone()[0]
    conn.commit()
    return result


@dataclass
class S223Checks(Result):
    release: S223Release | None = None
    buildings: list[S223Check] = field(default_factory=list)  # every building, checked or not


def s223_checks(conn: psycopg.Connection) -> S223Checks:
    """The 223 release in use and, for every building, its last 223 check
    (or that it has none). What the Ontology check page shows."""
    result = S223Checks(release=s223_release(conn))
    with conn.cursor() as cur:
        cur.execute(
            "select e.id::text, e.name from entity e join brick_class b on b.iri = e.brick_class "
            "join location l on l.id = e.id "
            "where b.curie = any(%s) and e.origin <> 'operator-removed' and not l.hidden "
            "order by e.name",
            (list(BUILDINGS),),
        )
        for bid, name in cur.fetchall():
            kept = _kept(cur, bid, name, result.release.release)
            result.buildings.append(
                kept or S223Check(building_id=bid, building=name, release=result.release.release)
            )
    conn.rollback()
    return result


# --- reading a 223 model in (0.39.0) --------------------------------------------


@dataclass
class S223Import(Result):
    """One 223 file read into a building, or the dry run of reading it."""

    import_id: str | None = None
    building_id: str | None = None
    building: str | None = None
    source: str | None = None
    sha256: str | None = None
    loaded_at: dt.datetime | None = None
    loaded_by: str | None = None
    # what it made, matched and kept: see `plenum.s223.absorb.Absorbed`
    summary: dict[str, Any] = field(default_factory=dict)
    # the file itself against 223's rules, when asked for
    check: dict[str, Any] | None = None
    committed: bool = False
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


@dataclass
class S223Imports(Result):
    imports: list[S223Import] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


def _import_row(row: tuple) -> S223Import:
    iid, bid, bname, source, sha, at, by, summary = row
    return S223Import(
        import_id=iid,
        building_id=bid,
        building=bname,
        source=source,
        sha256=sha,
        loaded_at=at,
        loaded_by=by,
        summary=summary,
        committed=True,
    )


_IMPORTS = """
    select i.id::text, i.building_id::text, e.name, i.source, i.sha256, i.loaded_at,
           i.loaded_by, i.summary
    from s223_import i join entity e on e.id = i.building_id
"""


def s223_imports(conn: psycopg.Connection, building: str | None = None) -> S223Imports:
    """The 223 files read in, newest first: into which building, by whom, and
    what each made, matched and kept. For one building when given."""
    result = S223Imports()
    with conn.cursor() as cur:
        bid = _building(cur, building)[0] if building is not None else None
        cur.execute(
            _IMPORTS + " where %(b)s::uuid is null or i.building_id = %(b)s "
            "order by i.loaded_at desc, i.id",
            {"b": bid},
        )
        result.imports = [_import_row(r) for r in cur.fetchall()]
    conn.rollback()
    return result


# the sample building's air system as a 223 model, packed like the other data files
SAMPLE = Path(__file__).resolve().parent.parent / "s223" / "data" / "demo-air-system.ttl.gz"


def sample_model() -> bytes:
    """The 223 model that comes with Plenum, as Turtle."""
    import gzip

    return gzip.decompress(SAMPLE.read_bytes())


def s223_import(
    conn: psycopg.Connection,
    building: str,
    file: str | Path | None = None,
    raw: bytes | None = None,
    source: str | None = None,
    by: str | None = None,
    commit: bool = False,
    check: bool = False,
    base: str = "urn:plenum:",
    sample: bool = False,
) -> S223Import:
    """Read a 223 model (a project's Turtle file) into one building.

    A dry run unless `commit`: it reads the whole file and says what it would
    make (spaces, zones, equipment, points), what it matched to things already
    in the building (equipment and spaces by name, points by their BACnet
    object), how many connection points, connections, junctions and domain
    spaces it holds, how many feeds links follow from the connections, and how
    many statements it keeps as said because Plenum has no table for them.
    Nothing in the file is dropped: the 223 export writes all of it back.

    `check=True` also checks the file itself against 223's rules, as handed
    over, before anything of Plenum's is mixed in (needs the `s223` extra).

    `sample=True` reads the file that comes with Plenum in place of one given:
    the air system of the sample building of `plenum demo`, in full 223."""
    from plenum.s223 import absorb, validate
    from plenum.s223.export import export_graph

    _ensure(conn)
    by = by if by not in (None, "agent") else (ACTOR.get() or by)
    result = S223Import()
    if sample:
        raw, source = sample_model(), "demo-air-system.ttl"
    elif file is not None:
        path = Path(file)
        if not path.is_file():
            result.problems.append(f"no file at {file}")
            return result
        raw, source = path.read_bytes(), source or path.name
    if not raw:
        result.problems.append("no file given" if raw is None else f"{source} is empty")
        return result
    result.source = source = Path(source or "model.ttl").name
    result.sha256 = sha = hashlib.sha256(raw).hexdigest()
    try:
        with conn.cursor() as cur:
            result.building_id, result.building = bid, _ = _building(cur, building)
            cur.execute(
                "select source, loaded_at::date from s223_import "
                "where building_id = %s and sha256 = %s",
                (bid, sha),
            )
            again = cur.fetchone()
        if again:
            conn.rollback()
            result.problems.append(
                f"this file was already read into {result.building} ({again[0]}, {again[1]}): "
                "take that import out first to read it again"
            )
            return result
        graph = absorb.parse(raw, source)
        done = absorb.absorb(conn, graph, bid, source, raw, by)
        said, _counts = export_graph(conn, base, bid, iris="file")
        rest, kept, kinds = absorb.rest_of(graph, said)
        done.kept, done.kept_kinds = kept, kinds
        result.summary = done.to_dict()
        with conn.cursor() as cur:
            cur.execute(
                "insert into s223_import_rest (import_id, rest) values (%s, %s)",
                (done.import_id, rest),
            )
            cur.execute(
                "update s223_import set summary = %s::jsonb where id = %s returning loaded_at",
                (json.dumps(result.summary), done.import_id),
            )
            result.loaded_at = cur.fetchone()[0]
        result.loaded_by = by
    except absorb.NotAModel as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    if check:
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "select unnest(things) from s223_import where id = %s", (done.import_id,)
                )
                named = {r[0] for r in cur.fetchall()}
            release, _words = _load.stored_release(conn)
            found = validate.check(graph, base, release, things=named)
            result.check = {
                "statements": found.statements,
                "seconds": found.seconds,
                "broken": found.broken,
                "missing": found.missing,
                "warnings": found.warnings,
                "groups": _plain(found.groups)[:40],
            }
        except validate.ValidatorMissing as exc:
            result.notes.append(str(exc))
    if commit:
        conn.commit()
        result.committed = True
        result.import_id = done.import_id
        result.notes.append(
            "run the 223 check on the building, and publish it again to fill serves "
            "from the links the connections gave"
        )
    else:
        conn.rollback()
        result.loaded_at = None
    return result


@dataclass
class S223ImportRemoved(Result):
    import_id: str | None = None
    building: str | None = None
    source: str | None = None
    removed: dict[str, int] = field(default_factory=dict)
    left: list[str] = field(default_factory=list)  # what stays, in words
    committed: bool = False
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


def s223_import_remove(
    conn: psycopg.Connection, import_id: str, by: str | None = None, commit: bool = False
) -> S223ImportRemoved:
    """Take one 223 import out again: everything it made (equipment, points,
    spaces, zones, connection points, connections, junctions, domain spaces,
    the links worked out from them) and what it kept. A thing it only
    matched stays, without what the file said of it. A space it made that
    something else has since been put in stays too, and is named.
    A dry run unless `commit`."""
    result = S223ImportRemoved(import_id=import_id)
    with conn.cursor() as cur:
        cur.execute(_IMPORTS + " where i.id::text = %s", (import_id,))
        row = cur.fetchone()
        if row is None:
            conn.rollback()
            result.problems.append(f"no 223 import {import_id}")
            return result
        result.building, result.source = row[2], row[3]
        counts: dict[str, int] = {}
        for table in ("s223_port", "s223_connection", "s223_node"):
            cur.execute(
                psycopg.sql.SQL("select count(*) from {} where import_id = %s").format(
                    psycopg.sql.Identifier(table)
                ),
                (import_id,),
            )
            counts[table[5:] + "s"] = cur.fetchone()[0]
        cur.execute(
            "update relationship r set medium = null from s223_link l where l.import_id = %s "
            "and l.medium_only and (r.subject_id, r.predicate, r.object_id) = "
            "(l.subject_id, l.predicate, l.object_id)",
            (import_id,),
        )
        cur.execute("delete from s223_link where import_id = %s and medium_only", (import_id,))
        cur.execute(
            "delete from relationship r using s223_link l where l.import_id = %s "
            "and (r.subject_id, r.predicate, r.object_id) = "
            "(l.subject_id, l.predicate, l.object_id)",
            (import_id,),
        )
        counts["links"] = cur.rowcount
        cur.execute(
            "delete from s223_point where point_id in "
            "(select entity_id from s223_thing where import_id = %s)",
            (import_id,),
        )
        cur.execute(
            "select t.entity_id::text, e.kind from s223_thing t "
            "join entity e on e.id = t.entity_id "
            "where t.import_id = %s and t.made",
            (import_id,),
        )
        made = cur.fetchall()
        for kind in ("point", "equipment"):
            ids = [i for i, k in made if k == kind]
            cur.execute("delete from entity where id = any(%s::uuid[])", (ids,))
            counts[kind + ("s" if kind == "point" else "")] = cur.rowcount
        # spaces deepest first; one that holds something not of this import stays
        cur.execute(
            """
            select l.id::text, e.name,
                   (select count(*) from location_ancestor a where a.location_id = l.id) as depth
            from location l join entity e on e.id = l.id
            where l.id = any(%s::uuid[]) order by depth desc
            """,
            ([i for i, k in made if k == "location"],),
        )
        counts["spaces"] = 0
        for lid, name, _depth in cur.fetchall():
            cur.execute(
                "select exists (select 1 from location where parent_id = %(l)s) "
                "or exists (select 1 from equipment where location_id = %(l)s) "
                "or exists (select 1 from point where location_id = %(l)s) "
                "or exists (select 1 from collection where location_id = %(l)s)",
                {"l": lid},
            )
            if cur.fetchone()[0]:
                result.left.append(f"{name} stays: something else is in it now")
                continue
            cur.execute("delete from entity where id = %s", (lid,))
            counts["spaces"] += 1
        cur.execute("delete from s223_import where id = %s", (import_id,))
        result.removed = counts
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


@dataclass
class S223Connections(Result):
    """An equipment's inlets and outlets, and what each is joined to."""

    id: str | None = None
    name: str | None = None
    points: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        return {**super().to_dict(), "ok": self.ok}


def s223_connections(conn: psycopg.Connection, target: str) -> S223Connections:
    """The connection points of one equipment, as a 223 file gave them: each
    inlet, outlet or two-way opening with its medium, the duct, pipe or wire it
    is on, and what is at the other ends of that (an equipment, a junction or
    the part of a room served). Empty for an equipment no file described."""
    result = S223Connections()
    with conn.cursor() as cur:
        result.id, result.name, _ = _resolve(cur, target, kinds=("equipment",))
        cur.execute(
            """
            select p.id::text, p.name, p.direction, pc.local_name, m.label, m.local_name,
                   c.id::text, c.name, cc.local_name, mp.name
            from s223_port p
            join s223_class pc on pc.iri = p.s223_class
            left join s223_class m on m.iri = coalesce(p.medium, (
                select medium from s223_connection where id = p.connection_id))
            left join s223_connection c on c.id = p.connection_id
            left join s223_class cc on cc.iri = c.s223_class
            left join s223_port mp on mp.id = p.maps_to
            where p.entity_id = %s order by p.direction, p.name
            """,
            (result.id,),
        )
        rows = cur.fetchall()
        for pid, name, direction, cls, medium, medium_id, cid, cname, ccls, maps in rows:
            ends: list[dict[str, Any]] = []
            if cid:
                cur.execute(
                    """
                    select o.name, o.direction, coalesce(e.name, n.name), e.id::text,
                           case when e.id is not null then 'equipment' else n.kind end
                    from s223_port o
                    left join entity e on e.id = o.entity_id
                    left join s223_node n on n.id = o.node_id
                    where o.connection_id = %s and o.id <> %s order by 3, 1
                    """,
                    (cid, pid),
                )
                ends = [
                    {"point": o, "direction": d, "name": who, "id": eid, "kind": kind}
                    for o, d, who, eid, kind in cur.fetchall()
                ]
            result.points.append(
                {
                    "id": pid,
                    "name": name,
                    "direction": direction,
                    "class": cls,
                    "medium": medium_id,
                    "medium_label": medium_word(medium),
                    "connection": {"id": cid, "name": cname, "class": ccls} if cid else None,
                    "maps_to": maps,
                    "ends": ends,
                }
            )
    conn.rollback()
    return result


def import_in_words(r: S223Import) -> list[str]:
    """A dry run or an import, as the lines a person reads."""
    m = r.summary
    if not m:
        return []

    def listed(counts: dict[str, int]) -> str:
        order = ("spaces", "zones", "equipment", "points")
        return ", ".join(f"{counts[k]} {k}" for k in order if counts.get(k)) or "nothing"

    verb = "read" if r.committed else "would read"
    lines = [
        f"{r.source}: {m['statements']} statements, {verb} into {r.building}",
        f"  new: {listed(m['made'])}",
        f"  matched to what is there: {listed(m['matched'])}",
        f"  {m['ports']} connection points, {m['connections']} connections, "
        f"{m['junctions']} junction(s), {m['domain_spaces']} domain spaces",
        f"  {m['feeds']} feeds links follow from the connections"
        + (f" ({m['feeds_already']} were there already)" if m["feeds_already"] else "")
        + (
            f"; {m['loops']} way(s) back (return ducts and pipes) are held as connections only"
            if m.get("loops")
            else ""
        ),
        f"  {m['kept']} statements kept as said (no table of Plenum's holds them; "
        "the 223 export writes them back)",
    ]
    lines += [f"  {s}" for s in m["skipped"]]
    if r.check:
        k = r.check
        lines.append(
            f"  the file against 223's rules: {k['broken']} against the standard, "
            f"{k['missing']} required and not said, {k['warnings']} warning(s)"
        )
        for g in k["groups"][:12]:
            if g["severity"] == "violation":
                lines.append(f"    {g['count']:>5}  {g['message']}")
    return lines
