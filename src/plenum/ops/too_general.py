"""Points whose class says less than their name does (0.42.0).

The Brick check (SHACL) asks whether each class exists and each link is one
Brick allows. It does not ask whether the class is the most specific one
that fits, and Brick never requires that. So a reheat valve's command, put
on the VAV box as a plain Valve Position Command, passes: valid, and silent
about which valve it opens. A fault rule that has to tell a heating valve
from a cooling valve cannot use it, and only the name says what it is.

This check reads what the point's own name, its device's name for it and
its owner say, and lists every point where the model says less than that,
or something else:

- **Valve on its equipment.** A valve point whose owner is not a valve.
  Brick says what a valve controls on the valve (Reheat Valve, Chilled
  Water Valve, Hot Water Valve), so the fix is a part of the equipment of
  that class, and the point moved onto it (`move_points`). The words name
  the class to use when they say it (hot water, reheat, chilled water,
  steam, heating, cooling); when they do not, the finding says so.
- **Name and class disagree.** The device's name says one kind of quantity
  (flow, temperature, pressure, humidity, a valve, a damper, speed, power)
  and the class says a different one: an airflow command classed as a
  valve command.

It reads names only, in no vendor's dialect, and never changes anything.
A finding is a question for a person, as a Brick finding is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import psycopg

from plenum.ops.point_list import PointRow, PointsResult, model_points
from plenum.ops.results import Result

# Whole words (after a device name is split at case changes, digits and
# punctuation) that say what kind of quantity a point is.
FAMILIES: dict[str, set[str]] = {
    "temperature": {"temp", "tmp", "temperature", "temps"},
    "flow": {"flow", "cfm", "gpm", "flw"},
    "pressure": {"press", "pressure", "static", "dp", "prs"},
    "humidity": {"hum", "humidity", "rh"},
    "valve": {"vlv", "valve", "valves"},
    "damper": {"dmp", "dmpr", "damper", "dampers"},
    "speed": {"speed", "spd", "freq", "frequency", "hz"},
    "power": {"kw", "power", "pwr"},
}

# What the words say a valve opens -> the Brick valve class.
_HOT = {"hw", "hotwtr", "hotwater", "hhw", "hws"}
_CHILLED = {"chw", "chwtr", "chilled", "chilledwater", "chws"}


def words(text: str | None) -> list[str]:
    """`SupAirFlowCmd` -> sup, air, flow, cmd; `HotWtrVlvCmd` -> hot, wtr, vlv, cmd."""
    if not text:
        return []
    spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", text)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    return [w for w in re.split(r"[^A-Za-z]+", spaced.lower()) if w]


# Word pairs that name a quantity other than their parts: "heat flow" is
# thermal power (a heat meter's BTU/h), not a fluid flow.
_PAIRS: dict[tuple[str, str], str] = {
    ("heat", "flow"): "power",
    ("energy", "flow"): "power",
}


def families(ws: list[str]) -> set[str]:
    found: set[str] = set()
    rest = list(ws)
    for i, pair in enumerate(zip(ws, ws[1:], strict=False)):
        if pair in _PAIRS:
            found.add(_PAIRS[pair])
            rest[i] = rest[i + 1] = ""
    return found | {f for f, keys in FAMILIES.items() if keys & set(rest)}


def valve_class(ws: list[str], terminal: bool) -> str | None:
    """The valve class the words name, or None when they name none."""
    joined = set(ws) | {a + b for a, b in zip(ws, ws[1:], strict=False)}
    if "reheat" in joined or "rht" in joined:
        return "brick:Reheat_Valve"
    if joined & _CHILLED:
        return "brick:Chilled_Water_Valve"
    if joined & _HOT:
        return "brick:Reheat_Valve" if terminal else "brick:Hot_Water_Valve"
    if "steam" in joined or "stm" in joined:
        return "brick:Steam_Valve"
    if "heating" in joined or "htg" in joined:
        return "brick:Heating_Valve"
    if "cooling" in joined or "clg" in joined:
        return "brick:Cooling_Valve"
    return None


@dataclass
class TooGeneral:
    point_id: str
    point: str
    owner: str
    building: str
    device_name: str | None
    curie: str
    kind: str  # "valve on its equipment" | "name and class disagree"
    says: str  # what the words say, in a few words
    suggest: str | None = None  # a class, when the words name one


@dataclass
class TooGeneralResult(Result):
    findings: list[TooGeneral] = field(default_factory=list)
    by_kind: dict[str, int] = field(default_factory=dict)
    checked: int = 0
    left: int = 0  # findings a person left as they are (0.45.4), not listed
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _under(cur: psycopg.Cursor, curie: str) -> set[str]:
    """The curies of a class and every class under it, owner-added included."""
    cur.execute(
        "with recursive t as (select iri from brick_class where curie = %s "
        "union select s.class_iri from brick_subclass s join t on s.parent_iri = t.iri) "
        "select b.curie from t join brick_class b on b.iri = t.iri",
        (curie,),
    )
    return {r[0] for r in cur.fetchall()}


def too_general(
    conn: psycopg.Connection, building: str | None = None, listed: PointsResult | None = None
) -> TooGeneralResult:
    """Every point of `building` (or of every building) whose class says less
    than its names do. A point a person left as it is (Needs attention,
    Leave it, 0.45.4) is not listed: `left` counts them. Reads only.
    `listed`: the building's points, when the caller has read them already."""
    result = TooGeneralResult()
    if listed is None:
        listed = model_points(conn, building, limit=10**9)
    if listed.problems:
        result.problems = list(listed.problems)
        return result
    with conn.cursor() as cur:
        valves = _under(cur, "brick:Valve")
        terminals = _under(cur, "brick:Terminal_Unit")
        owners = {p.owner_id for p in listed.points if p.owner_kind == "equipment"}
        cur.execute(
            "select e.id::text, b.curie from entity e join brick_class b on b.iri = e.brick_class "
            "where e.id = any(%s::uuid[])",
            (list(owners),),
        )
        owner_class = dict(cur.fetchall())
        left = left_points(cur, "type")
    conn.rollback()
    for p in listed.points:
        result.checked += 1
        found = _finding(p, owner_class, valves, terminals)
        if found is None:
            continue
        if p.id in left:
            result.left += 1
        else:
            result.findings.append(found)
    for f in result.findings:
        result.by_kind[f.kind] = result.by_kind.get(f.kind, 0) + 1
    result.findings.sort(key=lambda f: (f.building.lower(), f.kind, f.owner.lower(), f.point))
    return result


def left_points(cur: psycopg.Cursor, kind: str) -> set[str]:
    """The points a person left as they are for a check (0.45.4)."""
    cur.execute("select point_id::text from point_check_left where check_kind = %s", (kind,))
    return {r[0] for r in cur.fetchall()}


def _finding(
    p: PointRow, owner_class: dict[str, str], valves: set[str], terminals: set[str]
) -> TooGeneral | None:
    """What is wrong with one point's class, or None."""
    ws = words(p.device_name) + words(p.name)
    label_words = set(words(p.class_label))
    is_valve_point = "valve" in label_words
    oc = owner_class.get(p.owner_id)
    if is_valve_point and p.owner_kind == "equipment" and oc not in valves:
        cls = valve_class(ws + words(p.owner), oc in terminals)
        says = cls.split(":", 1)[1].replace("_", " ").lower() if cls else "no medium named"
        return TooGeneral(
            p.id,
            p.name,
            p.owner,
            p.building,
            p.device_name,
            p.curie,
            "valve on its equipment",
            says,
            cls,
        )
    dev = families(words(p.device_name))
    cls_f = families(list(label_words))
    if dev and cls_f and not dev & cls_f:
        return TooGeneral(
            p.id,
            p.name,
            p.owner,
            p.building,
            p.device_name,
            p.curie,
            "name and class disagree",
            f"name says {', '.join(sorted(dev))}; class says {', '.join(sorted(cls_f))}",
        )
    return None
