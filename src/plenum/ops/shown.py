"""A name with its building in front, where buildings mix (0.45.0).

Names repeat across buildings: every building has a CH1 and a VAV-101. A
list that holds equipment, loops or systems of one building shows them by
name alone. A list that mixes buildings (a campus loop's members, a search
across the site, the equipment of another building at the edge of a
building's view) shows each with its building in front: the building's
short code when it has one, else its name ("B12 CH1").

The stored name never changes. A result keeps `name` as stored and adds the
shown form beside it (`display_name`), so a caller that joins on names still
can. The web app does the same with `withBuilding` in `ui/src/shown.ts`.
"""

from __future__ import annotations

from collections.abc import Iterable

import psycopg


def building_codes(cur: psycopg.Cursor, building_ids: Iterable[str]) -> dict[str, str]:
    """A building's short code: what its space inventory calls it (the first
    identifier from a spatial source, the one Publish and Home show as
    "code 1234"). Buildings with none are not in the answer."""
    ids = sorted({b for b in building_ids if b})
    if not ids:
        return {}
    cur.execute(
        "select distinct on (i.entity_id) i.entity_id::text, i.external_id "
        "from identifier i join source_system s on s.code = i.source_system "
        "where i.entity_id = any(%s::uuid[]) and s.kind = 'spatial' "
        "order by i.entity_id, i.source_system, i.external_id",
        (ids,),
    )
    return {eid: code for eid, code in cur.fetchall() if code}


def tag(code: str | None, building_name: str | None) -> str | None:
    """What goes in front of a name: the code, else the building's name."""
    return (code or "").strip() or (building_name or "").strip() or None


def with_building(name: str, code: str | None = None, building_name: str | None = None) -> str:
    """`name` with its building in front ("B12 CH1"); the bare name when the
    thing is in no building."""
    front = tag(code, building_name)
    return f"{front} {name}" if front else name


def mixes(building_ids: Iterable[str | None]) -> bool:
    """Does a list hold things of more than one building? Things in no
    building do not count either way."""
    return len({b for b in building_ids if b}) > 1
