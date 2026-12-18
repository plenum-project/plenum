"""Light reads of the mechanical model, for an agent (0.11.6).

`mechanical()` returns every equipment with every link: what the screen
draws. For a built-out building that is far more than a model can read
(one building with 481 equipment is ~1.2 MB), so an agent looks things up
instead: the loops and systems, the equipment matching a name or class, one
equipment in full. Each answer is a few KB whatever the size of the site.

The compact form of the whole model (`compact`) names every link by name
only; over `MCP_LIMIT` characters it gives way to a summary that says which
lookup to use. Mechanical is worked one building at a time, so
without `under` the summary also asks for a building."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.mechanical import Collection, Equipment, MechanicalResult, Ref, Zone, mechanical
from plenum.ops.results import Result
from plenum.ops.shown import mixes, with_building

MCP_LIMIT = 100_000  # characters: a tool result an agent can still read with room to work
FIND_LIMIT = 50


def _n(r: Ref | None) -> str | None:
    return r.name if r else None


def _names(refs: list[Ref]) -> list[str]:
    return [r.name for r in refs]


def _fact(a: dict[str, Any]) -> Any:
    """A fact as its value, with its unit when it has one."""
    return f"{a['value']} {a['unit']}" if a.get("unit") else a["value"]


def _shown(e: Equipment, mixed: bool) -> dict[str, Any]:
    """Its building's code, and its name as a list that mixes buildings shows
    it: with the building in front (0.45.0). `name` stays as stored."""
    b = e.building
    return {
        "building_code": getattr(b, "code", None),
        "display_name": with_building(e.name, getattr(b, "code", None), b.name)
        if mixed and b
        else e.name,
    }


def _service(e: Equipment) -> dict[str, Any]:
    """Out of service (0.45.0): said, with the day; in service: said only
    when it was ever changed."""
    if e.in_service and e.service_changed_on is None:
        return {}
    day = e.service_changed_on
    return {
        "in_service": e.in_service,
        "service_changed_on": day.isoformat() if day else None,
        **({"service_note": e.service_note} if e.service_note else {}),
    }


def _mixed(equipment: list[Equipment]) -> bool:
    return mixes(e.building.id for e in equipment if e.building)


def _line(e: Equipment, mixed: bool = False) -> dict[str, Any]:
    """One equipment as a line: what it is and where, and how many links."""
    return {
        "name": e.name,
        **_shown(e, mixed),
        "class": e.curie,
        "label": e.label,
        "building": _n(e.building),
        "located_in": _n(e.located_in),
        "part_of": _n(e.part_of),
        "parts": len(e.parts),
        "feeds": sum(1 for r in e.feeds if r.kind == "equipment"),
        "feeds_spaces": sum(1 for r in e.feeds if r.kind == "location"),
        "fed_by": sum(1 for r in e.fed_by if r.kind == "equipment"),
        "fed_by_spaces": sum(1 for r in e.fed_by if r.kind == "location"),
        "loops": _names(e.loops),
        "points": e.points,
        "historian_id": e.historian_id,
        **({"aliases": e.aliases} if e.aliases else {}),  # only when it has any
        **_service(e),
    }


def _full(e: Equipment, mixed: bool = False) -> dict[str, Any]:
    """One equipment with its links, by name."""
    return {
        "name": e.name,
        **_shown(e, mixed),
        "class": e.curie,
        "label": e.label,
        "building": _n(e.building),
        "located_in": _n(e.located_in),
        "part_of": _n(e.part_of),
        "parts": _names(e.parts),
        "feeds": _names([r for r in e.feeds if r.kind == "equipment"]),
        "feeds_spaces": _names([r for r in e.feeds if r.kind == "location"]),
        "fed_by": _names([r for r in e.fed_by if r.kind == "equipment"]),
        "fed_by_spaces": _names([r for r in e.fed_by if r.kind == "location"]),
        "loops": _names(e.loops),
        "points": e.points,
        "historian_id": e.historian_id,
        "aliases": e.aliases,
        "attributes": {k: _fact(v) for k, v in sorted(e.attributes.items())},
        **_service(e),
    }


def _coll(c: Collection, members: bool) -> dict[str, Any]:
    d: dict[str, Any] = {
        "name": c.name,
        "class": c.curie,
        "label": c.label,
        "kind": "loop" if c.is_loop else "system",
        "building": _n(c.building),
        "part_of": _n(c.part_of),
        "loops": _names(c.loops),
        "members": len(c.members),
    }
    if members:
        d["members"] = _names(c.members)
        if c.spans:  # members of several buildings: each with its building in front
            d["members_display"] = c.member_names
    return d


@dataclass
class CollectionsResult(Result):
    """The loops and systems: which system each loop is under, how many
    equipment are on it."""

    scope: str | None = None
    collections: list[dict[str, Any]] = field(default_factory=list)


def collections(conn: psycopg.Connection, under: str | None = None) -> CollectionsResult:
    m = mechanical(conn, under=under)
    return CollectionsResult(
        scope=_n(m.scope), collections=[_coll(c, False) for c in m.collections]
    )


@dataclass
class FindResult(Result):
    """Equipment whose name has `text` and whose class matches `cls`, a
    line each, a page at a time. `total` counts every match."""

    scope: str | None = None
    total: int = 0
    offset: int = 0
    equipment: list[dict[str, Any]] = field(default_factory=list)
    by_class: dict[str, int] = field(default_factory=dict)  # every match, not just this page


def _class_match(e: Equipment, cls: str) -> bool:
    c = cls.strip().lower()
    return c in (e.curie.lower(), e.curie.split(":")[-1].lower()) or c in e.label.lower()


def find_equipment(
    conn: psycopg.Connection,
    text: str | None = None,
    cls: str | None = None,
    under: str | None = None,
    offset: int = 0,
    limit: int = FIND_LIMIT,
) -> FindResult:
    m = mechanical(conn, under=under)
    q = (text or "").strip().lower()
    hits = [
        e
        for e in m.equipment
        if (not q or q in e.name.lower() or any(q in a.lower() for a in e.aliases))
        and (not cls or _class_match(e, cls))
    ]
    hits.sort(key=lambda e: (e.name.lower(), _n(e.building) or ""))
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    return FindResult(
        scope=_n(m.scope),
        total=len(hits),
        offset=offset,
        equipment=[_line(e, _mixed(hits)) for e in hits[offset : offset + limit]],
        by_class=dict(Counter(e.curie for e in hits).most_common()),
    )


@dataclass
class EquipmentDetailResult(Result):
    """Every equipment named `name` or going by it (one per building it is
    in), with its links by name; the collections it is a member of are its
    `loops`."""

    scope: str | None = None
    equipment: list[dict[str, Any]] = field(default_factory=list)


def equipment_detail(
    conn: psycopg.Connection, name: str, under: str | None = None
) -> EquipmentDetailResult:
    m = mechanical(conn, under=under)
    key = name.strip().lower()
    found = [
        e
        for e in m.equipment
        if e.name.lower() == key or e.id == name or key in {a.lower() for a in e.aliases}
    ]
    return EquipmentDetailResult(
        scope=_n(m.scope), equipment=[_full(e, _mixed(found)) for e in found]
    )


def compact(m: MechanicalResult) -> dict[str, Any]:
    """The whole model with every link by name: a third or less of
    `to_dict()`."""
    return {
        "scope": _n(m.scope),
        "roots": [e.name for e in m.equipment if e.id in set(m.roots)],
        # one building's view: names bare, but for what is in another building
        # (the edge); the whole site: with the building wherever they mix
        "equipment": [_full(e, e.edge if m.scope else _mixed(m.equipment)) for e in m.equipment],
        "collections": [_coll(c, True) for c in m.collections],
        "zones": [_zone(z) for z in m.zones],
    }


def _zone(z: Zone) -> dict[str, Any]:
    return {
        "name": z.name,
        "on": _n(z.located_in),
        "building": _n(z.building),
        "supply": _names(z.supply),
        "exhaust": _names(z.exhaust),
        "rooms": _names(z.rooms),
    }


@dataclass
class ZonesListResult(Result):
    """The HVAC zones: the boxes that supply and exhaust each, and its rooms.
    `unzoned` are the boxes still linked to rooms directly."""

    scope: str | None = None
    zones: list[dict[str, Any]] = field(default_factory=list)
    unzoned: list[str] = field(default_factory=list)


def zones(conn: psycopg.Connection, under: str | None = None) -> ZonesListResult:
    m = mechanical(conn, under=under)
    zone_ids = {z.id for z in m.zones}
    return ZonesListResult(
        scope=_n(m.scope),
        zones=[_zone(z) for z in m.zones],
        unzoned=[
            e.name
            for e in m.equipment
            if any(r.kind == "location" and r.id not in zone_ids for r in (*e.feeds, *e.fed_by))
        ],
    )


def for_agent(
    conn: psycopg.Connection, under: str | None = None, limit: int = MCP_LIMIT
) -> dict[str, Any]:
    """`mechanical` as an agent gets it: compact, or, when that is still more
    than `limit` characters, a summary naming the lookups to use."""
    m = mechanical(conn, under=under)
    full = compact(m)
    size = len(json.dumps(full))
    if size <= limit:
        return full
    buildings = Counter(_n(e.building) for e in m.equipment)
    note = (
        f"This model is too big to read whole ({size:,} characters). Look up what you need: "
        "`collections` for the loops and systems, `zones` for the HVAC zones, "
        "`find_equipment` for equipment by name or class (a line each), `equipment` for "
        "one in full, `fed_by` for what is upstream of a room or an equipment."
    )
    if under is None and len(buildings) > 1:
        note += " Mechanical is worked one building at a time: pass `under` (a building)."
    return {
        "scope": _n(m.scope),
        "too_big": True,
        "size": size,
        "note": note,
        "equipment": len(m.equipment),
        "by_class": dict(Counter(e.curie for e in m.equipment).most_common()),
        "by_building": {k or "(no building)": v for k, v in buildings.most_common()},
        "roots": len(m.roots),
        "collections": [_coll(c, False) for c in m.collections],
        "zones": len(m.zones),
    }
