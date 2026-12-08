"""Operator edits to the location tree: rename, move, create, remove, restore,
hide and show, and a building's other names.

The decisions behind these (docs/decisions.md, 2026-11-03 and 2026-11-04):
a rename changes the display name only, the source identifier stays frozen;
a move, a new site or a removal is recorded with provenance `operator`
(confidence 1.0) that a reload does not overwrite; a reload that disagrees
with an operator edit raises a proposal instead of a note; every entity
carries an origin, and a removed one is kept, hidden, so the source cannot
propose it back.

Like loads, edits are dry run unless `commit=True` (N-10): the result says
what would change, and the agent path refuses the commit so the operator
makes the change from the screen or the CLI.
"""

from __future__ import annotations

import contextvars
import json
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.results import Result, Sample

OPERATOR = "operator"


@dataclass
class EditResult(Result):
    action: str = ""
    committed: bool = False
    target: Sample | None = None
    before: dict[str, Any] = field(default_factory=dict)
    after: dict[str, Any] = field(default_factory=dict)
    descendants: int = 0  # subtree size, for move and remove
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # worth reading, not a failure

    @property
    def ok(self) -> bool:
        return not self.problems


class Ambiguous(ValueError):
    """A name that matches more than one location; the caller picks by id."""


def _resolve(
    cur: psycopg.Cursor,
    ref: str,
    include_removed: bool = False,
    kinds: tuple[str, ...] = ("location",),
) -> tuple[str, str, str]:
    """A location (or, when asked, an equipment or point) by uuid, external id,
    exact name or one of its other names (`alt_name`) -> (id, name, curie).

    Removed locations resolve only when asked for (restore)."""
    cur.execute(
        """
        select distinct e.id::text, e.name, b.curie
        from entity e
        join brick_class b on b.iri = e.brick_class
        left join identifier i on i.entity_id = e.id
        where e.kind = any(%(kinds)s)
          and (e.id::text = %(s)s or i.external_id = %(s)s or e.name = %(s)s
               -- one of a building's other names (0.13.1), in any case
               or exists (select 1 from alt_name a
                          where a.entity_id = e.id and lower(a.name) = lower(%(s)s)))
          and (%(removed)s or e.origin <> 'operator-removed')
        order by e.name
        """,
        {"s": ref, "removed": include_removed, "kinds": list(kinds)},
    )
    rows = cur.fetchall()
    if not rows:
        raise ValueError(f"no {' or '.join(kinds)} matches {ref!r}")
    if len(rows) > 1:
        # a uuid match is exact; names and external ids may collide
        exact = [r for r in rows if r[0] == ref]
        if len(exact) == 1:
            return exact[0]
        listing = ", ".join(f"{name} ({curie}, {eid[:8]})" for eid, name, curie in rows[:6])
        what = "locations" if all(r[2].startswith("rec:") for r in rows) else "entities"
        raise Ambiguous(f"{ref!r} matches {len(rows)} {what}: {listing}; use the id")
    return rows[0]


def _descendants(cur: psycopg.Cursor, entity_id: str) -> int:
    cur.execute("select count(*) from location_ancestor where ancestor_id = %s", (entity_id,))
    return cur.fetchone()[0]


# Who is making the change, when the caller is known by a sign-in the op was
# not handed (a call over MCP with an access token, 0.13.0). An op given no
# name, or the placeholder "agent", records this instead.
ACTOR: contextvars.ContextVar[str | None] = contextvars.ContextVar("plenum_actor", default=None)


def _log(
    cur: psycopg.Cursor,
    entity_id: str,
    action: str,
    before: dict[str, Any],
    after: dict[str, Any],
    by: str | None,
    note: str | None,
) -> None:
    if by in (None, "agent"):
        by = ACTOR.get() or by
    cur.execute(
        "insert into operator_edit (entity_id, action, before, after, edited_by, note) "
        "values (%s, %s, %s::jsonb, %s::jsonb, %s, %s)",
        (entity_id, action, json.dumps(before), json.dumps(after), by, note),
    )


def _finish(conn: psycopg.Connection, result: EditResult, commit: bool) -> EditResult:
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
        result.committed = False
    return result


def rename(
    conn: psycopg.Connection,
    target: str,
    name: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Change the display name. The source identifier is untouched; a reload
    keeps this name and proposes the source's if it differs."""
    name = name.strip()
    result = EditResult(action="rename")
    if not name:
        result.problems.append("name is empty")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        eid, old, curie = _resolve(
            cur, target, kinds=("location", "equipment", "point", "collection")
        )
        result.target = Sample(eid, old, curie)
        result.before = {"name": old}
        result.after = {"name": name}
        if old == name:
            result.problems.append(f"already named {name!r}")
            return _finish(conn, result, commit)
        cur.execute(
            "update entity set name = %s, name_origin = 'operator' where id = %s", (name, eid)
        )
        _log(cur, eid, "rename", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def move(
    conn: psycopg.Connection,
    target: str,
    parent: str | None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Reparent a location (`parent=None` makes it a root, i.e. a site-level
    node). Its subtree moves with it. A reload keeps this placement and
    proposes the source's if it differs."""
    result = EditResult(action="move")
    with conn.cursor() as cur:
        eid, name, curie = _resolve(cur, target)
        result.target = Sample(eid, name, curie)
        cur.execute(
            "select l.parent_id::text, p.name from location l "
            "left join entity p on p.id = l.parent_id where l.id = %s",
            (eid,),
        )
        old_parent, old_parent_name = cur.fetchone()
        result.before = {"parent_id": old_parent, "parent": old_parent_name}
        new_parent = new_parent_name = None
        if parent is not None:
            new_parent, new_parent_name, _ = _resolve(cur, parent)
            if new_parent == eid:
                result.problems.append("cannot move a location under itself")
            else:
                cur.execute(
                    "select 1 from location_ancestor where location_id = %s and ancestor_id = %s",
                    (new_parent, eid),
                )
                if cur.fetchone():
                    result.problems.append(
                        f"{new_parent_name!r} is inside {name!r}; cannot move under a descendant"
                    )
        result.after = {"parent_id": new_parent, "parent": new_parent_name}
        if old_parent == new_parent:
            result.problems.append("already there")
        if not result.ok:
            return _finish(conn, result, commit)
        result.descendants = _descendants(cur, eid)
        cur.execute(
            "update location set parent_id = %s, parent_origin = 'operator' where id = %s",
            (new_parent, eid),
        )
        _log(cur, eid, "move", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def create(
    conn: psycopg.Connection,
    name: str,
    brick_class: str = "rec:Site",
    parent: str | None = None,
    space_type: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """A location no source has: a new site, a floor with no export, a room
    the space system lacks. Origin `operator`; no identifier, since no
    source calls it anything. If a source later lists it, the operator
    merges (not built yet) rather than Plenum guessing."""
    name = name.strip()
    result = EditResult(action="create")
    if not name:
        result.problems.append("name is empty")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        cur.execute("select resolve_brick_class(%s)", (brick_class,))
        iri = cur.fetchone()[0]
        if iri is None:
            result.problems.append(f"unknown brick class: {brick_class}")
            return _finish(conn, result, commit)
        cur.execute("select curie from brick_class where iri = %s", (iri,))
        curie = cur.fetchone()[0]
        parent_id = parent_name = None
        if parent is not None:
            parent_id, parent_name, _ = _resolve(cur, parent)
        if space_type is not None:
            cur.execute("select 1 from space_type where code = %s", (space_type,))
            if cur.fetchone() is None:
                result.problems.append(f"unknown space type: {space_type}")
                return _finish(conn, result, commit)
        result.after = {
            "name": name,
            "class": curie,
            "parent_id": parent_id,
            "parent": parent_name,
            "space_type": space_type,
        }
        cur.execute(
            "insert into entity (kind, brick_class, name, origin, name_origin) "
            "values ('location', %s, %s, 'operator', 'operator') returning id::text",
            (iri, name),
        )
        eid = cur.fetchone()[0]
        cur.execute(
            "insert into location (id, parent_id, space_type, parent_origin) "
            "values (%s, %s, %s, 'operator')",
            (eid, parent_id, space_type),
        )
        result.target = Sample(eid, name, curie)
        _log(cur, eid, "create", {}, result.after, by, note)
    return _finish(conn, result, commit)


def remove(
    conn: psycopg.Connection,
    target: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take a location (and its subtree) out of the tree.

    A source-derived location is marked `operator-removed` and kept: a reload
    that still lists it leaves it alone; `restore` brings it back. An
    operator-authored one has nothing to come back from a source, so it is
    deleted outright, subtree included."""
    result = EditResult(action="remove")
    with conn.cursor() as cur:
        eid, name, curie = _resolve(
            cur, target, kinds=("location", "equipment", "point", "collection")
        )
        result.target = Sample(eid, name, curie)
        cur.execute("select origin, kind from entity where id = %s", (eid,))
        origin, kind = cur.fetchone()
        result.before = {"origin": origin}
        if kind != "location":
            # equipment and points are always operator-made; the points of an
            # equipment go with it (they exist only as bindings)
            # (a loop's or a system's points likewise, 0.18.3)
            cur.execute(
                "select count(*) from point where equipment_id = %s or collection_id = %s",
                (eid, eid),
            )
            result.descendants = cur.fetchone()[0]
            result.after = {"deleted": True}
            # a point is two rows (entity + point); deleting the equipment
            # cascades to the point rows only, so take their entities first
            cur.execute(
                "delete from entity where id in "
                "(select id from point where equipment_id = %s or collection_id = %s)",
                (eid, eid),
            )
            cur.execute("delete from entity where id = %s", (eid,))
            return _finish(conn, result, commit)
        result.descendants = _descendants(cur, eid)
        if origin == "operator":
            # nothing to restore from, so delete; the log would cascade away
            # with the entity, and the result is the record
            result.after = {"deleted": True}
            cur.execute(
                "delete from entity where id = %s or id in "
                "(select location_id from location_ancestor where ancestor_id = %s)",
                (eid, eid),
            )
        else:
            result.after = {"origin": "operator-removed"}
            cur.execute("update entity set origin = 'operator-removed' where id = %s", (eid,))
            _log(cur, eid, "remove", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def restore(
    conn: psycopg.Connection,
    target: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Bring a removed source-derived location back into the tree."""
    result = EditResult(action="restore")
    with conn.cursor() as cur:
        eid, name, curie = _resolve(cur, target, include_removed=True)
        result.target = Sample(eid, name, curie)
        cur.execute("select origin from entity where id = %s", (eid,))
        origin = cur.fetchone()[0]
        result.before = {"origin": origin}
        result.after = {"origin": "source"}
        if origin != "operator-removed":
            result.problems.append("not removed")
            return _finish(conn, result, commit)
        result.descendants = _descendants(cur, eid)
        cur.execute("update entity set origin = 'source' where id = %s", (eid,))
        _log(cur, eid, "restore", result.before, result.after, by, note)
    return _finish(conn, result, commit)


_BUILDING_CLASSES = """
    with recursive b as (
        select iri from brick_class where curie = 'rec:Building'
        union
        select s.class_iri from brick_subclass s join b on s.parent_iri = b.iri
    )
    select iri from b
"""


def _building(cur: psycopg.Cursor, target: str, what: str) -> tuple[str, str, str]:
    """`target` as a building, or a ValueError saying only a building takes `what`."""
    eid, name, curie = _resolve(cur, target)
    cur.execute(
        f"select brick_class in ({_BUILDING_CLASSES}) from entity where id = %s",  # noqa: S608
        (eid,),
    )
    if not cur.fetchone()[0]:
        raise ValueError(f"{name} is a {curie}: only a building {what}")
    return eid, name, curie


def set_hidden(
    conn: psycopg.Connection,
    target: str,
    hidden: bool = True,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Hide a building, or show it again.

    A hidden building stays in the model with everything under it and is
    published like any other; the screens and the pickers leave it out. A
    site follows its buildings: with every one hidden it is hidden, and
    showing one brings it back. Nothing but a building takes the flag."""
    result = EditResult(action="hide" if hidden else "show")
    with conn.cursor() as cur:
        try:
            eid, name, curie = _building(cur, target, "is hidden or shown")
        except Ambiguous:
            raise
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(eid, name, curie)
        cur.execute("select hidden from location where id = %s", (eid,))
        was = cur.fetchone()[0]
        result.before = {"hidden": was}
        result.after = {"hidden": hidden}
        if was == hidden:
            result.problems.append("already hidden" if hidden else "not hidden")
            return _finish(conn, result, commit)
        result.descendants = _descendants(cur, eid)
        cur.execute("update location set hidden = %s where id = %s", (hidden, eid))
        _log(cur, eid, result.action, result.before, result.after, by, note)
    return _finish(conn, result, commit)


def aliases(cur: psycopg.Cursor, entity_id: str) -> list[str]:
    """The other names a building, an equipment or a meter goes by, in the
    order they were added."""
    cur.execute(
        "select name from alt_name where entity_id = %s order by created_at, name", (entity_id,)
    )
    return [r[0] for r in cur.fetchall()]


_TAKES_ALIAS = "only a building, an equipment or a meter takes an alias"


def _alias_target(cur: psycopg.Cursor, target: str) -> tuple[str, str, str, str]:
    """`target` as what takes an alias -> (id, name, curie, kind): a building,
    or an equipment (0.14.6; a meter is equipment). An equipment is given the
    way Mechanical takes one: by id, by name, or as `Building/Name`
    when the name is in more than one building."""
    from plenum.ops.mechanical import _resolve as resolve  # it imports this module

    eid, name, curie = resolve(cur, target, kinds=("location", "equipment"))
    cur.execute(
        f"select kind, brick_class in ({_BUILDING_CLASSES}) from entity where id = %s",  # noqa: S608
        (eid,),
    )
    kind, is_building = cur.fetchone()
    if kind == "location" and not is_building:
        raise ValueError(f"{name} is a {curie}: {_TAKES_ALIAS}")
    return eid, name, curie, kind


def _same_name(cur: psycopg.Cursor, eid: str, kind: str, alias: str) -> tuple[list[str], str]:
    """What else answers to `alias`, and where: the other buildings, or the
    other equipment in the same building (names repeat across buildings, so
    an equipment's alias is only weighed against its own building's)."""
    cur.execute(
        """
        select e.id::text, e.name from entity e
        where e.id <> %(id)s and e.kind = %(kind)s and e.origin <> 'operator-removed'
          and (lower(e.name) = lower(%(a)s)
               or exists (select 1 from alt_name x
                          where x.entity_id = e.id and lower(x.name) = lower(%(a)s)))
        order by e.name
        """,
        {"id": eid, "kind": kind, "a": alias},
    )
    rows = cur.fetchall()
    if kind == "location" or not rows:
        return [name for _, name in rows[:5]], ""
    from plenum.ops.mechanical import _buildings

    ids = [eid, *(r[0] for r in rows)]
    cur.execute(
        "select id::text, location_id::text from equipment where id = any(%s::uuid[])", (ids,)
    )
    place = dict(cur.fetchall())
    buildings = _buildings(cur, {p for p in place.values() if p})

    def building(entity_id: str) -> str | None:
        b = buildings.get(place.get(entity_id) or "")
        return b.id if b else None

    mine = building(eid)
    here = [name for other, name in rows if building(other) == mine]
    where = next((b.name for b in buildings.values() if b.id == mine), "")
    return here[:5], f" in {where}" if where else ""


def add_alias(
    conn: psycopg.Connection,
    target: str,
    alias: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Give a building, an equipment or a meter another name it goes by (a
    construction name, an abbreviation, a design tag, what it was called
    before). The display name is untouched; the alias is matched wherever the
    thing is given by name, and is published with it."""
    alias = " ".join((alias or "").split())
    result = EditResult(action="add_alias")
    if not alias:
        result.problems.append("alias is empty")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            eid, name, curie, kind = _alias_target(cur, target)
        except Ambiguous:
            raise
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(eid, name, curie)
        have = aliases(cur, eid)
        result.before = {"aliases": have}
        result.after = {"aliases": [*have, alias]}
        if alias.lower() == name.lower():
            result.problems.append(f"{alias!r} is its name already")
        elif alias.lower() in {a.lower() for a in have}:
            result.problems.append(f"already has the alias {alias!r}")
        if result.problems:
            result.after = result.before
            return _finish(conn, result, commit)
        # another one answering to the same name is allowed (two "Annex"es, two
        # units both called "the penthouse unit"), and said: a bare name that
        # matches both is then refused, not guessed
        others, where = _same_name(cur, eid, kind, alias)
        if others:
            how = "the id or the code" if kind == "location" else "the id"
            result.notes.append(
                f"{alias!r} is also what {', '.join(others)} goes by{where}: "
                f"give {how} when you mean one of them"
            )
        if by in (None, "agent"):
            who = ACTOR.get() or by
        else:
            who = by
        cur.execute(
            "insert into alt_name (entity_id, name, created_by) values (%s, %s, %s)",
            (eid, alias, who),
        )
        _log(cur, eid, "add_alias", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def remove_alias(
    conn: psycopg.Connection,
    target: str,
    alias: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take one of the other names off a building, an equipment or a meter."""
    alias = " ".join((alias or "").split())
    result = EditResult(action="remove_alias")
    with conn.cursor() as cur:
        try:
            eid, name, curie, _ = _alias_target(cur, target)
        except Ambiguous:
            raise
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(eid, name, curie)
        have = aliases(cur, eid)
        result.before = {"aliases": have}
        result.after = {"aliases": [a for a in have if a.lower() != alias.lower()]}
        if len(result.after["aliases"]) == len(have):
            result.problems.append(f"no alias {alias!r}")
            return _finish(conn, result, commit)
        cur.execute(
            "delete from alt_name where entity_id = %s and lower(name) = lower(%s)", (eid, alias)
        )
        _log(cur, eid, "remove_alias", result.before, result.after, by, note)
    return _finish(conn, result, commit)


@dataclass
class HiddenResult(Result):
    hidden: list[Sample] = field(default_factory=list)  # the buildings, by name
    sites: list[Sample] = field(default_factory=list)  # hidden with every building in them


def hidden(conn: psycopg.Connection) -> HiddenResult:
    """The hidden buildings, and the sites hidden with them."""
    result = HiddenResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select e.id::text, e.name, b.curie,
                   (select i.external_id from identifier i where i.entity_id = e.id
                     order by i.source_system limit 1)
            from location l join entity e on e.id = l.id
            join brick_class b on b.iri = e.brick_class
            where l.hidden and e.origin <> 'operator-removed'
            order by e.name
            """
        )
        result.hidden = [Sample(*row) for row in cur.fetchall()]
        cur.execute(
            """
            select e.id::text, e.name, b.curie, null
            from location l join entity e on e.id = l.id
            join brick_class b on b.iri = e.brick_class
            where l.parent_id is null and not l.hidden and e.origin <> 'operator-removed'
              and location_hidden(l.id)
            order by e.name
            """
        )
        result.sites = [Sample(*row) for row in cur.fetchall()]
    conn.rollback()
    return result


@dataclass
class Edit:
    id: int
    action: str
    before: dict[str, Any]
    after: dict[str, Any]
    edited_by: str | None
    note: str | None
    created_at: Any


def edits(cur: psycopg.Cursor, entity_id: str) -> list[Edit]:
    """The audit trail for one entity, oldest first."""
    cur.execute(
        "select id, action, before, after, edited_by, note, created_at "
        "from operator_edit where entity_id = %s order by id",
        (entity_id,),
    )
    return [Edit(*row) for row in cur.fetchall()]


@dataclass
class RemovedResult(Result):
    removed: list[Sample] = field(default_factory=list)


def removed(conn: psycopg.Connection) -> RemovedResult:
    """Locations the operator removed, for restore."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select e.id::text, e.name, b.curie,
                   (select min(external_id) from identifier i where i.entity_id = e.id)
            from entity e join brick_class b on b.iri = e.brick_class
            where e.origin = 'operator-removed' order by e.name
            """
        )
        result = RemovedResult(removed=[Sample(*row) for row in cur.fetchall()])
    conn.rollback()
    return result


def link(
    conn: psycopg.Connection,
    target: str,
    source: str,
    external_id: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Say what a source calls a location: attach `external_id` in `source`
    to it. The row is the one a load would have written, so the next load of
    that source resolves to this location (and fills in the source's name
    and placement) instead of creating a duplicate or dropping its children
    as unresolved. Meant for locations the operator created by hand; works
    on any location that has no identifier in that source yet."""
    source = source.strip()
    external_id = external_id.strip()
    result = EditResult(action="link")
    if not source or not external_id:
        result.problems.append("source and external id are both needed")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        eid, name, curie = _resolve(cur, target)
        result.target = Sample(eid, name, curie)
        result.after = {"source": source, "external_id": external_id}
        cur.execute(
            "select external_id from identifier where entity_id = %s and source_system = %s",
            (eid, source),
        )
        row = cur.fetchone()
        if row:
            result.before = {"source": source, "external_id": row[0]}
            if row[0] == external_id:
                result.problems.append("already linked")
            else:
                result.problems.append(f"{name!r} is already {source} {row[0]!r}; unlink it first")
            return _finish(conn, result, commit)
        cur.execute(
            "select e.name from identifier i join entity e on e.id = i.entity_id "
            "where i.source_system = %s and i.external_id = %s",
            (source, external_id),
        )
        row = cur.fetchone()
        if row:
            result.problems.append(f"{source} {external_id!r} is already {row[0]!r}")
            return _finish(conn, result, commit)
        cur.execute(
            "insert into source_system (code, label, kind) values (%s, %s, 'spatial') "
            "on conflict (code) do nothing",
            (source, source),
        )
        cur.execute(
            "insert into identifier (entity_id, source_system, external_id) values (%s, %s, %s)",
            (eid, source, external_id),
        )
        _log(cur, eid, "link", {}, result.after, by, note)
    return _finish(conn, result, commit)


def unlink(
    conn: psycopg.Connection,
    target: str,
    source: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Detach a source identifier from a location. The next load of that
    source will treat its row as new."""
    result = EditResult(action="unlink")
    with conn.cursor() as cur:
        eid, name, curie = _resolve(cur, target)
        result.target = Sample(eid, name, curie)
        cur.execute(
            "delete from identifier where entity_id = %s and source_system = %s "
            "returning external_id",
            (eid, source),
        )
        row = cur.fetchone()
        if row is None:
            result.problems.append(f"{name!r} has no {source} identifier")
            return _finish(conn, result, commit)
        result.before = {"source": source, "external_id": row[0]}
        _log(cur, eid, "unlink", result.before, {}, by, note)
    return _finish(conn, result, commit)
