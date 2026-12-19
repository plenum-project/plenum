"""Which sensor a setpoint is for (0.44.0).

A loop's pumps hold a differential pressure at a remote sensor, and a loop
often has two or three of them, each with its own setpoint, all points of
the loop. Brick puts every one of them on the loop and stops there: nothing
says setpoint 1A is the target for sensor 1A. Only the names say it, and a
fault rule that compares what is measured with what was asked for has to
guess from names, in whatever dialect the controls contractor used.

ASHRAE 223 says it: a property `hasSetpoint` its setpoint. Plenum keeps the
same link, sensor `hasSetpoint` setpoint, between two model points:

- `link_setpoint` / `unlink_setpoint` make and take away one link;
- the published `point` table carries it on the setpoint's row
  (`setpoint_for_id`, `setpoint_for_name`);
- the 223 export writes it as `s223:hasSetpoint`;
- `setpoints_to_link` lists the setpoints a reader cannot pair on its own:
  no link says which sensor, and more than one of the owner's sensors fits
  it equally well (same quantity, and as many words of its class in common:
  a zone temperature setpoint fits the zone temperature sensor better than
  the discharge air one, 0.44.1). When the names pair them (the same qualifier: "1A" and
  "1A"), the pair is suggested.

A setpoint is for one sensor. A sensor can have several setpoints (a zone
temperature has a heating and a cooling one).

When one of the owner's sensors fits the setpoint best, the pair is clear
and needs no link: the check does not ask for one.

A zone's temperature setpoints (occupied or unoccupied, heating or
cooling; 0.45.3) are held at the zone air temperature, never at the air a
box or an air handler supplies. By Brick class, not by name:

- a setpoint under one of `ZONE_SETPOINTS` (and not under a discharge or
  supply air temperature setpoint) is never offered a sensor under
  `SUPPLY_AIR_SENSORS`;
- when its owner has exactly one Zone Air Temperature Sensor, or has none
  and the spaces it feeds (a zone and the zone's rooms) have exactly one,
  that sensor is the suggestion. One on a space is listed even when it is
  the only candidate: it is another owner's point, so a reader would not
  pair them.

`setpoint_links` lists the links made.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import OPERATOR, EditResult, _finish, _log
from plenum.ops.mechanical import _resolve
from plenum.ops.results import Result, Sample
from plenum.ops.too_general import families, words

HAS_SETPOINT = "hasSetpoint"

# A zone's temperature setpoints (0.45.3): what the room is held at, whether
# it is occupied or not, heating or cooling. Brick has them under several
# roots, and the deadbands are not among them.
ZONE_SETPOINTS = (
    "brick:Occupied_Heating_Temperature_Setpoint",
    "brick:Unoccupied_Heating_Temperature_Setpoint",
    "brick:Occupied_Cooling_Temperature_Setpoint",
    "brick:Unoccupied_Cooling_Temperature_Setpoint",
    "brick:Occupied_Air_Temperature_Setpoint",
    "brick:Unoccupied_Air_Temperature_Setpoint",
    "brick:Zone_Air_Temperature_Setpoint",
    "brick:Cooling_Zone_Air_Temperature_Setpoint",
    "brick:Heating_Zone_Air_Temperature_Setpoint",
)
# a setpoint under one of these is for the air supplied, never a zone's
SUPPLY_AIR_SETPOINTS = (
    "brick:Discharge_Air_Temperature_Setpoint",
    "brick:Supply_Air_Temperature_Setpoint",
)
# what a zone's setpoint is never for: the air a box or an air handler supplies
SUPPLY_AIR_SENSORS = (
    "brick:Discharge_Air_Temperature_Sensor",
    "brick:Supply_Air_Temperature_Sensor",
)
ZONE_SENSOR = "brick:Zone_Air_Temperature_Sensor"


def _under(cur: psycopg.Cursor, curie: str) -> set[str]:
    """The iris of a class and every class under it, owner-added included."""
    cur.execute(
        "with recursive t as (select iri from brick_class where curie = %s "
        "union select s.class_iri from brick_subclass s join t on s.parent_iri = t.iri) "
        "select iri from t",
        (curie,),
    )
    return {r[0] for r in cur.fetchall()}


def _under_any(cur: psycopg.Cursor, curies: tuple[str, ...]) -> set[str]:
    out: set[str] = set()
    for c in curies:
        out |= _under(cur, c)
    return out


def _point(cur: psycopg.Cursor, ref: str) -> tuple[str, str, str, str, str | None]:
    """A model point -> (id, name, curie, class iri, owner id)."""
    pid, name, curie = _resolve(cur, ref, kinds=("point",))
    cur.execute(
        "select e.brick_class, coalesce(p.equipment_id, p.location_id, p.collection_id)::text "
        "from point p join entity e on e.id = p.id where p.id = %s",
        (pid,),
    )
    iri, owner = cur.fetchone()
    return pid, name, curie, iri, owner


def _label(curie: str) -> str:
    return curie.split(":", 1)[-1].replace("_", " ")


def quantity(label: str) -> set[str]:
    """What a class measures or asks for, in words: temperature, pressure,
    flow, humidity, speed, power. 'Chilled Water Differential Pressure
    Setpoint' -> {pressure}."""
    return families(words(label))


# Words of a setpoint's class that say when or how it applies, not what it is
# a setpoint of: an Effective Cooling Zone Air Temperature Setpoint is for the
# Zone Air Temperature Sensor.
_MODIFIERS = {
    "setpoint",
    "sensor",
    "effective",
    "cooling",
    "heating",
    "occupied",
    "unoccupied",
    "standby",
    "target",
    "max",
    "min",
    "maximum",
    "minimum",
    "high",
    "low",
    "limit",
    "reset",
    "deadband",
    "request",
    "total",
    "current",
    "design",
    "nominal",
}


def core(label: str) -> set[str]:
    """What a point's class is about, in words: 'Effective Cooling Zone Air
    Temperature Setpoint' -> {zone, air, temperature}."""
    return set(words(label)) - _MODIFIERS


def best_sensors(setpoint_label: str, sensors: list[Any]) -> list[Any]:
    """The sensors (rows with a `class_label`) a setpoint could be for: those
    of its quantity whose class shares the most words with it. A Discharge Air
    Temperature Setpoint has the Discharge Air Temperature Sensor, not the box's
    zone temperature; two remote pressure sensors of one class tie."""
    q = quantity(setpoint_label)
    same = [s for s in sensors if quantity(s.class_label) & q]
    if not same:
        return []
    want = core(setpoint_label)
    score = {id(s): len(core(s.class_label) & want) for s in same}
    top = max(score.values())
    return [s for s in same if score[id(s)] == top]


def link_setpoint(
    conn: psycopg.Connection,
    setpoint: str,
    sensor: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Say that `setpoint` is the target for `sensor` (sensor hasSetpoint
    setpoint). Both are model points; the setpoint is a Setpoint, the sensor
    a Sensor, and they measure the same kind of quantity. A setpoint already
    linked to another sensor is refused: unlink it first. Dry run unless
    commit."""
    result = EditResult(action="link_setpoint")
    with conn.cursor() as cur:
        try:
            spid, spname, spcurie, spiri, sp_owner = _point(cur, setpoint)
            snid, snname, sncurie, sniri, sn_owner = _point(cur, sensor)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(spid, spname, spcurie)
        if spiri not in _under(cur, "brick:Setpoint"):
            result.problems.append(f"{spname} is a {_label(spcurie)}, not a setpoint")
        if sniri not in _under(cur, "brick:Sensor"):
            result.problems.append(f"{snname} is a {_label(sncurie)}, not a sensor")
        if result.problems:
            return _finish(conn, result, commit)
        qs, qn = quantity(_label(spcurie)), quantity(_label(sncurie))
        if qs and qn and not qs & qn:
            result.problems.append(
                f"{spname} is a {', '.join(sorted(qs))} setpoint and {snname} measures "
                f"{', '.join(sorted(qn))}"
            )
            return _finish(conn, result, commit)
        cur.execute(
            "select r.subject_id::text, e.name from relationship r "
            "join entity e on e.id = r.subject_id "
            "where r.predicate = %s and r.object_id = %s",
            (HAS_SETPOINT, spid),
        )
        row = cur.fetchone()
        if row and row[0] == snid:
            result.problems.append(f"{spname} is already {snname}'s setpoint")
            return _finish(conn, result, commit)
        if row:
            result.problems.append(f"{spname} is already the setpoint of {row[1]}: unlink it first")
            return _finish(conn, result, commit)
        if sp_owner != sn_owner:
            result.notes.append("the two points belong to different owners")
        cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "values (%s, %s, %s, %s)",
            (snid, HAS_SETPOINT, spid, OPERATOR),
        )
        result.before = {"setpoint_for": None}
        result.after = {"setpoint_for": {"id": snid, "name": snname, "class": sncurie}}
        _log(cur, spid, "relate", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def unlink_setpoint(
    conn: psycopg.Connection,
    setpoint: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take away the link that says which sensor `setpoint` is for."""
    result = EditResult(action="unlink_setpoint")
    with conn.cursor() as cur:
        try:
            spid, spname, spcurie, _, _ = _point(cur, setpoint)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(spid, spname, spcurie)
        cur.execute(
            "delete from relationship r using entity e where e.id = r.subject_id "
            "and r.predicate = %s and r.object_id = %s returning r.subject_id::text, e.name",
            (HAS_SETPOINT, spid),
        )
        row = cur.fetchone()
        if row is None:
            result.problems.append(f"{spname} is not linked to a sensor")
            return _finish(conn, result, commit)
        result.before = {"setpoint_for": {"id": row[0], "name": row[1]}}
        result.after = {"setpoint_for": None}
        _log(cur, spid, "unrelate", result.before, result.after, by, note)
    return _finish(conn, result, commit)


def links(cur: psycopg.Cursor) -> dict[str, tuple[str, str]]:
    """Every link: setpoint id -> (sensor id, sensor name)."""
    cur.execute(
        "select r.object_id::text, r.subject_id::text, e.name from relationship r "
        "join entity e on e.id = r.subject_id "
        "where r.predicate = %s and e.origin <> 'operator-removed'",
        (HAS_SETPOINT,),
    )
    return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


@dataclass
class SetpointToLink:
    point_id: str
    point: str
    owner: str
    building: str
    curie: str
    candidates: list[dict[str, str]]  # the owner's sensors it could be for: {id, name}
    suggest: dict[str, str] | None = None  # the one the names pair it with


@dataclass
class SetpointsResult(Result):
    findings: list[SetpointToLink] = field(default_factory=list)
    linked: int = 0  # setpoints already linked
    checked: int = 0  # setpoints looked at
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def compact(self) -> dict[str, Any]:
        """The counts, and each finding by what it takes to act on it (0.45.3):
        a whole row a pair made 218 pairs about 100 KB for an assistant to
        read. `suggest` is the sensor's id, ready for link_setpoints;
        `candidates` is how many sensors it could be for."""
        return {
            "ok": self.ok,
            "checked": self.checked,
            "linked": self.linked,
            "to_link": len(self.findings),
            "suggested": sum(1 for f in self.findings if f.suggest),
            "findings": [
                {
                    "setpoint_id": f.point_id,
                    "setpoint": f.point,
                    "owner": f.owner,
                    "suggest": f.suggest["id"] if f.suggest else None,
                    "candidates": len(f.candidates),
                }
                for f in self.findings
            ],
            "problems": self.problems,
        }


def _qualifier(name: str, label: str) -> str:
    """What follows the class in a standard name: 'Chilled Water Differential
    Pressure Setpoint 1A' -> '1a'. Words a sensor's and a setpoint's names
    share otherwise (the class) are dropped."""
    n, lab = name.strip().lower(), label.strip().lower()
    if n.startswith(lab):
        return n[len(lab) :].strip()
    return ""


def _served(cur: psycopg.Cursor) -> dict[str, set[str]]:
    """Each equipment -> the spaces it feeds, and the rooms of a zone it feeds."""
    cur.execute(
        "select r.subject_id::text, r.object_id::text from relationship r "
        "join entity s on s.id = r.subject_id join entity o on o.id = r.object_id "
        "where r.predicate = 'feeds' and s.kind <> 'location' and o.kind = 'location'"
    )
    fed: dict[str, set[str]] = {}
    for eq, place in cur.fetchall():
        fed.setdefault(eq, set()).add(place)
    cur.execute(
        "select r.subject_id::text, r.object_id::text from relationship r "
        "join entity s on s.id = r.subject_id join entity o on o.id = r.object_id "
        "where r.predicate = 'hasPart' and s.kind = 'location' and o.kind = 'location'"
    )
    parts: dict[str, set[str]] = {}
    for whole, part in cur.fetchall():
        parts.setdefault(whole, set()).add(part)
    return {
        eq: places | {r for p in places for r in parts.get(p, ())} for eq, places in fed.items()
    }


def setpoints_to_link(
    conn: psycopg.Connection, building: str | None = None, listed: Any = None
) -> SetpointsResult:
    """The setpoints of `building` (or of every building) a reader cannot
    pair with their sensor on its own: no link says which sensor, and
    more than one of the owner's sensors fits it equally well. A zone's
    temperature setpoint is never offered a supply air sensor, and is
    paired with the one zone air temperature sensor of its owner or of the
    spaces it feeds (0.45.3). Reads only. `listed`: the building's points
    (`model_points`), when the caller has read them already."""
    from plenum.ops.point_list import model_points

    result = SetpointsResult()
    if listed is None:
        listed = model_points(conn, building, limit=10**9)
    if listed.problems:
        result.problems = list(listed.problems)
        return result
    with conn.cursor() as cur:
        cur.execute(
            "select e.id::text, e.brick_class from entity e where e.id = any(%s::uuid[])",
            ([p.id for p in listed.points],),
        )
        iri_of = dict(cur.fetchall())
        setpoint_iris = _under(cur, "brick:Setpoint")
        sensor_iris = _under(cur, "brick:Sensor")
        zone_sp = _under_any(cur, ZONE_SETPOINTS) - _under_any(cur, SUPPLY_AIR_SETPOINTS)
        supply_sn = _under_any(cur, SUPPLY_AIR_SENSORS)
        zone_sn = _under(cur, ZONE_SENSOR)
        served = _served(cur)
        linked = links(cur)
    conn.rollback()
    by_owner: dict[str, list[Any]] = {}
    for p in listed.points:
        if iri_of.get(p.id) in sensor_iris:
            by_owner.setdefault(p.owner_id, []).append(p)
    for p in listed.points:
        if iri_of.get(p.id) not in setpoint_iris:
            continue
        result.checked += 1
        if p.id in linked:
            result.linked += 1
            continue
        q = quantity(p.class_label)
        if not q:
            continue
        mine = by_owner.get(p.owner_id, [])
        zone = iri_of.get(p.id) in zone_sp
        if zone:
            mine = [s for s in mine if iri_of.get(s.id) not in supply_sn]
        cands = best_sensors(p.class_label, mine)
        suggest = None
        if zone:
            zat = [s for s in mine if iri_of.get(s.id) in zone_sn]
            if not zat:  # none of its own: the one in the spaces it feeds
                zat = [
                    s
                    for place in sorted(served.get(p.owner_id, ()))
                    for s in by_owner.get(place, [])
                    if iri_of.get(s.id) in zone_sn
                ]
            if len(zat) == 1:
                suggest = zat[0]
                cands = [*cands, suggest] if suggest not in cands else cands
                if len(cands) == 1 and suggest.owner_id == p.owner_id:
                    continue  # its own one zone sensor and nothing else: clear
        if suggest is None:
            if len(cands) < 2:
                continue  # one sensor fits best: the pair is clear; none: nothing to link
            tag = _qualifier(p.name, p.class_label)
            same = [s for s in cands if tag and _qualifier(s.name, s.class_label) == tag]
            suggest = same[0] if len(same) == 1 else None
        result.findings.append(
            SetpointToLink(
                p.id,
                p.name,
                p.owner,
                p.building,
                p.curie,
                [{"id": s.id, "name": _where(s, p)} for s in cands],
                {"id": suggest.id, "name": _where(suggest, p)} if suggest else None,
            )
        )
    result.findings.sort(key=lambda f: (f.building.lower(), f.owner.lower(), f.point))
    return result


def _where(sensor: Any, setpoint: Any) -> str:
    """A sensor's name, with its owner when that is not the setpoint's."""
    if sensor.owner_id == setpoint.owner_id:
        return sensor.name
    return f"{sensor.owner}: {sensor.name}"


@dataclass
class SetpointLinksResult(Result):
    links: list[dict[str, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def setpoint_links(
    conn: psycopg.Connection, building: str | None = None, listed: Any = None
) -> SetpointLinksResult:
    """The links made (0.45.3): each setpoint of `building` (or of every
    building) that says which sensor it is for, with both points' owners.
    Reads only."""
    from plenum.ops.point_list import model_points

    result = SetpointLinksResult()
    if listed is None:
        listed = model_points(conn, building, limit=10**9)
    if listed.problems:
        result.problems = list(listed.problems)
        return result
    rows = {p.id: p for p in listed.points}
    with conn.cursor() as cur:
        made = links(cur)
        # a sensor in another building than its setpoint is still named
        cur.execute(
            "select e.id::text, e.name from entity e where e.id = any(%s::uuid[])",
            ([sn for sp, (sn, _) in made.items() if sp in rows and sn not in rows],),
        )
        other = dict(cur.fetchall())
    conn.rollback()
    for sp, (sn, sn_name) in made.items():
        p = rows.get(sp)
        if p is None:
            continue
        s = rows.get(sn)
        result.links.append(
            {
                "setpoint_id": sp,
                "setpoint": p.name,
                "owner": p.owner,
                "building": p.building,
                "sensor_id": sn,
                "sensor": s.name if s else other.get(sn, sn_name),
                "sensor_owner": s.owner if s else "",
            }
        )
    result.links.sort(key=lambda r: (r["building"].lower(), r["owner"].lower(), r["setpoint"]))
    return result


@dataclass
class LinkManyResult(Result):
    committed: bool = False
    linked: list[dict[str, str]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    def compact(self, shown: int = 20) -> dict[str, Any]:
        """How many, and the first `shown` pairs as one line each (0.45.3)."""
        return {
            "ok": self.ok,
            "committed": self.committed,
            "linked": len(self.linked),
            "pairs": [f"{x['setpoint']} -> {x['sensor']}" for x in self.linked[:shown]],
            "more": max(0, len(self.linked) - shown),
            "problems": self.problems,
        }


def link_setpoints(
    conn: psycopg.Connection,
    pairs: list[dict[str, str]],
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> LinkManyResult:
    """Several links in one go: each pair is {setpoint, sensor}. All or
    nothing: when one is refused, none is made."""
    result = LinkManyResult()
    seen = [str(p.get("setpoint") or "").lower() for p in pairs]
    for twice in sorted({s for s in seen if s and seen.count(s) > 1}):
        result.problems.append(f"{twice} is given twice: a setpoint is for one sensor")
    for i, pair in enumerate(pairs):
        r = link_setpoint(
            conn,
            str(pair.get("setpoint") or ""),
            str(pair.get("sensor") or ""),
            by=by,
            note=note,
            commit=False,
        )
        if r.problems:
            result.problems += [f"pair {i + 1}: {m}" for m in r.problems]
        else:
            sensor = r.after["setpoint_for"]["name"]
            result.linked.append({"setpoint": r.target.name if r.target else "", "sensor": sensor})
    if not result.problems and commit:
        # every pair checked out on its own: now make them, in one transaction
        result = _commit_all(conn, pairs, by, note)
    return result


def _commit_all(
    conn: psycopg.Connection, pairs: list[dict[str, str]], by: str | None, note: str | None
) -> LinkManyResult:
    """Make every link in one transaction (each was checked first)."""
    result = LinkManyResult()
    with conn.cursor() as cur:
        for i, pair in enumerate(pairs):
            try:
                spid, spname, _, _, _ = _point(cur, str(pair["setpoint"]))
                snid, snname, sncurie, _, _ = _point(cur, str(pair["sensor"]))
            except ValueError as exc:
                result.problems.append(f"pair {i + 1}: {exc}")
                continue
            cur.execute(
                "insert into relationship (subject_id, predicate, object_id, source_system) "
                "values (%s, %s, %s, %s) on conflict do nothing",
                (snid, HAS_SETPOINT, spid, OPERATOR),
            )
            after = {"setpoint_for": {"id": snid, "name": snname, "class": sncurie}}
            _log(cur, spid, "relate", {"setpoint_for": None}, after, by, note)
            result.linked.append({"setpoint": spname, "sensor": snname})
    if result.problems:
        conn.rollback()
    else:
        conn.commit()
        result.committed = True
    return result


@dataclass
class UnlinkManyResult(Result):
    committed: bool = False
    unlinked: list[dict[str, str]] = field(default_factory=list)  # {setpoint, sensor}
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def unlink_setpoints(
    conn: psycopg.Connection,
    setpoints: list[str],
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> UnlinkManyResult:
    """Take away the links of several setpoints in one go (0.45.4: the Undo of
    a group matched together on Data integration). All or nothing: a setpoint
    that is not linked refuses them all. Dry run unless commit."""
    result = UnlinkManyResult()
    with conn.cursor() as cur:
        for ref in dict.fromkeys(setpoints):
            try:
                spid, spname, _, _, _ = _point(cur, ref)
            except ValueError as exc:
                result.problems.append(str(exc))
                continue
            cur.execute(
                "delete from relationship r using entity e where e.id = r.subject_id "
                "and r.predicate = %s and r.object_id = %s returning r.subject_id::text, e.name",
                (HAS_SETPOINT, spid),
            )
            row = cur.fetchone()
            if row is None:
                result.problems.append(f"{spname} is not linked to a sensor")
                continue
            before = {"setpoint_for": {"id": row[0], "name": row[1]}}
            _log(cur, spid, "unrelate", before, {"setpoint_for": None}, by, note)
            result.unlinked.append({"setpoint": spname, "sensor": row[1]})
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
