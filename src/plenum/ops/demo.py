"""A sample building (0.28.0, docs/demo.md): `plenum demo`.

For someone who has just installed Plenum and has no export, no node and no
store yet: one made-up building, built through the same operations a person
uses, so that every page of the model has something on it to click. It goes
only into a Plenum that holds no model, and it is plainly made up: every
name begins with "Demo" or sits under the demo site.

Nothing here is real. The addresses are from the range set aside for
documentation (192.0.2.0/24) and no device is ever contacted.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from plenum.connectors.base import DiscoveredPoint
from plenum.ops.results import Result

SITE = "Demo Campus"
BUILDING = "Demo Building"
NODE = "demo-node"
LOOP = "Demo Air Loop"
BY = "plenum demo"

_ROOMS = {  # level -> rooms
    "Level 1": ["Lobby", "Room 101", "Room 102", "Room 103", "Mechanical Room"],
    "Level 2": ["Room 201", "Room 202", "Room 203", "Open Office"],
}
# the box that serves each room, by its number
_BOXES = {
    "VAV-101": ["Lobby", "Room 101"],
    "VAV-102": ["Room 102", "Room 103"],
    "VAV-201": ["Room 201", "Room 202"],
    "VAV-202": ["Room 203", "Open Office"],
}
_WIKI = f"""# {BUILDING}

This building is made up. `plenum demo` built it so that there is something
to look at on every page of the model.

## What is here

- Two levels and nine rooms (Spatial).
- One air handler, AHU-1, in the Mechanical Room, feeding four VAV boxes
  on one air loop; each box serves a zone of two rooms (Mechanical).
- An electric meter on the building (Utilities).
- A node that does not exist, with five devices and their points, bound to
  the equipment (Data sources, Data integration).

## What is not

No values. Nothing is polled, so Trends, Data quality and the point data
on Publish stay empty. `plenum demo values` writes made-up ones.

## Naming

Air handlers are AHU-n. Boxes are VAV-fnn: the level, then a number.
"""


# What each point is, by the name its device gives it. A point that is bound
# and not yet said to be anything is a plain Point: the pages work, but
# Data quality checks a temperature sensor only once it knows it is one.
POINT_CLASSES = {
    "SA-T": "brick:Supply_Air_Temperature_Sensor",
    "RA-T": "brick:Return_Air_Temperature_Sensor",
    "MA-T": "brick:Mixed_Air_Temperature_Sensor",
    "OA-T": "brick:Outside_Air_Temperature_Sensor",
    "SA-T-SP": "brick:Supply_Air_Temperature_Setpoint",
    "SA-P": "brick:Supply_Air_Static_Pressure_Sensor",
    "SF-SPD": "brick:Fan_Speed_Command",
    "SF-STS": "brick:Fan_Status",
    "CHW-VLV": "brick:Valve_Position_Command",
    "OA-DMPR": "brick:Damper_Position_Command",
    "ZN-T": "brick:Zone_Air_Temperature_Sensor",
    "ZN-T-SP": "brick:Target_Zone_Air_Temperature_Setpoint",
    "SA-FLOW": "brick:Supply_Air_Flow_Sensor",
    "DMPR-POS": "brick:Damper_Position_Command",
    "OCC": "brick:Occupancy_Status",
}


def classify(conn: psycopg.Connection, by: str = BY) -> list[str]:
    """Say what each of the sample building's points is, where it is still a
    plain Point. -> what went wrong, in words; empty when nothing did."""
    from plenum import ops

    with conn.cursor() as cur:
        cur.execute(
            """
            select p.id::text, cp.name from point p
            join connection_point cp on cp.id = p.connection_point_id
            join connection c on c.id = cp.connection_id
            join acquisition_node n on n.id = c.node_id
            join entity e on e.id = p.id
            join brick_class b on b.iri = e.brick_class
            where n.code = %s and b.curie = 'brick:Point'
            order by p.topic
            """,
            (NODE,),
        )
        plain = cur.fetchall()
    conn.rollback()
    problems = []
    for pid, name in plain:
        if name not in POINT_CLASSES:
            continue
        try:
            r = ops.set_point(conn, pid, brick_class=POINT_CLASSES[name], by=by, commit=True)
        except (ValueError, LookupError) as exc:
            conn.rollback()
            problems.append(f"{name}: {exc}")
            continue
        if r.problems:
            problems.append(f"{name}: {r.problems[0]}")
    return problems


def _locations_csv() -> str:
    rows = [
        "external_id,name,brick_class,parent_external_id,space_type,area,area_unit",
        f"DEMO,{SITE},Site,,,,",
        f"DEMO-B,{BUILDING},Building,DEMO,,42000,ft²",
    ]
    for li, (level, rooms) in enumerate(_ROOMS.items(), start=1):
        rows.append(f"DEMO-B-L{li},{level},Level,DEMO-B,,,")
        for ri, room in enumerate(rooms, start=1):
            rows.append(f"DEMO-B-L{li}-{ri},{room},Room,DEMO-B-L{li},,,")
    return "\n".join(rows) + "\n"


def _box_points(instance: int) -> list[DiscoveredPoint]:
    dev = str(instance)
    return [
        DiscoveredPoint("analogInput,1", dev, "ZN-T", "number", "degreesFahrenheit"),
        DiscoveredPoint("analogValue,2", dev, "ZN-T-SP", "number", "degreesFahrenheit", True),
        DiscoveredPoint("analogInput,2", dev, "SA-FLOW", "number", "cubicFeetPerMinute"),
        DiscoveredPoint("analogOutput,1", dev, "DMPR-POS", "number", "percent", True),
        DiscoveredPoint(
            "binaryInput,1", dev, "OCC", "bool", attributes={"enum_labels": ["Unocc", "Occ"]}
        ),
    ]


def _ahu_points(instance: int) -> list[DiscoveredPoint]:
    dev = str(instance)
    return [
        DiscoveredPoint("analogInput,1", dev, "SA-T", "number", "degreesFahrenheit"),
        DiscoveredPoint("analogInput,2", dev, "RA-T", "number", "degreesFahrenheit"),
        DiscoveredPoint("analogInput,3", dev, "MA-T", "number", "degreesFahrenheit"),
        DiscoveredPoint("analogInput,4", dev, "OA-T", "number", "degreesFahrenheit"),
        DiscoveredPoint("analogValue,1", dev, "SA-T-SP", "number", "degreesFahrenheit", True),
        DiscoveredPoint("analogInput,5", dev, "SA-P", "number", "inchesOfWater"),
        DiscoveredPoint("analogOutput,1", dev, "SF-SPD", "number", "percent", True),
        DiscoveredPoint(
            "binaryInput,1", dev, "SF-STS", "bool", attributes={"enum_labels": ["Off", "On"]}
        ),
        DiscoveredPoint("analogOutput,2", dev, "CHW-VLV", "number", "percent", True),
        DiscoveredPoint("analogOutput,3", dev, "OA-DMPR", "number", "percent", True),
    ]


@dataclass
class Demo(Result):
    action: str = "demo"
    committed: bool = False
    made: list[str] = field(default_factory=list)  # what was built, in words
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _holds(conn: psycopg.Connection) -> dict[str, int]:
    with conn.cursor() as cur:
        cur.execute("select kind, count(*) from entity group by kind")
        have = dict(cur.fetchall())
        cur.execute("select count(*) from acquisition_node")
        nodes = cur.fetchone()[0]
        cur.execute("select count(*) from brick_class where curie = 'brick:AHU'")
        classes = cur.fetchone()[0]
    conn.rollback()
    have = {k: v for k, v in have.items() if v}
    if nodes:
        have["node"] = nodes
    have["_classes"] = classes
    return have


def demo(conn: psycopg.Connection, commit: bool = False) -> Demo:
    """Build the sample building. A dry run unless `commit`. Refused when
    the model already holds anything: the sample is for a new install."""
    from plenum import ops

    result = Demo()
    have = _holds(conn)
    classes = have.pop("_classes")
    if have:
        said = ", ".join(f"{n:,} {kind}" for kind, n in sorted(have.items()))
        result.problems.append(
            f"this Plenum already holds a model ({said}). The sample building goes only into "
            "an empty one, so that it is never mixed with real buildings."
        )
        return result
    plan = [
        f"{SITE} > {BUILDING}: {len(_ROOMS)} levels, {sum(map(len, _ROOMS.values()))} rooms",
        f"AHU-1 feeding {len(_BOXES)} VAV boxes on one air loop, each box serving a zone "
        "of two rooms",
        "an electric meter on the building",
        f"node {NODE} with {len(_BOXES) + 1} devices and "
        f"{10 + 5 * len(_BOXES)} points, bound to the equipment and each said to be "
        "what it is (a supply air temperature sensor, a damper command)",
        "a Wiki page for the building",
    ]
    if not classes:
        plan.insert(0, "Brick's classes (as `plenum brick-load`)")
    if not commit:
        result.made = plan
        result.notes.append("Nothing is polled and no device is contacted: there are no values.")
        return result

    def did(r, what: str) -> bool:
        problems = list(getattr(r, "problems", None) or [])
        if problems or getattr(r, "ok", True) is False:
            result.problems.append(f"{what}: {problems[0] if problems else 'refused'}")
            return False
        return True

    if not classes:
        ops.brick_load(conn)
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "demo-locations.csv"
        file.write_text(_locations_csv(), encoding="utf-8")
        if not did(ops.load_locations(conn, file, source="demo", commit=True), "the spaces"):
            return result
    steps = [
        (
            "the air loop",
            lambda: ops.add_collection(
                conn, LOOP, "brick:Air_Loop", located_in=BUILDING, by=BY, commit=True
            ),
        ),
        (
            "AHU-1",
            lambda: ops.add_equipment(
                conn,
                "AHU-1",
                "brick:AHU",
                located_in="Mechanical Room",
                on=[LOOP],
                by=BY,
                commit=True,
            ),
        ),
    ]
    for box, rooms in _BOXES.items():
        level = "Level 1" if box.startswith("VAV-1") else "Level 2"
        steps.append(
            (
                box,
                lambda box=box, level=level: ops.add_equipment(
                    conn,
                    box,
                    "brick:VAV",
                    fed_by="AHU-1",
                    located_in=level,
                    on=[LOOP],
                    by=BY,
                    commit=True,
                ),
            )
        )
        steps.append(
            (
                f"the zone of {box}",
                lambda box=box, rooms=rooms: ops.add_zone(
                    conn, supply=box, rooms=rooms, by=BY, commit=True
                ),
            )
        )
    steps += [
        (
            "the electric meter",
            lambda: ops.add_equipment(
                conn,
                "Demo Main Electric Meter",
                "brick:Building_Electrical_Meter",
                located_in=BUILDING,
                by=BY,
                commit=True,
            ),
        ),
        (
            "the node",
            lambda: ops.register_node(conn, NODE, "Demo node (not a real host)", commit=True),
        ),
    ]
    devices = {"AHU-1": 301001} | {box: 301100 + i for i, box in enumerate(_BOXES, start=1)}
    for i, (name, instance) in enumerate(devices.items(), start=1):
        label = name.replace("-", "_")
        steps += [
            (
                f"device {label}",
                lambda label=label, instance=instance, i=i: ops.add_connection(
                    conn,
                    NODE,
                    "bacnet",
                    label,
                    f"bacnet://192.0.2.{10 + i}/{instance}",
                    f"demo/{label}",
                    group="AHU" if label.startswith("AHU") else "VAV",
                    vendor="Example Controls",
                    commit=True,
                ),
            ),
            (
                f"the points of {label}",
                lambda label=label, instance=instance, name=name: ops.learn(
                    conn,
                    label,
                    _ahu_points(instance) if name.startswith("AHU") else _box_points(instance),
                    commit=True,
                ),
            ),
            (
                f"binding {label}",
                lambda label=label, name=name: ops.bind_connection(
                    conn, label, name, by=BY, commit=True
                ),
            ),
        ]
    steps.append(("the Wiki page", lambda: ops.set_wiki(conn, BUILDING, _WIKI, by=BY, commit=True)))
    for what, step in steps:
        try:
            if not did(step(), what):
                return result
        except (ValueError, LookupError) as exc:
            result.problems.append(f"{what}: {exc}")
            return result
    wrong = classify(conn)
    if wrong:
        result.problems.append(f"what the points are: {wrong[0]}")
        return result
    result.committed, result.made = True, plan
    result.notes += [
        "Nothing is polled and no device is contacted: there are no values, so Trends, "
        "Data quality and point data stay empty. `plenum demo values --commit` writes "
        "made-up ones (docs/demo.md).",
        "To start again without it, make a new empty database and run `plenum migrate` "
        "(docs/demo.md).",
    ]
    return result
