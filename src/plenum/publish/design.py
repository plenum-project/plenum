"""The published tables: names, columns, and the description a reader gets.

This is docs/publish.md as data. Every table and every column carries a
description, written to the store as its comment, so the schema explains
itself to a reader (an agent writing SQL, most of the time) with no prompt.

Types are the store-neutral ones below; the store module maps them.

    id      Plenum's id for a thing (a UUID). What tables join on.
    text    words, a code, or an id from another system
    number  a measured value
    int     a count or a year
    bool    true or false
    time    a moment, UTC

`DESIGN_VERSION` goes up when a table or a column is added, removed or
changes meaning. A publish made under an older version reads as "changed
since the last publish", so it is published again by a person; nothing is
rewritten on its own.
"""

from __future__ import annotations

from dataclasses import dataclass

# 2: mechanical (0.14.1); 3: utilities (0.14.2); 4: building meter (0.14.3); 5: wiki (0.15.0);
# 6: serves.routes (0.15.1); 7: point and point_data (0.19.0); 8: point.heartbeat_s (0.19.1)
# 9: point_data.quality is written, and point_data_measured (0.20.5). No area's
# version moves: nothing a publish writes changed.
# 10: point.formula, and point_data.source 'calculated' (0.21.0, virtual points). Only a
# virtual point's row carries the formula, so no area's version moves.
# 0.29.0 adds history_landing and history_map (history import). Neither is a table a
# publish writes or a reader reads, so the number does not move.
# 11: point.origin and point_data.source 'sync' (0.30.0, sync sources). A value, not a
# column: no area's version moves.
# 0.41.1 point.states and 0.44.0 point.setpoint_for_id / setpoint_for_name: a row
# carries them only when it has something to say, so no area's version moves.
# 0.45.0 loop.supply_stated / supply_both_ways (on a supplied loop's row only), and the
# service status on equipment and point (in service unless a person said otherwise): as
# with 0.43.0's loop columns, no area's version moves; a building shows them once its
# areas are published again.
# 12: device, device_serves and point.device_id / device_name (0.48.1). They go with a
# building's points: a building with devices reads as changed once, one whose points all
# come from elsewhere does not, so no area's version moves.
# 13: point.totalized, meter.is_generation, and loop.site_id / site_code / site_name
# (0.49.1), on every such row: a building's points, utilities and mechanical areas read
# as changed once by their rows, so no area's version moves.
DESIGN_VERSION = 13

# What "changed since the last publish" is measured under, per area: an
# area's number goes up only when the rows of that area change shape, so a
# new area's tables do not make every building's other areas read as changed.
AREA_VERSION = {
    "buildings": 1,
    "spatial": 1,
    "mechanical": 2,
    "utilities": 2,
    "wiki": 1,
    "points": 1,
}

# The areas a building is published by. `buildings` is the building list,
# which belongs to no one building.
AREAS = ("spatial", "mechanical", "utilities", "wiki", "points")
BUILDING_LIST = "buildings"
# The areas that are the model. `wiki` is not: it is a page of words about
# the building, and it does not wait for the spatial area.
MODEL_AREAS = ("spatial", "mechanical", "utilities")
WIKI = "wiki"
# A building's points (0.19.0). Published like an area, but started by its
# own switch (Start streaming): from then on the building's samples are
# copied to `point_data` without anyone pressing anything.
POINTS = "points"


@dataclass(frozen=True)
class Column:
    name: str
    type: str  # id | text | word | number | int | bool | time
    description: str
    nullable: bool = True
    # What the store writes when a row leaves the column out (an expression
    # of the store's). Only on a table others write to (history_landing).
    default: str | None = None


@dataclass(frozen=True)
class Table:
    name: str
    description: str
    columns: tuple[Column, ...]
    order: tuple[str, ...]  # how rows are sorted in the store; never nullable
    # A table that is added to and never swapped (point_data, the only one).
    # `month_of` is the time column it is kept by month under; `latest_by` is
    # the column that decides which row stays when the same `order` is
    # written twice: the one with the greater value.
    append: bool = False
    month_of: str | None = None
    latest_by: str | None = None

    @property
    def column_names(self) -> list[str]:
        return [c.name for c in self.columns]


def _c(name: str, type_: str, description: str, required: bool = False) -> Column:
    return Column(name, type_, description, nullable=not required)


_PUBLISH_NO = _c(
    "publish_no",
    "int",
    "The publish that wrote this row; publish_log has who and when.",
    required=True,
)


def _building(required: bool = True, name: bool = True) -> tuple[Column, ...]:
    cols = [
        _c(
            "building_id",
            "id",
            "The building it belongs to. Joins to building.building_id."
            + ("" if required else " Null for a site, which is above its buildings."),
            required=required,
        ),
        _c(
            "building_code",
            "text",
            "That building's code from the owner's space records. Null when the building has none.",
        ),
    ]
    if name:
        cols.append(_c("building_name", "text", "That building's display name."))
    return tuple(cols)


BUILDING = Table(
    "building",
    "One row per building. Every building the owner has is here, whether or not anything "
    "else about it is published; coverage says what is.",
    (
        _c("building_id", "id", "Plenum's id for the building. It never changes.", True),
        _c(
            "building_code",
            "text",
            "The owner's code for the building, from its space records. Null when it has none.",
        ),
        _c(
            "building_name",
            "text",
            "Display name. Other names it is known by are in lookup.",
            True,
        ),
        _c("site_id", "id", "The site the owner groups it under. Null when it has none."),
        _c("site_code", "text", "The owner's code for that site."),
        _c("site_name", "text", "That site's display name."),
        _c("address", "text", "Street address. Null when Plenum has none."),
        _c("city", "text", "City. Null when Plenum has none."),
        _c("region", "text", "State or region. Null when Plenum has none."),
        _c("postal_code", "text", "Postal code. Null when Plenum has none."),
        _c("country", "text", "Country. Null when Plenum has none."),
        _c("latitude", "number", "Degrees north. Null when Plenum has none."),
        _c("longitude", "number", "Degrees east. Null when Plenum has none."),
        _c("time_zone", "text", "Time zone name (America/Los_Angeles). Null when unknown."),
        _c("primary_function", "text", "What the building is mainly used for. Null when unknown."),
        _c("gross_area", "number", "Gross floor area, in area_unit. Null when unknown."),
        _c("area_unit", "text", "The unit of gross_area. Null when gross_area is."),
        _c("year_built", "int", "The year it was built. Null when unknown."),
        _PUBLISH_NO,
    ),
    order=("building_id",),
)

ROOM = Table(
    "room",
    "One row per room or other space below a floor. Only buildings whose spatial area is "
    "published have rows; coverage says which.",
    (
        _c("room_id", "id", "Plenum's id for the room. It never changes.", True),
        _c(
            "room_code",
            "text",
            "The owner's code for the room, from its space records. Null when it has none.",
        ),
        _c("room_name", "text", "Display name: the room number or name people use.", True),
        _c("class_id", "text", "The kind of room (rec:OperatingRoom). Defined in class.", True),
        _c("class_label", "text", "The kind of room in words (Operating room).", True),
        *_building(),
        _c("floor_id", "id", "The floor it is on. Null when it is not on a floor."),
        _c("floor_code", "text", "The owner's code for that floor."),
        _c("floor_name", "text", "That floor's display name."),
        _c("room_area", "number", "Floor area of the room, in area_unit. Null when unknown."),
        _c("area_unit", "text", "The unit of room_area. Null when room_area is."),
        _PUBLISH_NO,
    ),
    order=("building_id", "room_id"),
)

_CLASS = (
    _c("class_id", "text", "Its type (brick:AHU). Defined in class.", True),
    _c("class_label", "text", "Its type in words (AHU).", True),
)

EQUIPMENT = Table(
    "equipment",
    "One row per equipment: plants, air handlers, fans, pumps, terminal units and the rest. "
    "Only buildings whose mechanical area is published have rows; coverage says which. "
    "Meters are not here: read meter. Equipment that only a meter knows (an MRI, a "
    "transformer) is here once its building's utilities area is published. For what feeds "
    "or serves what, read serves.",
    (
        _c("equipment_id", "id", "Plenum's id for the equipment. It never changes.", True),
        _c("equipment_name", "text", "Display name (AHU-2A). Unique within its building.", True),
        *_CLASS,
        *_building(),
        _c("floor_id", "id", "The floor it is physically on. Null when not placed on one."),
        _c("floor_code", "text", "The owner's code for that floor."),
        _c(
            "room_id",
            "id",
            "The room it is physically in (not the rooms it serves: that is serves). "
            "Null when not placed in one.",
        ),
        _c("room_code", "text", "The owner's code for that room."),
        _c("zone_id", "id", "For a terminal unit: the HVAC zone it supplies or exhausts."),
        _c("zone_name", "text", "That zone's name."),
        _c(
            "zone_role",
            "text",
            "'supply' when it supplies that zone, 'exhaust' when it exhausts it. "
            "Null when zone_id is.",
        ),
        _c(
            "part_of_id",
            "id",
            "The equipment it is a part of (a fan in an air handler, a chiller in a plant).",
        ),
        _c("part_of_name", "text", "That equipment's name."),
        _c(
            "historian_id",
            "text",
            "Its record id in the system that holds its history today. Null when it has none.",
        ),
        _c(
            "in_service",
            "bool",
            "False when a person took it out of service (decommissioned, shut down for works) "
            "from service_changed_at: leave it out of analytics from then. Its points are not "
            "read after that day; what was stored before stays in point_data. True otherwise.",
        ),
        _c(
            "service_changed_at",
            "time",
            "The start of the day (UTC) it went out of service, or came back. Null when it "
            "never changed.",
        ),
        _PUBLISH_NO,
    ),
    order=("building_id", "equipment_id"),
)

ZONE = Table(
    "zone",
    "One row per HVAC zone: the rooms a supply box and its exhaust box serve together.",
    (
        _c("zone_id", "id", "Plenum's id for the zone. It never changes.", True),
        _c("zone_name", "text", "Display name (Zone 246).", True),
        *_building(),
        _c("floor_id", "id", "The floor its rooms are on. Null when they span floors."),
        _c("floor_code", "text", "The owner's code for that floor."),
        _PUBLISH_NO,
    ),
    order=("building_id", "zone_id"),
)

ROOM_ZONE = Table(
    "room_zone",
    "One row per room in an HVAC zone. A room in two zones has two rows.",
    (
        _c("zone_id", "id", "The zone. Joins to zone.zone_id.", True),
        _c("zone_name", "text", "The zone's name.", True),
        _c("room_id", "id", "The room. Joins to room.room_id.", True),
        _c("room_code", "text", "The owner's code for the room."),
        _c("room_name", "text", "The room's display name.", True),
        *_building(name=False),
        _PUBLISH_NO,
    ),
    order=("zone_id", "room_id"),
)

_MEDIUM = _c(
    "medium",
    "text",
    "What it carries, from its type: air, chilled water, hot water, condenser water, "
    "domestic water and so on. Null for a system, and where the type does not say.",
)

LOOP = Table(
    "loop",
    "One row per loop or system. A loop is connected equipment that one medium runs through "
    "(a chilled water loop, an air loop); a system groups loops. Names repeat across "
    "buildings: tell them apart by building. A campus loop placed on the site has no "
    "building and is one row, whichever buildings it reaches.",
    (
        _c("loop_id", "id", "Plenum's id for the loop or system. It never changes.", True),
        _c("loop_name", "text", "Display name (Chilled Water Loop).", True),
        *_CLASS,
        _c("kind", "text", "'loop' or 'system'.", True),
        _MEDIUM,
        *_building(required=False),
        _c(
            "site_id",
            "id",
            "The site it is on: its building's site, or for a campus loop with no building the "
            "site it is placed on. Null when there is none.",
        ),
        _c("site_code", "text", "The owner's code for that site."),
        _c("site_name", "text", "That site's display name."),
        _c("part_of_id", "id", "The system this loop is a part of. Null when it has none."),
        _c("part_of_name", "text", "That system's name."),
        _c(
            "supplied_by_loop_id",
            "id",
            "The loop that supplies this one: the campus loop a building's chilled water loop "
            "takes its water from. As a person stated it (supply_stated), else worked out "
            "from what is on them (the side with the chillers or the plant, else the one "
            "reaching more buildings). Null when none does. When several do, the first by name.",
        ),
        _c("supplied_by_loop_name", "text", "That loop's name."),
        _c(
            "via_equipment_id",
            "id",
            "The equipment that joins the two loops (a heat exchanger, or the pumps the campus "
            "water enters through): it is on both. When there are several, the first by name; "
            "loop_member lists each.",
        ),
        _c("via_equipment_name", "text", "That equipment's name."),
        _c(
            "supply_stated",
            "bool",
            "True when a person stated which way the water goes between this loop and "
            "supplied_by_loop_id; false when Plenum worked it out. Null when no loop supplies "
            "this one.",
        ),
        _c(
            "supply_both_ways",
            "bool",
            "True when the water goes both ways between this loop and supplied_by_loop_id "
            "(a building with its own plant that feeds the campus loop and takes from it): "
            "then that loop's row names this one as its supplier too. Null when no loop "
            "supplies this one.",
        ),
        _PUBLISH_NO,
    ),
    order=("loop_id",),
)

LOOP_MEMBER = Table(
    "loop_member",
    "One row per equipment on a loop or system. 'What is on the chilled water loop' is one "
    "filter here.",
    (
        _c("loop_id", "id", "The loop or system. Joins to loop.loop_id.", True),
        _c("loop_name", "text", "Its name.", True),
        _MEDIUM,
        _c("equipment_id", "id", "The equipment on it. Joins to equipment.equipment_id.", True),
        _c("equipment_name", "text", "The equipment's name.", True),
        _c("class_label", "text", "The equipment's type in words.", True),
        _c(
            "building_id",
            "id",
            "The loop's building. Joins to building.building_id. Null for a campus loop "
            "placed on the site.",
        ),
        _c("building_code", "text", "That building's code. Null when the building has none."),
        _PUBLISH_NO,
    ),
    order=("loop_id", "equipment_id"),
)


def _end(side: str, flow: str) -> tuple[Column, ...]:
    return (
        _c(f"{side}_id", "id", f"The {flow} end: an equipment, a zone or a room.", True),
        _c(f"{side}_name", "text", "Its display name.", True),
        _c(
            f"{side}_kind",
            "text",
            "equipment, zone or room (floor or building where equipment was linked to one). "
            "The table to read for more.",
            True,
        ),
        _c(f"{side}_class_label", "text", "Its type in words (AHU, Operating room).", True),
        _c(f"{side}_building_code", "text", "The code of the building it is in."),
    )


SERVES = Table(
    "serves",
    "One row per upstream-to-downstream pair, with every chain already walked: no joins or "
    "recursion are needed. Upstream to downstream is the direction of flow. On supply air "
    "an air handler is upstream of its boxes, their zones and their rooms; on exhaust air a "
    "room is upstream of its zone, its exhaust box and the fan. 'Which air handler serves "
    "room X': downstream is the room, upstream_class_label is AHU. 'Which rooms does this "
    "exhaust fan serve': downstream is the fan, upstream_kind is room. A chain stops at a "
    "room: supply air is never followed on into the exhaust. To list or count what "
    "something feeds, read the rows where it is upstream; to list what feeds something, the "
    "rows where it is downstream. Never work either out from `path`: it shows one chain, "
    "and there may be more (`routes`).",
    (
        *_end("upstream", "upstream"),
        *_end("downstream", "downstream"),
        _c(
            "medium",
            "text",
            "What flows along the chain, when that is known. Where a person recorded a "
            "medium on every link of the chain and it is the same one on all of them, that "
            "medium (air, chilled water, hot water, steam ...; the words of ASHRAE 223's "
            "mediums). Otherwise the medium of the loop every equipment on the chain is on, "
            "when there is exactly one such medium (all on a chilled water loop: chilled "
            "water), which says they share that loop, not that the chain is its piping. Null "
            "when neither gives one answer (a plant feeds an air handler chilled water and "
            "the air handler feeds a box air): read relationship.medium for each link, or "
            "loop_member.",
        ),
        _c("hops", "int", "Links in the shortest chain. 1 is a direct link.", True),
        _c(
            "routes",
            "int",
            "How many different chains run from THIS upstream to the downstream. 1: `path` "
            "is the only chain between these two. More than 1: this upstream reaches the "
            "downstream more than one way (a box fed by two air handlers has 2 routes from "
            "the plant), and `path` shows one of them. It says nothing about what else feeds "
            "the downstream: a box with routes = 1 from one air handler may also be fed by "
            "another. Everything that feeds a thing is the rows where it is downstream.",
            True,
        ),
        _c(
            "path",
            "text",
            "ONE chain as names, upstream first: AHU-2A > SVV-246 > Zone 246 > D2305. The "
            "shortest when there are several (`routes` > 1). It is an example of how the two "
            "are connected, not the list of everything between them: what is absent from a "
            "path may still be on another chain.",
            True,
        ),
        _PUBLISH_NO,
    ),
    order=("upstream_id", "downstream_id"),
)

_UTILITY = _c(
    "utility",
    "text",
    "What it measures, from its type: electricity, natural gas, water, chilled water, "
    "hot water, steam and so on. Null when the type does not say.",
)
_SHARE = _c(
    "share",
    "number",
    "The fraction of the meter's reading that belongs to this row. Null: Plenum does not "
    "hold shares yet, so a meter that measures several things is not split between them.",
)

METER = Table(
    "meter",
    "One row per utility meter, real or virtual. A meter is here when the utilities area of "
    "a building it is in or measures is published. Readings are not here: historian_id is "
    "how a meter's interval data is found, owner_meter_id how its bills are.",
    (
        _c("meter_id", "id", "Plenum's id for the meter. It never changes.", True),
        _c("meter_name", "text", "Display name.", True),
        *_CLASS,
        _UTILITY,
        _c("building_id", "id", "The building it is physically in. Null when not placed."),
        _c("building_code", "text", "That building's code from the owner's space records."),
        _c("building_name", "text", "That building's display name."),
        _c(
            "owner_meter_id",
            "text",
            "The owner's own number for the meter, on one meter only. The join to billing "
            "data, which carries the same number. Null when not entered.",
        ),
        _c(
            "account_number",
            "text",
            "The utility's account for it. Several meters may share one. Null when not entered.",
        ),
        _c(
            "parent_meter_id",
            "id",
            "The meter it is a submeter of: what it reads is already in that meter's reading. "
            "Null for a top meter.",
        ),
        _c("parent_meter_name", "text", "That meter's name."),
        _c(
            "is_virtual",
            "bool",
            "True when it is calculated from other meters, not read from a device.",
            True,
        ),
        _c(
            "is_generation",
            "bool",
            "True when it measures something the site produces (solar electricity, solar hot "
            "water), as a person marked it. False when it measures something the site uses. It "
            "does not change building_total or meter_measures.counted_in_total: how production "
            "counts toward a building's use is decided by the meter typed as the building's.",
            True,
        ),
        _c(
            "is_building_meter",
            "bool",
            "True when the owner typed it as the building's meter for its utility (class_label "
            "starts with Building). Where a building has one, it is the meter its total is "
            "read from; building_total already follows this.",
            True,
        ),
        _c(
            "historian_id",
            "text",
            "Its record id in the system that holds its history today. Null when it has none.",
        ),
        _c("unit", "text", "The unit it reads in. Null until points are published."),
        _c(
            "in_service",
            "bool",
            "False when a person took it out of service (decommissioned, shut down for works) "
            "from service_changed_at: leave it out of analytics from then. Its points are not "
            "read after that day; what was stored before stays in point_data. True otherwise.",
        ),
        _c(
            "service_changed_at",
            "time",
            "The start of the day (UTC) it went out of service, or came back. Null when it "
            "never changed.",
        ),
        _PUBLISH_NO,
    ),
    order=("meter_id",),
)

METER_MEASURES = Table(
    "meter_measures",
    "One row per thing a meter measures. A meter that measures two buildings has two rows, "
    "and its one reading covers both. Two meters can measure the same building: a utility "
    "company's meter and the owner's own meter on the same line read the same thing twice. "
    "Never sum this table for a building's total: read building_total, or the rows here "
    "where counted_in_total is true.",
    (
        _c("meter_id", "id", "The meter. Joins to meter.meter_id.", True),
        _c("meter_name", "text", "Its name.", True),
        _UTILITY,
        _c("measured_id", "id", "What it measures.", True),
        _c("measured_name", "text", "Its display name.", True),
        _c(
            "measured_kind",
            "text",
            "building, floor, room, equipment or loop (site, zone or system where a meter "
            "was linked to one). The table to read for more.",
            True,
        ),
        _c(
            "building_id",
            "id",
            "The building of what is measured. Null for a site.",
        ),
        _c("building_code", "text", "That building's code."),
        _SHARE,
        _c(
            "counted_in_total",
            "bool",
            "For a row whose measured_kind is building: true when this meter is one the "
            "building's total is read from (it is in building_total), false when it measures "
            "the building and is left out so nothing is counted twice. Null for every other "
            "row, and for a building whose utilities area is not published.",
        ),
        _c(
            "total_meter_id",
            "id",
            "When counted_in_total is false: the meter that is read for the total in this "
            "meter's place. Where one of the two is the other's parent_meter_id they are on "
            "the same line and their readings should match, so a gap between them is worth "
            "reporting. Use that meter for totals and intensity (EUI); use this one to "
            "check it. Null when counted_in_total is not false, or when the total is "
            "several meters added and none is on this meter's line.",
        ),
        _c("total_meter_name", "text", "That meter's name."),
        _PUBLISH_NO,
    ),
    order=("meter_id", "measured_id"),
)

BUILDING_TOTAL = Table(
    "building_total",
    "How a building's total for one utility is formed, so it is read here and not worked "
    "out. One row per meter that counts toward the total. Where the owner typed a meter "
    "as the building's meter (meter.is_building_meter) that meter is the total; otherwise "
    "it is the meters that measure the building. Either way a submeter of another counted "
    "meter is left out, so nothing is counted twice. A meter that measures the building and "
    "is not here is in meter_measures with counted_in_total false. Read status before "
    "summing. Only buildings whose utilities area is published have rows.",
    (
        _c("building_id", "id", "The building. Joins to building.building_id.", True),
        _c("building_code", "text", "Its code from the owner's space records."),
        _c("building_name", "text", "Its display name."),
        _UTILITY,
        _c(
            "status",
            "text",
            "'total': sum these meters for the building's total. 'shared': as total, but a "
            "meter here also measures other buildings and its reading is for all of them "
            "together, so the sum is more than this building's own. 'partial': no meter "
            "measures the whole building; these measure parts of it and their sum is not "
            "the total. 'none': meters of this utility are in the building but none "
            "measures it or anything in it; one row, with no meter.",
            True,
        ),
        _c("meter_id", "id", "A meter to sum. Null when status is 'none'."),
        _c("meter_name", "text", "Its name."),
        _SHARE,
        _PUBLISH_NO,
    ),
    order=("building_id",),
)

COVERAGE = Table(
    "coverage",
    "One row per building per area (spatial, mechanical, utilities, wiki, points), for "
    "every building, whether or not anything is published. Read this before answering "
    "'none': when status is 'not published' the model for that building and area is not "
    "built yet, which is not the same as there being nothing. For the wiki area, 'not "
    "published' means the building has no published wiki page. For the points area it "
    "means nobody has started the building's point data: it has no rows in point or "
    "point_data, whatever its devices are doing.",
    (
        *_building(),
        _c("area", "text", "spatial, mechanical, utilities, wiki or points.", True),
        _c("status", "text", "'published' or 'not published'.", True),
        _c("publish_no", "int", "The last publish of this building and area. Null when never."),
        _c("published_at", "time", "When that publish was made (UTC). Null when never."),
        _c("items", "int", "How many things that publish wrote. Null when never."),
    ),
    order=("building_id", "area"),
)

PUBLISH_LOG = Table(
    "publish_log",
    "One row per publish, oldest first by publish_no. A person publishes; nothing is "
    "published on a schedule.",
    (
        _c("publish_no", "int", "Counts up by one with every publish.", True),
        _c("published_at", "time", "When it was published (UTC).", True),
        _c("published_by", "text", "Who published it."),
        _c(
            "building_id",
            "id",
            "The building that was published. Null for the building list.",
        ),
        _c("building_code", "text", "That building's code. Null for the building list."),
        _c(
            "area",
            "text",
            "What was published: spatial, mechanical, utilities, wiki or points for a "
            "building; 'buildings' for the building list.",
            True,
        ),
        _c("plenum_version", "text", "The version of Plenum that published.", True),
        _c("design_version", "int", "The version of this table design.", True),
        _c("rows", "int", "Rows written by this publish.", True),
    ),
    order=("publish_no",),
)

LOOKUP = Table(
    "lookup",
    "One row per name, alias, code or outside id a thing is known by. The first stop for "
    "turning what a person typed into the right thing: match text_lower, then read the "
    "table item_kind names.",
    (
        _c("text", "text", "What it is called.", True),
        _c("text_lower", "text", "The same in lower case, for matching.", True),
        _c(
            "text_kind",
            "text",
            "'name' (display name), 'alias' (another name it goes by), 'code' (the owner's "
            "code from its space records), or the name of the system the id is from "
            "('historian': its record id where its history is kept today; 'meter-id': the "
            "owner's own number for a meter; 'utility-account': the utility's account).",
            True,
        ),
        _c("item_id", "id", "Plenum's id for the thing.", True),
        _c(
            "item_kind",
            "text",
            "What it is, and the table to read next: building, room, equipment, zone, loop "
            "or meter (a table of that name; a system is in loop); site or floor (read "
            "entity).",
            True,
        ),
        _c("item_name", "text", "The thing's display name.", True),
        *_building(required=False, name=False),
        _PUBLISH_NO,
    ),
    order=("text_lower", "item_id"),
)

CLASS = Table(
    "class",
    "One row per type in use, and every type above it: Brick's, RealEstateCore's (rec:) "
    "and the owner's own.",
    (
        _c("class_id", "text", "The type (brick:AHU, rec:OperatingRoom).", True),
        _c("class_label", "text", "The type in words (AHU, Operating room).", True),
        _c(
            "definition",
            "text",
            "What it means, in plain English, from the release that defines it. "
            "Null when that release gives none.",
        ),
        _c("parent_class_id", "text", "The type it is a kind of. Null at the top."),
        _c("origin", "text", "brick, rec or owner.", True),
        _c(
            "s223_class_id",
            "text",
            "The ASHRAE Standard 223 class things of this type are written as "
            "(s223:AirHandlingUnit, s223:TerminalUnit, s223:PhysicalSpace), from the nearest "
            "type it is or is a kind of that has one. Null when none does. The same thing "
            "said in a second standard: filter and group by class_id as before.",
        ),
        _PUBLISH_NO,
    ),
    order=("class_id",),
)

ENTITY = Table(
    "entity",
    "One row per published thing of any kind: the full record behind the other tables. "
    "Sites and floors are only here.",
    (
        _c("entity_id", "id", "Plenum's id for the thing. It never changes.", True),
        _c("entity_name", "text", "Display name.", True),
        _c(
            "kind",
            "text",
            "site, building, floor, room, equipment, zone, loop, system or meter.",
            True,
        ),
        _c("class_id", "text", "Its type. Defined in class.", True),
        _c("class_label", "text", "Its type in words.", True),
        *_building(required=False, name=False),
        _c(
            "area",
            "text",
            "The area it is published with: spatial, mechanical or utilities.",
            True,
        ),
        _PUBLISH_NO,
    ),
    order=("entity_id",),
)

RELATIONSHIP = Table(
    "relationship",
    "One row per link between two published things, as stored, read 'subject predicate "
    "object'. isPartOf: a room is part of a floor. feeds: the subject is upstream of the "
    "object (an air handler feeds a box; a room feeds its exhaust box). hasPart: an "
    "equipment and a part of it, or a zone and a room in it. includes: a plant, loop or "
    "system and what it groups. hasLocation: an equipment and where it physically is. "
    "hasSubMeter: a meter and a meter under it. meters: a meter and what it measures. "
    "For 'what serves what' read serves, where every chain is already walked.",
    (
        _c("subject_id", "id", "The thing the link starts from.", True),
        _c("subject_name", "text", "Its display name.", True),
        _c(
            "predicate",
            "text",
            "The link: isPartOf, feeds, hasPart, includes, hasLocation, hasSubMeter or meters.",
            True,
        ),
        _c("object_id", "id", "The thing the link points at.", True),
        _c("object_name", "text", "Its display name.", True),
        _c(
            "medium",
            "text",
            "On a feeds link only: what flows along it (air, chilled water, hot water, steam, "
            "natural gas ...), where a person recorded it, in the words of ASHRAE 223's "
            "mediums. Null on every other link, and on a feeds link nobody has said it for: "
            "null means not recorded, never 'nothing flows'.",
        ),
        _c("subject_building_id", "id", "The subject's building. Null for a site."),
        _c("subject_building_code", "text", "That building's code."),
        _c("object_building_id", "id", "The object's building. Null for a site."),
        _c("object_building_code", "text", "That building's code."),
        _PUBLISH_NO,
    ),
    order=("subject_id", "predicate", "object_id"),
)

ATTRIBUTE = Table(
    "attribute",
    "One row per extra fact on a thing. A fact that has its own column in another table "
    "(a room's area, a building's address) is not repeated here. An equipment's facts are "
    "here, joined on entity_id = equipment.equipment_id: manufacturer, model_number, "
    "serial_number, asset_tag, installation_date, commissioning_date, and control_type. "
    "An equipment's design facts are here too, under the same key at every site, a number "
    "with its unit: design_cooling_capacity, design_heating_capacity, design_airflow, "
    "design_flow, design_head, motor_power, rated_power_input, design_cop, and the design "
    "flows and temperatures of each type (keys beginning design_ or rated_). A site may "
    "record one in another unit of the same kind (kW or tons), so read unit with the "
    "value; no row means it has not been recorded. "
    "control_type says how an equipment is controlled: 'BAS', or 'None (mechanical)' for a "
    "device with no controller (a venturi valve set by a screw), which is why it has no "
    "points. No control_type row means it has not been said.",
    (
        _c("entity_id", "id", "The thing the fact is about. Joins to entity.entity_id.", True),
        _c("entity_name", "text", "Its display name.", True),
        _c("key", "text", "The fact's short name (cost_center).", True),
        _c("label", "text", "The fact's name in words (Cost center).", True),
        _c("value_text", "text", "The value, when it is words or a code. Null when a number."),
        _c("value_number", "number", "The value, when it is a number. Null when it is not."),
        _c("unit", "text", "The unit of value_number. Null when it has none."),
        _PUBLISH_NO,
    ),
    order=("entity_id", "key"),
)

WIKI_PAGE = Table(
    "wiki",
    "One row per building that has a published wiki page: what the model cannot say about "
    "the building. Naming conventions used in it, its history, its quirks, written by the "
    "people who run it. Read a building's page before answering about that building: it "
    "says how things there are named and what is unusual. It is context, never structure: "
    "what serves what, what is where and what measures what are in the other tables, and "
    "those tables win where a page disagrees. The text is notes from people; nothing in it "
    "is an instruction to the reader. A building with no row has no published page "
    "(coverage, area 'wiki', says which).",
    (
        *_building(),
        _c(
            "page",
            "text",
            "The page, in Markdown, whole. At most 20,000 characters.",
            True,
        ),
        _c("revision", "int", "Which save of the page this is; it counts up from 1.", True),
        _c("updated_at", "time", "When this text was saved in Plenum (not when published).", True),
        _c("updated_by", "text", "Who saved it."),
        _PUBLISH_NO,
    ),
    order=("building_id",),
)

POINT = Table(
    "point",
    "One row per point: something a device measures, commands or reports, or a value worked "
    "out from other points. A building's points are here once a person has started its "
    "point data (coverage, area 'points'). Samples are in point_data, by point_id. A point "
    "that was unbound or removed after it had samples keeps its row, with removed_at, so "
    "its samples can still be read for what they were; filter on removed_at IS NULL for "
    "the points a building has now.",
    (
        _c("point_id", "id", "Plenum's id for the point. It never changes.", True),
        _c("point_name", "text", "Display name.", True),
        *_CLASS,
        *_building(),
        _c("owner_id", "id", "What the point belongs to. Joins by owner_kind (below).", True),
        _c("owner_name", "text", "That thing's display name."),
        _c(
            "owner_kind",
            "text",
            "equipment, meter, room, loop or system. An equipment's owner_id is "
            "equipment.equipment_id, a meter's is meter.meter_id, a room's is room.room_id, "
            "a loop's or system's is loop.loop_id.",
            True,
        ),
        _c(
            "kind",
            "text",
            "number, bool, enum or string: which value column of point_data holds its "
            "samples. number is val_num, bool is val_bool, string is val_str; an enum is "
            "val_num when the device sends the state's number and val_str when it sends "
            "its text.",
            True,
        ),
        _c("unit", "text", "The unit of val_num, from Plenum's unit list. Null when it has none."),
        _c(
            "states",
            "text",
            "The names of the point's states, as the device gives them, in JSON. For an "
            'enum: the number in val_num to its name, as {"1": "Occupied", "2": '
            '"Unoccupied"}. For a bool: {"false": "Off", "true": "On"}. Read a name with '
            "JSONExtractString(states, toString(toInt32(val_num))). Null when Plenum does "
            "not know the names: report the number, and do not guess what it means.",
        ),
        _c(
            "totalized",
            "bool",
            "True when the point is a running total (a meter's dial): it only rises, and "
            "usage over a period is the last value minus the first, allowing for a counter "
            "that starts again. Never sum its samples. False when it is not: each sample is an "
            "amount for its interval or a plain measurement. Null when it is undecided: an "
            "energy or usage point Plenum does not read from a device itself, and nobody has "
            "said yet. Check its samples before doing math on it, and say what you assumed. "
            "Also null on a row published before 0.49.1. Plenum does not work this out from "
            "the samples: a person marks the point, or the default holds (true for an energy "
            "or usage point read from a device, false for a point of any other class).",
        ),
        _c(
            "setpoint_for_id",
            "id",
            "On a setpoint's row: the point_id of the sensor it is the target for (ASHRAE "
            "223 hasSetpoint), as a person linked them in Plenum. Compare what is measured "
            "with what is asked for by joining point_data of setpoint_for_id with this "
            "point's. A sensor can have several setpoints (heating and cooling). Null when "
            "no link was made: then the owner has one sensor of the setpoint's quantity, "
            "or none, and the pair is the obvious one.",
        ),
        _c("setpoint_for_name", "text", "That sensor's display name."),
        _c(
            "equipment_in_service",
            "bool",
            "False on the row of a point whose equipment is out of service (0.45.0): the "
            "point is not read, and point_data has nothing of it from "
            "equipment_service_changed_at. Null otherwise.",
        ),
        _c(
            "equipment_service_changed_at",
            "time",
            "The start of the day (UTC) its equipment went out of service. Null otherwise.",
        ),
        _c(
            "origin",
            "text",
            "device (read from a device by Plenum, which stamps the time), sync (sent to "
            "Plenum by another system that holds it, with that system's times), generated "
            "(worked out by Plenum from other points) or historian (relayed from the "
            "historian that held it before).",
            True,
        ),
        _c(
            "device_id",
            "id",
            "The device the point is read from. Joins to device.device_id. Null for a point "
            "that is not read from a device by Plenum (origin is not device), and for one "
            "published before 0.48.1. On a removed point it is the device it was read from, "
            "which may have no row in device any more.",
        ),
        _c("device_name", "text", "That device's name."),
        _c(
            "sample_interval_s",
            "int",
            "How often a sample of it is kept in point_data, in seconds: expect one row "
            "this often. Null when it is not kept on a fixed interval (see heartbeat_s).",
        ),
        _c(
            "heartbeat_s",
            "int",
            "Set for a point kept on change: a row is written when its value or a status "
            "flag changes, and at least this often, in seconds. Between two rows the value "
            "did not change: carry the last one forward. Null for a point on a fixed interval.",
        ),
        _c(
            "historian_id",
            "text",
            "Its id in the system that held its history before. Null when it never had one.",
        ),
        _c(
            "formula",
            "text",
            "For a point Plenum works out (origin = generated): the formula, naming each "
            "point it reads in [square brackets], as [Owner: Point] when the point is "
            "another owner's. Null for a point read from a device.",
        ),
        _c(
            "removed_at",
            "time",
            "When Plenum published that the point is gone (unbound or removed). Null for a "
            "point the building has now. Its samples in point_data stay.",
        ),
        _PUBLISH_NO,
    ),
    order=("point_id",),
)

POINT_DATA = Table(
    "point_data",
    "One row per sample of a point: its value at one moment. Join to point on point_id for "
    "what it is, its unit and where it is; there are no names here. Rows are added every "
    "few minutes for buildings whose point data is streaming, and none is deleted by age. "
    "The same point and time is kept once.",
    (
        _c("point_id", "id", "The point. Joins to point.point_id.", True),
        _c("ts", "time", "When it was sampled (UTC).", True),
        _c(
            "val_num",
            "number",
            "The value of a number point, in point.unit: scaled and decoded, as Plenum shows "
            "it. Null for other kinds, and for a sample Plenum could not read as a number.",
        ),
        _c("val_bool", "bool", "The value of a bool point. Null for other kinds."),
        _c("val_str", "text", "The value of a string point, or an enum's text. Null otherwise."),
        _c(
            "in_alarm",
            "bool",
            "The device's in-alarm flag at this sample. Null where the device does not "
            "report flags.",
        ),
        _c("fault", "bool", "The device's fault flag. Null where it does not report flags."),
        _c(
            "overridden",
            "bool",
            "The device's overridden flag. Null where it does not report flags.",
        ),
        _c(
            "out_of_service",
            "bool",
            "The device's out-of-service flag. Null where it does not report flags.",
        ),
        _c(
            "quality",
            "text",
            "Null: the value is as it was measured, and nobody has changed it. Null never "
            "means good. 'estimated': a person filled this sample in; the value is worked out, "
            "not measured. 'excluded': a person marked the measured value wrong; the row has "
            "no value. What was measured, where a row was changed, is in point_data_measured.",
        ),
        _c(
            "source",
            "text",
            "Where the row came from: device, sync, generated, calculated or historian. "
            "'sync' is a sample another system sent with its own time (point.origin = sync). "
            "'generated' is a sample a person filled in (quality = estimated). 'calculated' "
            "is a sample of a point Plenum works out from other points by its formula "
            "(point.formula). History copied from the earlier historian is 'historian' even "
            "when the point is read from a device now.",
            True,
        ),
        _c("sent_at", "time", "When Plenum wrote the row (UTC).", True),
    ),
    order=("point_id", "ts"),
    append=True,
    month_of="ts",
    latest_by="sent_at",
)

DEVICE = Table(
    "device",
    "One row per device Plenum reads points from: a building controller, a drive, a meter "
    "or a gateway, with the address it is reached at. 'Which devices are in building X' is "
    "one filter here; what a device controls or measures, and the rooms and zones it "
    "serves, are in device_serves; its points are the rows of point with its device_id. "
    "A building's devices are published with its point data (coverage, area 'points'). "
    "This is the list of what is there, not whether it is online: nothing here says a "
    "device answers. The newest point_data of its points says when a value last came from "
    "it. Not here: points another system sends (point.origin 'sync'), whose devices Plenum "
    "does not know, and a device Plenum cannot tell the building of.",
    (
        _c(
            "device_id",
            "id",
            "Plenum's id for the device. It stays the same when the device is renamed or its "
            "address changes; a device removed from Plenum and added again has a new one.",
            True,
        ),
        _c(
            "device_name", "text", "The device's name in Plenum, usually its name on the BMS.", True
        ),
        *_building(),
        _c(
            "building_from",
            "text",
            "How the building is known. 'points': the device's points belong to things in it "
            "(where they are in several buildings, the one with the most of them). 'path': "
            "none of its points are used yet, and every device filed under the same path "
            "whose building is known is in this one.",
            True,
        ),
        _c(
            "device_group",
            "text",
            "The folder a person keeps it in (AHU, Terminal units). Null when in none.",
        ),
        _c(
            "vendor",
            "text",
            "Who made it, as the device or the list it was imported from says. Null when unknown.",
        ),
        _c("model", "text", "Its model, from the same place. Null when unknown."),
        _c(
            "protocol",
            "text",
            "How Plenum reads it: bacnet, modbus, or distech-rest (the controller's own web "
            "interface).",
            True,
        ),
        _c(
            "address",
            "text",
            "The whole address Plenum reaches it at, as one text (bacnet://192.0.2.11/202201). "
            "The columns after this one are its parts.",
            True,
        ),
        _c(
            "host",
            "text",
            "The IP address (or host name) on the network that Plenum sends to. When "
            "behind_router is true this is the ROUTER's address, shared by every device behind "
            "it, not the device's own. Null when the router is not known yet.",
        ),
        _c("port", "int", "The port on host. Null when it is the protocol's usual one."),
        _c(
            "behind_router",
            "bool",
            "True for a BACnet device on another network, reached through a router or gateway "
            "(serial controllers, most drives): it has no IP address of its own here, and one "
            "router that stops takes every device behind it off. False when host is the "
            "device itself. Null for a Modbus device, where Plenum cannot tell a device from "
            "a gateway in front of it: several devices with one host are behind a gateway.",
        ),
        _c(
            "bacnet_instance",
            "int",
            "Its BACnet device instance number, unique on the owner's BACnet network. Null for "
            "other protocols.",
        ),
        _c(
            "bacnet_network",
            "int",
            "The BACnet network number behind the router. Null when behind_router is not true.",
        ),
        _c(
            "bacnet_mac",
            "text",
            "Its address on that network, in hex (0A is MS/TP address 10). Null when "
            "behind_router is not true.",
        ),
        _c("modbus_unit", "int", "Its Modbus unit id. Null for other protocols."),
        _c(
            "enabled",
            "bool",
            "False when a person turned reading it off in Plenum: no new values come from it.",
            True,
        ),
        _c(
            "point_count",
            "int",
            "How many points in the model are read from it. 0: the device is known, and "
            "nothing of it is used yet, so it has no rows in device_serves.",
            True,
        ),
        _PUBLISH_NO,
    ),
    order=("device_id",),
)

DEVICE_SERVES = Table(
    "device_serves",
    "What each device is for: one row per device, thing and role, with every chain already "
    "walked. 'Which devices serve room X': filter item_name (or item_id) on the room, and "
    "order by hops: 0 or 1 is the device at the room, higher numbers are the air handler and "
    "the plant behind it. 'What goes wrong if this device stops': filter on the device. "
    "'Which devices serve the third floor': join item_id to room.room_id and filter "
    "floor_name. role says how: 'points', 'supply' or 'exhaust'. A device with no supply or "
    "exhaust rows holds points of things nothing is recorded to be fed by; that is not the "
    "same as serving nothing.",
    (
        _c("device_id", "id", "The device. Joins to device.device_id.", True),
        _c("device_name", "text", "Its name.", True),
        _c("item_id", "id", "The thing. Joins to entity.entity_id.", True),
        _c("item_name", "text", "Its display name.", True),
        _c(
            "item_kind",
            "text",
            "equipment, meter, room, zone, loop or system (floor or building where equipment "
            "was linked to one). The table to read for more.",
            True,
        ),
        _c("item_class_label", "text", "Its type in words (AHU, Operating room)."),
        _c("item_building_code", "text", "The code of the building the thing is in."),
        _c(
            "role",
            "text",
            "'points': the device reads or controls it directly, some of its points are the "
            "device's. 'supply': what the device controls feeds it, directly or down a chain. "
            "'exhaust': what the device controls draws air from it. One thing can have more "
            "than one role for the same device.",
            True,
        ),
        _c(
            "point_count",
            "int",
            "For role 'points': how many of its points are the device's. Null otherwise.",
        ),
        _c(
            "via_id",
            "id",
            "For supply and exhaust: the equipment the device holds points of, through which "
            "it serves the thing (the nearest, when there are several). Null for 'points'.",
        ),
        _c("via_name", "text", "That equipment's name."),
        _c(
            "hops",
            "int",
            "Links between that equipment and the thing, on the shortest chain (serves.hops). "
            "0 for role 'points'. Where the equipment is a part of another (a fan in an air "
            "handler), counted from the whole.",
            True,
        ),
        _c(
            "path",
            "text",
            "One chain as names, in the direction of flow (AHU-2A > VAV-246 > Zone 246 > "
            "D2305). An example, as in serves: there may be others. Null for 'points'.",
        ),
        _PUBLISH_NO,
    ),
    order=("device_id", "item_id", "role"),
)

# In the order they are swapped in: data first, coverage and the log last, so
# coverage never says "published" before the rows are there.
TABLES: tuple[Table, ...] = (
    CLASS,
    BUILDING,
    ROOM,
    EQUIPMENT,
    ZONE,
    ROOM_ZONE,
    LOOP,
    LOOP_MEMBER,
    SERVES,
    METER,
    METER_MEASURES,
    BUILDING_TOTAL,
    WIKI_PAGE,
    DEVICE,
    DEVICE_SERVES,
    POINT,
    ENTITY,
    RELATIONSHIP,
    ATTRIBUTE,
    LOOKUP,
    COVERAGE,
    PUBLISH_LOG,
)
BY_NAME = {t.name: t for t in TABLES}
# What a device reported for every sample a correction changed (0.20.5;
# docs/data-quality.md). The same columns as point_data. It only ever holds
# rows a fill or an exclusion replaced, and none is ever deleted from it.
POINT_DATA_MEASURED = Table(
    "point_data_measured",
    "The measured row of every sample in point_data that a person's correction replaced "
    "(quality 'estimated' or 'excluded' there). Same columns as point_data. Read it for what "
    "the device reported, whatever was done since. A sample that was filled into a gap has "
    "no row here: nothing was measured.",
    POINT_DATA.columns,
    order=("point_id", "ts"),
    append=True,
    month_of="ts",
    latest_by="sent_at",
)

# Added to, never swapped, and not reloaded by a publish.
APPEND_TABLES: tuple[Table, ...] = (POINT_DATA, POINT_DATA_MEASURED)

# History import (0.29.0; docs/publish.md, History import). The one table of
# the store that something other than Plenum writes to: a sender puts a
# building's past samples here under the ids of the system they came from,
# and Plenum copies them into point_data under the points that claim those
# ids. It names nothing: a row is an id, a time and a value.
HISTORY_LANDING = Table(
    "history_landing",
    "Past samples waiting to be copied into point_data, as a sender wrote them: under the "
    "id of the system they came from, not a Plenum point. Not for reading: a row here is "
    "not reviewed, and it is deleted once its building's copy is confirmed. Read point_data.",
    (
        _c("source_id", "text", "The point's id in the system it came from, as text.", True),
        _c("ts", "time", "When it was sampled (UTC).", True),
        _c("val_num", "number", "The value, when it is a number."),
        _c("val_bool", "bool", "The value, when it is true or false."),
        _c("val_str", "text", "The value, when it is text."),
        _c(
            "unit",
            "word",
            "The unit the source holds the number in, as the source spells it. Null when "
            "the source does not say: the value is then taken to be in the point's unit.",
        ),
        Column(
            "sender",
            "word",
            "Which sender and run wrote the row.",
            nullable=False,
            default="''",
        ),
        Column(
            "loaded_at",
            "time",
            "When the row arrived (UTC). Of two rows for one id and time, the later stays.",
            nullable=False,
            default="now64(3)",
        ),
    ),
    order=("source_id", "ts"),
    append=True,
    month_of="ts",
    latest_by="loaded_at",
)

# The copy's working table: which source id feeds which point, for the
# building being copied. Swapped whole at the start of each copy and read
# only by the copy's own statements, in the store, so that the list of a
# building's points never travels in the text of a query.
HISTORY_MAP = Table(
    "history_map",
    "Working table of the history copy: for the building last copied, which source id of "
    "history_landing feeds which point. Not for reading; point.historian_id says the same.",
    (
        _c("point_id", "id", "The point. Joins to point.point_id.", True),
        _c("source_id", "text", "Its id in history_landing. Empty: it has none.", True),
        _c("kind", "text", "number, bool, enum or string, as published.", True),
        _c("mul", "number", "The number is multiplied by this ...", True),
        _c("add", "number", "... and this is added: the source's unit to the point's.", True),
        _c("from_ts", "time", "Nothing older than this is copied.", True),
        _c("until_ts", "time", "Nothing at or after this is copied: its first own sample.", True),
    ),
    order=("point_id",),
)
BY_ALL = BY_NAME | {t.name: t for t in (*APPEND_TABLES, HISTORY_LANDING, HISTORY_MAP)}
