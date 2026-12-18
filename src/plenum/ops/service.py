"""Equipment in service, or out of service (0.45.0).

An equipment is in service unless a person says otherwise. Taken out of
service (a chiller decommissioned, an air handler shut down for works), it
stays in the model with everything it had; what changes is what Plenum asks
of it:

- its points are no longer read from their devices: they leave the node's
  device configs (`connectors.volttron`) and the Haystack reader's rounds,
  and its virtual points are no longer worked out. The device itself is not
  switched off: a controller that serves other equipment is read for them;
- a source that sends on its own (a sync source, an MQTT broker) is not
  refused anything and keeps working; its samples still land in Postgres,
  but from the day the equipment went out of service none of them is sent
  to the analytics store (`ops.stream`);
- data quality looks no further at its points, and what it found before is
  no longer counted as waiting for a person; a device whose only bound
  points are its points is not a device gone quiet (Home, device status);
- Mechanical hides it unless asked to show it, greyed, with the date;
- the analytics store's `equipment` and `point` tables say so, with the day,
  so analytics can leave it out from then.

History already stored stays, and Trends reads it as before. Back in service
undoes all of it, from the day given. Its parts (hasPart, or what a plant
includes) follow unless `include_parts=False`. Every change is in the edit
log, so Activity shows who changed it, when, and why.

Whether an equipment is in service and whether its model has been checked
in the field are different questions; the second is not here.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import Ambiguous, EditResult, _finish, _log
from plenum.ops.results import Sample

IN, OUT = "in_service", "out_of_service"
STATUSES = (IN, OUT)

# SQL: true when the point `p` belongs to an equipment out of service
POINT_OUT = (
    "exists (select 1 from equipment oos where oos.id = {p}.equipment_id and not oos.in_service)"
)


def point_out(alias: str = "p") -> str:
    """A condition on a point row named `alias`: its equipment is out of service."""
    return POINT_OUT.format(p=alias)


def out_points(cur: psycopg.Cursor, ids: list[str] | None = None) -> dict[str, dt.date]:
    """The points of equipment out of service -> the day it went out (the
    earliest day possible when none was given)."""
    cur.execute(
        "select p.id::text, q.service_changed_on from point p "
        "join equipment q on q.id = p.equipment_id "
        "where not q.in_service and (%s::uuid[] is null or p.id = any(%s::uuid[]))",
        (ids, ids),
    )
    return {pid: (on or dt.date.min) for pid, on in cur.fetchall()}


def status_of(cur: psycopg.Cursor) -> dict[str, tuple[bool, dt.date | None]]:
    """Every equipment whose status was ever changed -> (in service, the day)."""
    cur.execute(
        "select id::text, in_service, service_changed_on from equipment "
        "where not in_service or service_changed_on is not null"
    )
    return {eid: (bool(on), day) for eid, on, day in cur.fetchall()}


def _status(value: str | bool) -> bool:
    """in_service -> True, out_of_service -> False."""
    if isinstance(value, bool):
        return value
    v = str(value).strip().lower().replace(" ", "_").replace("-", "_")
    if v in (IN, "in", "true", "yes", "back"):
        return True
    if v in (OUT, "out", "false", "no"):
        return False
    raise ValueError(f"status is {IN} or {OUT}, not {value!r}")


def _day(value: str | dt.date | None) -> dt.date:
    if value is None or value == "":
        return dt.date.today()
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ValueError(f"date is a day as YYYY-MM-DD, not {value!r}") from exc


@dataclass
class ServiceChange:
    id: str
    name: str
    curie: str
    part: bool  # a part of the equipment asked for, following it
    points: int  # its points, which stop (or start again) being read


@dataclass
class ServiceResult(EditResult):
    changes: list[ServiceChange] = field(default_factory=list)
    unchanged: list[str] = field(default_factory=list)  # already so: left as they are


def _parts(cur: psycopg.Cursor, eid: str) -> list[str]:
    """Every part of an equipment, all the way down (hasPart, or what a plant
    includes), equipment only."""
    cur.execute(
        """
        with recursive down as (
            select r.object_id from relationship r
            join equipment q on q.id = r.object_id
            where r.subject_id = %(e)s and r.predicate in ('hasPart', 'rec:includes')
            union
            select r.object_id from relationship r join down d on r.subject_id = d.object_id
            join equipment q on q.id = r.object_id
            where r.predicate in ('hasPart', 'rec:includes')
        )
        select object_id::text from down
        """,
        {"e": eid},
    )
    return [r[0] for r in cur.fetchall() if r[0] != eid]


def set_service(
    conn: psycopg.Connection,
    target: str,
    status: str | bool,
    date: str | dt.date | None = None,
    note: str | None = None,
    include_parts: bool = True,
    by: str | None = None,
    commit: bool = False,
) -> ServiceResult:
    """Take an equipment out of service, or put it back (`status`:
    `out_of_service` or `in_service`), from `date` (a day, YYYY-MM-DD; today
    when not given). Its parts follow unless `include_parts=False`. The dry
    run lists every equipment that would change, with its points. A meter is
    equipment and takes it too. `target` is named the way Mechanical names an
    equipment: by id, by name, or `Building/Name`."""
    from plenum.ops.mechanical import _resolve

    result = ServiceResult(action="set_service")
    try:
        want = _status(status)
        day = _day(date)
    except ValueError as exc:
        result.problems.append(str(exc))
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        try:
            eid, name, curie = _resolve(cur, target, kinds=("equipment",))
        except (ValueError, Ambiguous) as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(eid, name, curie)
        ids = [eid, *(_parts(cur, eid) if include_parts else [])]
        cur.execute(
            "select q.id::text, e.name, b.curie, q.in_service, q.service_changed_on, "
            "(select count(*) from point p where p.equipment_id = q.id) "
            "from equipment q join entity e on e.id = q.id "
            "join brick_class b on b.iri = e.brick_class where q.id = any(%s::uuid[])",
            (ids,),
        )
        rows = {r[0]: r for r in cur.fetchall()}
        words = IN if want else OUT
        result.before = {"status": IN if rows[eid][3] else OUT, "date": rows[eid][4]}
        result.after = {"status": words, "date": day.isoformat(), "note": note}
        for i in ids:
            _, ename, ecurie, now_in, on, points = rows[i]
            if now_in == want:
                result.unchanged.append(ename)
                continue
            result.changes.append(ServiceChange(i, ename, ecurie, i != eid, points))
            cur.execute(
                "update equipment set in_service = %s, service_changed_on = %s, "
                "service_changed_by = %s, service_note = %s where id = %s",
                (want, day, by, note, i),
            )
            _log(
                cur,
                i,
                "set_service",
                {"status": IN if now_in else OUT, "date": on.isoformat() if on else None},
                {
                    "status": words,
                    "date": day.isoformat(),
                    **({"part_of": name} if i != eid else {}),
                },
                by,
                note,
            )
        if not result.changes:
            result.problems.append(f"{name} is already {words.replace('_', ' ')}")
            return _finish(conn, result, commit)
        n = sum(c.points for c in result.changes)
        if n:
            result.notes.append(
                f"{n} point{'s' if n != 1 else ''} "
                + (
                    "stop being read from their devices, and nothing they send from "
                    f"{day.isoformat()} is sent to the analytics store; what is stored stays"
                    if not want
                    else f"are read again, and sent to the analytics store from {day.isoformat()}"
                )
            )
    return _finish(conn, result, commit)


def store_columns(
    statuses: dict[str, tuple[bool, dt.date | None]], equipment_id: str
) -> dict[str, Any]:
    """An equipment's (or a meter's) status as the analytics store has it:
    `in_service`, and `service_changed_at`, the start of the day it changed
    (UTC), as text the store reads as a time."""
    on, day = statuses.get(equipment_id, (True, None))
    return {
        "in_service": on,
        "service_changed_at": f"{day.isoformat()}T00:00:00+00:00" if day else None,
    }
