"""HVAC zones (0.12.0).

A zone is the rooms one supply box conditions together with the exhaust box
that takes their air back: what a controls engineer calls "zone 421". Brick
and REC have it as a location, `rec:HVACZone`:

    supply box  feeds    zone
    zone        feeds    exhaust box
    zone        hasPart  each of its rooms

So the rooms are linked once, on the zone, and the supply box and its exhaust
partner cannot drift apart: there is one list. A box on a zone has no room
links of its own. A room may be in two zones (an open area two boxes share).

The zone sits in the location tree on the floor its rooms are on (the
building, when they span floors), which is where Brick's shapes want a zone:
a part of the floor. The rooms keep their own place on the floor. The
Spatial page does not list zones: they are the Mechanical page's.

Which boxes pair up is the owner's to say (by name, from a schedule): these
ops take the pairs, they never guess them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import OPERATOR, EditResult, _finish, _log
from plenum.ops.mechanical import (
    _EQ,
    ZONE,
    ZONE_CURIES,
    _buildings,
    _common_place,
    _resolve,
    is_zone,
    zone_of,
)
from plenum.ops.results import Result, Sample


def zone_name(box: str) -> str:
    """`VAV-421` -> `Zone 421`: the box's own number, without its type."""
    rest = re.sub(r"^[A-Za-z]+[\s\-_.]*", "", box.strip())
    return f"Zone {rest or box.strip()}"


def _as_list(value: str | list[str] | None) -> list[str]:
    if value is None:
        return []
    return [value] if isinstance(value, str) else list(value)


def _direct_rooms(cur: psycopg.Cursor, box_id: str) -> list[tuple[str, str, bool]]:
    """The rooms a box is linked to itself -> (room id, name, box feeds it)."""
    cur.execute(
        """
        select x.id::text, x.name, r.subject_id = %(b)s
        from relationship r
        join entity x on x.id = case when r.subject_id = %(b)s then r.object_id
                                     else r.subject_id end
        join brick_class c on c.iri = x.brick_class
        where r.predicate = 'feeds' and %(b)s in (r.subject_id, r.object_id)
          and x.kind = 'location' and c.curie <> all(%(z)s)
        order by x.name
        """,
        {"b": box_id, "z": list(ZONE_CURIES)},
    )
    return cur.fetchall()


def _make(
    cur: psycopg.Cursor,
    result: EditResult,
    name: str | None,
    supply: list[str],
    exhaust: list[str],
    rooms: list[str] | None,
    on: str | None,
    by: str | None,
    note: str | None,
) -> None:
    """One zone, inside the caller's transaction. Problems go on `result`."""
    boxes: list[tuple[str, str, bool]] = []  # id, name, supplies
    for ref, supplies in [(r, True) for r in supply] + [(r, False) for r in exhaust]:
        try:
            bid, bname, _ = _resolve(cur, ref, kinds=_EQ)
        except ValueError as exc:
            result.problems.append(str(exc))
            continue
        other = zone_of(cur, bid)
        if other:
            result.problems.append(f"{bname} is already on {other[1]}: a box has one zone")
        boxes.append((bid, bname, supplies))
    if len({b[0] for b in boxes}) < len(boxes):
        result.problems.append("the same box is given twice")
    if not boxes and not result.problems:
        result.problems.append("a zone needs a supply box or an exhaust box")
    if result.problems:
        return

    direct = {b[0]: _direct_rooms(cur, b[0]) for b in boxes}
    for bid, bname, supplies in boxes:
        wrong = [r[1] for r in direct[bid] if r[2] != supplies]
        if wrong:
            way = "is fed by" if supplies else "feeds"
            result.problems.append(
                f"{bname} {way} {', '.join(wrong[:3])}: that is the other side's link"
            )
    room_ids: dict[str, str] = {}
    if rooms is None:
        for links in direct.values():
            room_ids.update({rid: rname for rid, rname, _ in links})
    else:
        for ref in rooms:
            try:
                rid, rname, _ = _resolve(cur, ref)
            except ValueError as exc:
                result.problems.append(str(exc))
                continue
            if is_zone(cur, rid):
                result.problems.append(f"{rname} is a zone: a zone holds rooms, not zones")
            room_ids[rid] = rname

    parent_id = None
    if on is not None:
        try:
            parent_id = _resolve(cur, on)[0]
        except ValueError as exc:
            result.problems.append(str(exc))
    elif room_ids:
        parent_id = _common_place(cur, list(room_ids))
    else:
        cur.execute(
            "select location_id::text from equipment where id = any(%s::uuid[]) "
            "and location_id is not null",
            ([b[0] for b in boxes],),
        )
        placed = {r[0] for r in cur.fetchall()}
        found = {b.id for b in _buildings(cur, placed).values()}
        if len(found) == 1:
            parent_id = found.pop()
    if parent_id is None and not result.problems:
        result.problems.append(
            "nothing says where this zone is: give it a room, or say the floor it is on"
        )
    if result.problems:
        return

    name = (name or "").strip() or zone_name(next(b[1] for b in boxes))
    cur.execute("select name from entity where id = %s", (parent_id,))
    parent_name = cur.fetchone()[0]
    cur.execute(
        """
        select 1 from location l join entity e on e.id = l.id
        join brick_class b on b.iri = e.brick_class
        where l.parent_id = %s and e.name = %s and b.curie = any(%s)
          and e.origin <> 'operator-removed'
        """,
        (parent_id, name, list(ZONE_CURIES)),
    )
    if cur.fetchone():
        result.problems.append(f"{parent_name} already has a {name}")
        return
    cur.execute("select resolve_brick_class(%s)", (ZONE,))
    iri = cur.fetchone()[0]
    if iri is None:
        result.problems.append(
            "Brick's HVAC zone class is not loaded: run `plenum brick-load` first"
        )
        return

    cur.execute(
        "insert into entity (kind, brick_class, name, origin, name_origin) "
        "values ('location', %s, %s, 'operator', 'operator') returning id::text",
        (iri, name),
    )
    zid = cur.fetchone()[0]
    cur.execute(
        "insert into location (id, parent_id, parent_origin) values (%s, %s, 'operator')",
        (zid, parent_id),
    )
    # What flows along a box's room links (air, as a rule) moves to its one
    # link with the zone, when its links agree; when they do not, it is said
    mediums: dict[str, str | None] = {}
    mixed: list[str] = []
    for bid, bname, _ in boxes:
        cur.execute(
            """
            select distinct r.medium from relationship r join entity x
              on x.id = case when r.subject_id = %(b)s then r.object_id else r.subject_id end
            where r.predicate = 'feeds' and %(b)s in (r.subject_id, r.object_id)
              and x.kind = 'location' and r.medium is not null
            """,
            {"b": bid},
        )
        found = [m for (m,) in cur.fetchall()]
        mediums[bid] = found[0] if len(found) == 1 else None
        if len(found) > 1:
            mixed.append(bname)
    links = [
        (bid, "feeds", zid, mediums[bid]) if supplies else (zid, "feeds", bid, mediums[bid])
        for bid, _, supplies in boxes
    ]
    links += [(zid, "hasPart", rid, None) for rid in room_ids]
    cur.executemany(
        "insert into relationship (subject_id, predicate, object_id, medium, source_system) "
        "values (%s, %s, %s, %s, %s)",
        [(*link, OPERATOR) for link in links],
    )
    removed = 0
    for bid in direct:
        cur.execute(
            """
            delete from relationship r using entity x
            where r.predicate = 'feeds' and %(b)s in (r.subject_id, r.object_id)
              and x.id = case when r.subject_id = %(b)s then r.object_id else r.subject_id end
              and x.kind = 'location' and x.id <> %(z)s
            """,
            {"b": bid, "z": zid},
        )
        removed += cur.rowcount
    result.target = Sample(zid, name, ZONE)
    result.after = {
        "zone": name,
        "on": parent_name,
        "supply": [b[1] for b in boxes if b[2]],
        "exhaust": [b[1] for b in boxes if not b[2]],
        "rooms": sorted(room_ids.values()),
        "direct_links_removed": removed,
        "medium_kept": sum(1 for m in mediums.values() if m),
    }
    if mixed:
        result.after["medium_not_kept"] = mixed
        result.notes.append(
            f"{', '.join(mixed)}: room links carried different mediums, so the link with "
            "the zone has none; set it with set_medium"
        )
    _log(cur, zid, "create", {}, result.after, by, note)


def add_zone(
    conn: psycopg.Connection,
    name: str | None = None,
    supply: str | list[str] | None = None,
    exhaust: str | list[str] | None = None,
    rooms: list[str] | None = None,
    on: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Make an HVAC zone from a supply box and its exhaust partner.

    The zone takes the rooms the boxes are linked to today (or `rooms`, when
    given), and the boxes' own room links are removed: the zone is the one
    list. `name` defaults to the box's number (`VAV-421` -> `Zone 421`). It
    is placed on the floor its rooms share (the building, across floors), or
    `on`."""
    result = EditResult(action="add_zone")
    with conn.cursor() as cur:
        _make(cur, result, name, _as_list(supply), _as_list(exhaust), rooms, on, by, note)
    return _finish(conn, result, commit)


@dataclass
class ZonesResult(Result):
    """Many zones at once: all of them, or none."""

    committed: bool = False
    zones: int = 0
    rooms: int = 0  # room links made, on the zones
    direct_links_removed: int = 0  # box-to-room links the zones replace
    medium_kept: int = 0  # box-to-zone links that took the medium of the room links
    made: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def add_zones(
    conn: psycopg.Connection,
    rows: list[dict[str, Any]],
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> ZonesResult:
    """`add_zone` for each row (`name`, `supply`, `exhaust`, `rooms`, `on`:
    all optional but one box). Nothing is written unless every row is good."""
    out = ZonesResult()
    with conn.cursor() as cur:
        for i, row in enumerate(rows, 1):
            one = EditResult(action="add_zone")
            supply, exhaust = _as_list(row.get("supply")), _as_list(row.get("exhaust"))
            _make(
                cur, one, row.get("name"), supply, exhaust, row.get("rooms"), row.get("on"),
                by, note,
            )  # fmt: skip
            label = row.get("name") or ", ".join([*supply, *exhaust]) or f"row {i}"
            if one.problems:
                out.problems += [f"{label}: {p}" for p in one.problems]
                continue
            out.zones += 1
            out.rooms += len(one.after["rooms"])
            out.direct_links_removed += one.after["direct_links_removed"]
            out.medium_kept += one.after["medium_kept"]
            out.notes += one.notes
            out.made.append(
                {"name": one.after["zone"], "on": one.after["on"], "rooms": len(one.after["rooms"])}
            )
    if commit and out.ok:
        conn.commit()
        out.committed = True
    else:
        conn.rollback()
    return out


def remove_zone(
    conn: psycopg.Connection,
    zone: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take a zone away. Nothing it said is lost: its supply boxes feed its
    rooms directly again, and its rooms feed its exhaust boxes."""
    result = EditResult(action="remove_zone")
    with conn.cursor() as cur:
        try:
            zid, name, curie = _resolve(cur, zone)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(zid, name, curie)
        if not is_zone(cur, zid):
            result.problems.append(f"{name} is not an HVAC zone")
            return _finish(conn, result, commit)
        cur.execute(
            """
            insert into relationship (subject_id, predicate, object_id, medium, source_system)
            select s.subject_id, 'feeds', p.object_id, s.medium, %(op)s
            from relationship s
            join relationship p on p.subject_id = %(z)s and p.predicate = 'hasPart'
            where s.object_id = %(z)s and s.predicate = 'feeds'
            union all
            select p.object_id, 'feeds', x.object_id, x.medium, %(op)s
            from relationship x
            join relationship p on p.subject_id = %(z)s and p.predicate = 'hasPart'
            where x.subject_id = %(z)s and x.predicate = 'feeds'
            on conflict do nothing
            """,
            {"z": zid, "op": OPERATOR},
        )
        result.before = {"zone": name}
        result.after = {"deleted": True, "direct_links_restored": cur.rowcount}
        _log(cur, zid, "remove", result.before, result.after, by, note)
        cur.execute("delete from entity where id = %s", (zid,))
    return _finish(conn, result, commit)
