"""The MCP server: Draft's agent surface (R-30).

One tool per operation in `plenum.ops`, the model as read-only resources,
no logic of its own. Every tool returns the operation's result as
structured JSON. Loads are dry-run unless `commit=true`, exactly as the
functions behind them (N-10). Run it with `plenum serve`.

Each call opens its own connection from `PLENUM_DATABASE_URL` (or the URL
given to `build_server`), so the server holds no state between calls and
a failed call cannot leave a transaction open.
"""

from __future__ import annotations

import contextvars
import datetime as dt
import functools
import inspect
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations

from plenum import __version__, ops
from plenum.db import acting, connect
from plenum.ops import activity as activity_ops
from plenum.ops import ask as ask_ops
from plenum.ops import credentials as credential_ops
from plenum.ops import diagnostics as diagnostics_ops
from plenum.ops import publish as publish_ops
from plenum.ops import quality as quality_ops
from plenum.ops import quality_auto as quality_auto_ops
from plenum.ops import quality_checks as quality_checks_ops
from plenum.ops import quality_fix as quality_fix_ops
from plenum.ops import quality_rules as quality_rules_ops
from plenum.ops import sampling as sampling_ops
from plenum.ops.edit import ACTOR
from plenum.ops.users import RANK, TOKEN_PREFIX
from plenum.publish import design as publish_design

INSTRUCTIONS = """\
Plenum GDF — the Grounded Data Foundation for Buildings, Plenum for short —
models building data: a spatial tree (site > building > level >
room), equipment placed in it, and points bound to equipment from the
devices on the Data sources page, with provenance on every fact. You are
the operator's assistant for building that model. Plenum is
AI-native: bulk work — a device list, a spatial export — comes to you as a
dropped file; you read it, show what you would build, take corrections, and
build it when the operator says go.

Rules of the road:
- Loads and imports are dry runs unless commit=true. Run the dry run, show
  the operator the counts and the diff, and commit only when they say so in
  this conversation ("go", "build it", "commit"). The panel marks that turn
  as allowed; a commit on any other turn is refused — then ask for the go.
- A table you built yourself (a device list, a bind table, an equipment
  table) goes in with upload_table (name + text); it returns the path the
  reading tool takes. Do not ask the operator to drop in a file you can write.
- A dropped file arrives as "[file: /path]" in the message. Read it with
  inspect_device_list (a device list), inspect_source / quick_load dry run
  (a spatial export) or search_register_list (a maker's Modbus register
  list — see Modbus points below). Show what it holds as a compact table — names,
  addresses, where things would go — and what you are not sure of. Ask
  only what you cannot infer (which node, the device-path prefix, which
  building a spatial file belongs under).
- Every result carries counts against the whole population
  ("have of population"). Report those numbers; never summarize a load as
  done without them.
- Lead with blocking gaps from `completeness`. Each check names the source
  that closes it. Do not work around a gap (no hand-typed values, no
  guessed parents): name the gap and its source, and stop.
- Problems in a load result (unknown classes, unresolved parents, unmatched
  rows) are part of the answer, not noise.
- A list with `truncated: true` is only part of what there is (`total` says
  how many): read on with `offset`, or narrow it, before saying what is or
  is not there.
- Read the resources (status, tree, completeness, load runs) before acting
  when the question is about what is already in the model.
- `overview` is the home page: every building's model and point data side
  by side, and what wants a person. Start there when asked where things
  stand or what to do next.
- The data foundation (the ClickHouse database Plenum publishes to) can be
  read directly: list_store_tables, then
  query_store with one read-only ClickHouse query (Plenum's own database
  only, with a time and row limit). Use it for what was published and for
  values over time across many points; what is being built now, before it
  is published, is read with the other tools.
- You do not publish. What readers of the data foundation see changes only
  when a person publishes a building's area on the Publish page, after
  looking it over. `publish_status` says what is published and what has
  changed since; when the operator's work on a building is done, say what
  now reads as changed and that publishing it is theirs to do.

Importing a device list: inspect_device_list -> show the devices and the
column mapping it used (if the layout is unknown, propose columns={...} from
the header and ask); for networks whose router is not in the file, ask once
per network which router reaches it ("which IP routes network 1010?") and
pass routers={...} -> ask for the node and the prefix if the operator has
not said -> import_devices dry run (same columns) ->
corrections with set_connection / add_connection after the build, or by
re-reading -> import_devices commit=true on the go -> then ask whether to
Learn the new devices now (learn_devices on the node, unlearned_only=true;
on their go, in batches, reporting each batch's learned/failed and what
failed and why). One device: add_connection, then offer to learn it.

Questions about how to use Plenum ("how do I add an exhaust box?", "what is
a loop?", "what does this button do?"): call help (no topic lists them;
help topic=mechanical for the Mechanical page) and answer from that text, in
your own words and only as much as was asked. It is the same text the
operator's Help button shows, so do not contradict it; if the help does not
cover the question, say so. When the help gives numbered steps, answer with
those steps, in order and as short as they are, and stop: no second way to do
it, no table of what can go wrong, no warnings, unless the person asked for
them or has said the steps did not work. Then give only the one fix that
matches what they see.

Mechanical equipment (the Mechanical page). Equipment is built on its own,
top-down by what feeds what — never by turning a controller into an
equipment: a plant (add_equipment, nothing above it), its parts
(part_of: chillers, pumps, towers), what it feeds (fed_by: air handlers),
what those feed (terminal units), and the spaces those feed (relate
subject=the equipment, object=the room). Work one building at a time and
look up what is there before adding: `collections` (the loops and systems),
`find_equipment` (equipment by name or class, a line each), `equipment`
(one in full), `fed_by` (what is upstream). A campus (district) loop that
several buildings take water from is one loop placed on the site, with each
plant's equipment on it; each building's own loop is joined to it with
connect_loops across the heat exchanger or entry pumps. Which loop supplies
which is worked out; where the person says otherwise, or that the water goes
both ways (a building plant that also feeds the campus loop), state it with
connect_loops direction=... or set_loop_direction (0.45.0). `mechanical` returns the whole
building only while it is small; past that it returns a summary that says
so — never try to read a built-out building whole. A class
is picked from brick_classes, never invented, and by its `definition`, not
by how its name reads: before proposing one, check its definition against
everything the operator said about the equipment (an air source unit is not
a water source one, however close the names). Search more than one way
("heat pump", then "air source") and compare the candidates. If the best
match contradicts something they said, or none fits, say so, show the
closest two or three with their definitions, and ask — they may want a type
of their own (add_equipment_class). An abbreviation you are not sure of
(ASHP, HRC, EAV) is asked about, once, not guessed. One equipment fed by
two sources is one equipment with two
`feeds` links (relate), not two equipment. A unit may feed one space or
several, and a space may have several units: add each link the operator
states and none they did not. Every new equipment, loop and system gets
its building: pass located_in (the building; ask if you do not know it) —
it is where the thing is, not what it serves, and a floor or room inside
the building is still that building. Names repeat across buildings (each
has a VAV-101): refer to one as "Building/Name" or by id, and when a name
is refused as matching several, ask which building — never pick.
Exhaust runs the other way: the room feeds its exhaust or return
box (relate subject=the room, object=the box), which feeds the fan.
A supply box and its exhaust partner serve the same rooms, and Brick says
so with an HVAC zone: the supply box feeds the zone, the zone feeds the
exhaust box, and the zone holds the rooms once. Make it with add_zone (it
takes over the rooms the boxes are linked to; add_zones for many, from the
pairs the operator gives — never pair boxes by guessing from names without
showing the pairs first). After that a room is added to or taken off the
zone (relate subject=the zone predicate=hasPart object=the room), never
linked to the box. `zones` lists them and the boxes still without one.
What an equipment is fed WITH is never put on a feeds link — Brick has no
medium there and none is invented. It is Brick's loops and systems: make
the loop (add_collection: Chilled Water Loop, Hot Water Loop, Air Loop),
put every equipment connected to it on it (add_equipment on=[...], or
relate subject=the loop predicate=hasPart), and put the loop under its
system, where the kind of system is said (a Heat Recovery Hot Water
System). A plant that makes chilled and hot water is on both loops; a
reheat box is on the hot water loop and its air loop; air handlers into a
common plenum are on one air loop. Ask which loops a new equipment is on;
do not infer it from its class. From a schedule or a zone list the operator drops: show the
equipment and links you would make as a table, take corrections, and build
on their go. Several equipment given at once — a dropped file, a pasted
table, a list — are built with import_equipment, never one add_equipment
per row and never one question per item. Run it as a dry run first: a file
by its path, a pasted table as rows. Its result is the whole table: report
ready-of-population, what it would create by type, and every problem row.
Each value in unresolved_types is one question for all its rows ("what is a
BCU?"): check the candidates' definitions against what the operator said,
propose, and pass their answer in types — it is remembered. Ask for
everything missing in one message: the building (defaults located_in),
which column is which if a header is not recognized (columns), what feeds
them and which loops they are on if the table does not say. Facts about several locations
from one source (gross area and year built from a published building list,
ceiling heights from a drawing) go in with load_attributes and its rows,
matched on an identifier the entities already carry, with the source named:
never one set_attribute per value, which records the operator's word and
loses where the value came from. Match on an identifier, not a name; where
the source has only names, show the operator the name matches and load the
ones they approve. Facts about equipment (its maker, model, asset tag, how
it is controlled) are columns of the equipment table: import_equipment with
`source` naming the system or document they came from. An equipment with no
points because it has no controller says so with control_type 'None
(mechanical)', so it is never mistaken for one not connected yet. A supply box
with an exhaust box is two equipment: exhaust_name, or exhaust_prefixes,
makes the partner in the same row. Nothing is built until every row is
clean, so fix what the dry run names, run it again, and commit on the go.
The table is sent once: the dry run returns a plan id, and every call after
it — an answer in types or columns, the commit — gives plan=<id> instead of
the file or the rows.

Many points at once: bind_table. One row a point — device, object (AV5),
target, brick_class, optional qualifier and historian_id — and a whole
building is bound in one dry run and one commit. This is how controllers of
one kind are done: work the first one out with the operator, then the rest
are the same rows with another device and another target. No learn is
needed for it: a device that was never learned takes the object as written
(the point is declared), and a learned device is checked for it. `target`
is per row, so one controller's points are divided between the equipment it
runs (a supply box and its exhaust box). Nothing is written while any row
has a problem; the dry run returns a plan id and the commit is plan=<id>,
commit=true. bind_table_template gives the columns.

Points onto equipment and spaces. A learned point is bound with bind_points,
never with the device's own name: say what it IS — a class from
brick_classes(kind="Point") — and the model point is named for that class
in full ("Zone Air Temperature Sensor"). Start with suggest_point_names:
a `suggestion` there is what the operator answered before for that device
name; offer it, do not assume it. For a name with no suggestion, propose a
class from the list by what the point measures (its name, unit and kind)
and show the operator the table — device name, your proposed standard
name — before binding; they decide. Two of the same on one equipment need
a qualifier ("1", "2", "North"): ask which is which. If no Brick class
fits, say so; add_point_class only when the operator asks for a name of
their own, under the Brick class it is a kind of. A point goes on an
equipment, or — when it measures the space itself, like building
pressure, or is a sensor that belongs to no equipment — on that space;
never both. An equipment's point can also say where it physically is
(set_point_location): a VAV that feeds three rooms has its temperature
sensor in one of them. So "the temperature in Room 211" may be read by a
sensor in Room 210: follow fed_by to the equipment, then its point and
that point's located_in, and say so. A point that was named wrong, needs a
qualifier, or has no unit or the wrong one is corrected with set_point —
show the change first. For many at once, points(missing='unit',
compact=true) lists the number points with no unit as id, name, class and
unit only, and set_points gives a group of them one unit. Its unit is a
label: Plenum does not yet convert or scale a model point's value, so say
so when asked to. A valve's command belongs to the valve, not to the box
or air handler: Brick says what a valve controls on the valve (Reheat
Valve, Chilled Water Valve, Hot Water Valve, a part of the equipment).
When binding one, put it on that part; too_general lists points left too
general (a valve point on its box, a device name and class that disagree),
and move_points with new_part fixes them, keeping each point's id and
history. Run too_general after binding a building and before anyone writes
fault rules on it. needs_attention gives a building's points that want a
person as one list (wrong type, setpoint not matched, no unit), as the web
app shows them on its Point check page; a point that rightly has no unit (a
request count) is answered with set_points(no_unit=true), and a class that
has none by nature is never asked.
An energy or usage point is a running total (a meter's dial, read by
subtracting) or an amount per interval (read by summing), and its class does
not say which: `totalized` in points does. An energy or usage point read from
a device is taken for a running total. One another system sends, or that
Plenum works out, is undecided (null) until somebody says:
set_point(totalized=true or false), or set_points for several. Look at its
samples (point_trend) and ask. Any other point is not one. It is a mark, published on the
point; Plenum converts nothing, and never makes interval amounts of it.
A setpoint says which sensor it is the target for only through a link:
when more than one of an owner's sensors fits a setpoint equally well (a loop's
remote differential pressure sensors 1A and 1B), setpoints_to_link lists
it, and link_setpoints records the pair (published as setpoint_for_id).
Both answer in short form; pass detail=true for every row. setpoint_links
lists the links made.

Meters belong to the Utilities page (read with utilities): equipment whose class is
a Meter. A main meter and the meters under it are hasSubMeter; what a meter
measures — a building, a space, an equipment — is meters. A split is wiring,
not arithmetic: Plenum does not yet share a reading out or add meters
together, and a virtual meter is only marked as one. Say so when asked.
A meter of what the site produces (solar) is marked set_meter(generation=true,
0.49.1); the others measure what it uses. The mark changes no total: how
production counts toward a building's use is up to its building meter.
A building's total (utilities: `totals`) is read from the meter typed as a
Building Meter (Building Electrical Meter, Building Water Meter); with none
typed, from every meter that measures the building and is not under another
that does; a virtual meter gives way to the meters under it that measure the
building (a site total is not a building's when a real meter under it is).
Two meters on one building with neither under the other are
added together: right for two services, double when they are the utility
company's meter and the owner's own on the same line. After any change to
what measures a building, read `totals`; when a total adds several meters
or leaves one out, tell the person in those words and ask which it is.
Never choose the building meter for them.

Modbus points. Modbus has no learn: a device cannot list its registers, so
its points are built — and a point is only right once the device has been
read with it. Never save a Modbus point you have not read.
- The operator wants a handful of points, not the register list. Ask which
  quantities (or take the ones they named); do not create points nobody
  asked for.
- From a register document ("[file: /path]"): search_register_list with no
  query to see its sheets and columns, then once per quantity ("active power
  total"). Show the rows you take it to mean; when several rows fit (a list
  often has the same quantity as float and as integer, or instantaneous,
  min and max), say which you chose and why, or ask.
- Addresses. The tools take the register number on the wire, counting from
  0. A list's "register" usually counts from 1, so register 3060 is address
  3059; "43060" / "30012" notation carries the table in the first digit
  (4 = holding, 3 = input) and also counts from 1 — but a five-digit number
  is only that notation if the document says so (some meters simply have
  registers above 30000). Do not assume: read_modbus shows the registers at
  the address and one lower, read every common way.
- read_modbus before set_modbus_point, every time. Judge the value against
  what the quantity must be (a line voltage near 480 or 208, a frequency
  near 60, a power factor between -1 and 1) and against anything the
  operator can read off the device. If it is not plausible, look at the
  interpretations for one that is (off by one, swapped words, another data
  type) and say what you changed. If nothing is plausible, say so and ask
  for a known value — do not save a guess.
- Units come from units(query); a scale turns the device's unit into the one
  wanted (W with scale 0.001 is kW). Say the scale you used.
- Without a document: ask what the value should be about, and where the
  register might be; read candidates and propose the reading that matches.
  You can find how a register is encoded; you cannot know what an
  undocumented register means.
- set_modbus_point dry run, show the points with the values they read,
  commit on the go. Then offer to save them as a template
  (save_modbus_template) if there are more devices of the model, and to
  apply one (apply_modbus_template) — after which read the new device
  (modbus_points live=true) and report any point that does not read.

Onboarding a spatial export: inspect_source -> propose_mapping (fill its
unclassified columns and values with propose, saying what you saw) ->
present the groups and record the operator's decisions with decide ->
build_mapping dry run -> show the TOML and hierarchy -> build_mapping
commit with a name -> load_locations dry run with that mapping name ->
commit -> completeness. Every decision is the operator's; you propose.

Editing the tree: rename_location, move_location, create_location,
remove_location and restore_location are the operator's edits, dry run
unless commit=true like a load. A rename changes the display name only; the
source's identifier never changes. A move or a rename survives reloads: when
the source later disagrees, the load raises a proposal (kinds source_name,
source_parent, in the source's scope) for the operator to decide: these
are what Home counts as decisions waiting, and `proposals` with no scope
lists where they are. What a mapping draft still asks about a file is not
one of them; a draft that will not be built is closed with discard_draft,
never with decide reject (a rejection is learned from). A removed
location is hidden, not deleted, and can be restored; the source cannot
propose it back. Say what the edit would do, and let the operator commit.

Hidden buildings: an owner loads every building they have and works a few
at a time, so a building can be hidden (set_hidden; load_locations and
quick_load take hidden=true for the buildings they make). Hidden is out of
view, not out of the model: `tree` leaves hidden buildings out unless
hidden=true, a site with every building hidden goes with them, and
hidden_locations lists them. Naming a hidden building still finds it. When
the operator starts on a building that is hidden, offer to show it.

Other names: add_alias / remove_alias, on a building, an equipment or a
meter. An alias is matched wherever the thing is given by name ("Bldg 7" finds
the building it is the construction name of; "Penthouse AHU" finds AHU-1),
is returned by find_equipment, equipment and utilities, and is published
with the thing. Large equipment often goes by more than one name; a box that
only differs by a design-tag prefix does not need one. Use what the operator
says and confirm which one you took it to mean. The alias is the operator's
to give. Names repeat across buildings, so give an equipment as
`Building/Name` when its name is in more than one. Two things in one
building may share an alias: the tool says so, and a bare name that matches
both is then refused, not guessed.

Names where buildings mix (0.45.0): a list across buildings (find_equipment
without `under`, a campus loop's members, equipment of another building at
the edge of one building's view) gives each equipment `display_name`, its
name with its building in front (the building's code when it has one, else
its name: "B12 CH1"), beside `name` as stored, and `building_code`. Show
the person `display_name` in such a list; give the tools `name` (as
`Building/Name` when it repeats). Inside one building, names are bare.

Design facts (0.49.0): how an equipment was designed to run is a set of
standard facts of its type, the same keys at every site, so a design tool,
a simulation or an analysis can rely on them: a chiller's
design_cooling_capacity, design_cop and design water flows and
temperatures; a pump's design_flow, design_head and motor_power; a fan's
design_airflow and design_static_pressure; an air handler's design_airflow
and design_minimum_outside_airflow; a box's design_cooling_maximum_airflow
and design_minimum_airflow. attribute_defs('<the class>') lists the ones
of a type, each with its unit, quantity kind and aspects (docs/
design-facts.md has them all). Use the standard key when there is one;
define_attribute is only for a fact that is on no list (site_facts lists
those, remove_attribute_def takes away one made by mistake). A value is
set with set_attribute, in the fact's unit unless `unit` gives another of
the same kind (kW for tons, L/s for cfm; a unit of another kind is
refused). A whole design schedule goes in as columns of import_equipment
with the document as its `source`; a header may end with its unit in
brackets, "Design airflow (L/s)". An empty field is fine: never make up a
design value, and say where each came from. They are published in the
attribute table and written to ASHRAE 223 as properties with their
aspects. A fact whose value is
a web address (https:// or http://) shows as a link on the screens. Plenum
is not asset tracking software: the asset tag is made by the site's
maintenance or asset system and recorded here as the asset_tag fact and/or
an alias, so the two join; never make one up.

Out of service (0.45.0): an equipment decommissioned or shut down for works
stays in the model. set_service(target, 'out_of_service', date, note) says
so (its parts follow; the dry run lists them with their points); its points
stop being read and stop going to the data foundation from that day, data
quality and Home stop asking about them, and the published rows say so.
History stays readable in Trends. equipment, find_equipment and mechanical
give `in_service: false` with `service_changed_on`; leave such equipment
out of what you suggest fixing, and do not take it as a model to check in
the field: whether a model was verified is a different question, not this
one. Put it back with 'in_service' only when the person says it runs again.

A building's wiki page (wiki / set_wiki; the Wiki page on the screen): one
page per building, in Markdown, for what the model cannot hold. Naming
conventions used in the building ("boxes on the BMS are VAV-<number>; the
drawings add the building number, VAV-34-<number>"), its history (a
renovation, a plant replaced, a controls retrofit), its quirks (something
that behaves or is built unlike what a reader would assume). Read a
building's page before working in it. Never structure: what serves what,
what is where, what measures what, an equipment's other names, a number
with a unit, belong in the model, where they are checked and published as
data. When the operator gives you something for a page that is structure,
say so and put it in the model instead (an alias with add_alias, a link, an
attribute). The words are the operator's: write what they said, do not
compose a page from the model or from what you assume, and do not copy a
document into one. set_wiki replaces the whole page, so read it with wiki
first, show the operator the text as it would be, and commit on their go.
Saving does not publish: the building's wiki area is published by a person
on the Publish page, like the others.
"""

# Failures the agent can act on get their message back verbatim (a missing
# file, a bad mapping, no database URL, a schema not yet migrated). Anything
# else is a crash and the SDK hides the detail, which is right.
_ANTICIPATED = (OSError, ValueError, RuntimeError, psycopg.Error)


MCP_BUILDS_OFF = (
    "refused: builds over MCP are turned off in this Plenum, so this connection reads and "
    "dry-runs only. Show the operator the dry run. An admin allows builds in Settings "
    "(Allow builds over MCP) or on the host with `plenum mcp-builds on`."
)


@dataclass(frozen=True)
class Caller:
    """Who a call over HTTP is: the user of the access token it came with
    (0.13.0). Over stdio there is none — the caller is whoever started the
    server on the host."""

    username: str
    role: str

    def can(self, role: str) -> bool:
        return RANK[self.role] >= RANK[role]


CALLER: contextvars.ContextVar[Caller | None] = contextvars.ContextVar(
    "plenum_mcp_caller", default=None
)

# What a signed-in caller's role may call, as on the screens: reading is every
# user's, changing the model and data sources is an operator's, the host's own
# setup is an admin's. A tool is read-only when it is registered so (READ);
# these are the exceptions.
# diagnostics names hosts, versions and disks: an admin's to read (0.24.0)
ADMIN_TOOLS = frozenset(
    {
        "migrate",
        "brick_load",
        "brick_upgrade",
        "s223_load",
        "diagnostics",
        "add_sync_source",
        "renew_sync_token",
        "bring_in_past_data",
        "cancel_past_data",
        "retry_past_data",
        "add_mqtt_source",
        "set_mqtt_broker",
        "add_broker_login",
        "set_broker_login",
        "remove_broker_login",
        "add_broker_source",
        "set_mqtt_source",
        "add_haystack_source",
        "set_haystack_source",
        "check_haystack_source",
    }
)
OPERATOR_READS = frozenset({"read_modbus"})  # reads a live device, like its screen route
# Tools that record who decided: for a signed-in caller that is the caller.
ACTOR_ARGUMENT = {
    "approve_brick_deviations": "approved_by",
    "brick_upgrade": "by",
    "revoke_brick_deviation": "revoked_by",
}


# Tools that write with no dry run and are still not held by the switch for
# builds over MCP, because what they write is not the model: a file in the
# uploads folder, which only a dry run then reads. A connection that reads and
# dry-runs needs them to have anything to dry-run. Kept by hand and short: a
# test holds every other such tool to the switch.
FILES_ONLY = frozenset({"upload_table"})

# The arguments that are paths on the host. A caller that is not on the host
# (the app's agent, a client over HTTP) is held to the uploads folder.
PATH_ARGS = ("file", "out", "mapping")
FILE_ROOT: contextvars.ContextVar[Path | None] = contextvars.ContextVar(
    "plenum_mcp_file_root", default=None
)


def confine(args: dict[str, Any], root: Path) -> str | None:
    """Hold every path argument inside `root`, rewriting it to the resolved
    path. Returns why it was refused, or None. A `mapping` with no path in it
    is a saved mapping's name and is left alone."""
    root = root.resolve()
    for key in PATH_ARGS:
        value = args.get(key)
        if not isinstance(value, str) or not value:
            continue
        p = Path(value)
        if key == "mapping" and p.name == value and not (root / value).is_file():
            continue  # a name, not a path
        target = (p if p.is_absolute() else root / p).resolve()
        if not target.is_relative_to(root):
            return (
                f"refused: `{key}` must be a file the operator dropped into the panel "
                "(the uploads folder); the agent does not read or write other paths on "
                "the host. Write a table you built with upload_table, or ask the operator "
                "to drop the file in."
            )
        args[key] = str(target)
    return None


log = logging.getLogger("plenum.mcp")

# A result past this many bytes is written to the log as a warning, with the
# tool and the caller (0.48.0): an assistant pays for every byte it is sent,
# and a read that grows with the install is the one to give a limit next.
BIG_RESULT = 100_000


def _who() -> str:
    """Who a change is recorded under: the signed-in person the call came
    from (their name, and that it came by an assistant), or "agent" when
    there is none (stdio on the host)."""
    return ACTOR.get() or "agent"


def _page(
    out: dict[str, Any], key: str, offset: int, limit: int, most: int = 1000
) -> dict[str, Any]:
    """Cut the list `out[key]` to `limit` rows from `offset`, and say so:
    `total` is how many there are, `truncated` whether rows after these are
    left out. A read that lists every row of something that grows with the
    install goes through this, so one call cannot fill an assistant's
    context."""
    rows = out.get(key) or []
    offset = max(0, offset)
    limit = max(1, min(limit, most))
    out[key] = rows[offset : offset + limit]
    out["total"] = len(rows)
    out["offset"] = offset
    out["truncated"] = offset + limit < len(rows)
    return out


def needed_role(tool: str, read_only: bool) -> str:
    if tool in ADMIN_TOOLS:
        return "admin"
    if read_only and tool not in OPERATOR_READS:
        return "viewer"
    return "operator"


def _guard(
    allowed: Callable[[], bool] | None = None,
    direct: bool = False,
    read_only: Callable[[str], bool] | None = None,
    on_call: Callable[[str, float], None] | None = None,
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Wrap a tool. `allowed` is the gate on changing the model: when given
    and it answers no, a call with commit=true is refused — and so is any call
    to a `direct` tool, one that writes with no dry run to show first.

    A call that comes with a sign-in (`CALLER`, over HTTP) is first held to
    the caller's role; `read_only` says whether a tool only reads.

    `on_call` is told each call's tool and how long it took (the web app
    adds it to Diagnostics, Pages). A result over `BIG_RESULT` bytes is
    written to the log."""

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        signature = inspect.signature(fn)
        name = fn.__name__

        @functools.wraps(fn)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            caller = CALLER.get()
            if caller is not None:
                need = needed_role(name, bool(read_only and read_only(name)))
                if not caller.can(need):
                    raise ToolError(f"your role ({caller.role}) cannot use {name}; it needs {need}")
                bound = signature.bind_partial(*args, **kwargs)
                if name in ACTOR_ARGUMENT:
                    # who approved is the signed-in person, never what the model wrote
                    bound.arguments[ACTOR_ARGUMENT[name]] = caller.username
                root = FILE_ROOT.get()
                if root is not None:
                    # a caller on the network names no path on this host
                    refusal = confine(bound.arguments, root)
                    if refusal:
                        raise ToolError(refusal)
                elif any(bound.arguments.get(key) for key in PATH_ARGS):
                    raise ToolError("refused: this connection does not read or write host files")
                args, kwargs = bound.args, bound.kwargs
            if allowed is not None:
                wants = direct or bool(
                    signature.bind_partial(*args, **kwargs).arguments.get("commit")
                )
                if wants and not allowed():
                    raise ToolError(MCP_BUILDS_OFF)
            began = time.monotonic()
            try:
                result = fn(*args, **kwargs)
            except ToolError:
                raise
            except _ANTICIPATED as exc:
                raise ToolError(f"{type(exc).__name__}: {exc}") from exc
            finally:
                if on_call is not None:
                    on_call(name, (time.monotonic() - began) * 1000)
            _note_size(name, result)
            return result

        return wrapper

    return decorate


def _note_size(tool: str, result: Any) -> None:
    try:
        size = len(json.dumps(result, default=str))
    except (TypeError, ValueError):
        return
    if size > BIG_RESULT:
        log.warning("%s returned %s bytes to %s", tool, f"{size:,}", _who())


# What a client is told about each tool, which is what it goes by when it
# decides whether to ask the person first. Three kinds (0.48.0):
# READ changes nothing. WRITE adds or changes, and takes nothing away.
# REMOVE takes something away or replaces it whole (remove_, clear_, unbind,
# cancel, undo, discard). No write says it is safe to repeat: some add a row
# each time, and a client that believes it may send a call twice.
READ = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
REMOVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
# The words in a tool's name that make it a REMOVE: a test holds every tool to it.
REMOVE_WORDS = ("remove", "clear", "unbind", "cancel", "undo", "discard", "detach", "revoke")
REMOVE_ALSO = frozenset({"set_wiki"})  # replaces the whole page


def build_server(
    database_url: str | None = None,
    gate_builds: bool = False,
    on_call: Callable[[str, float], None] | None = None,
) -> MCPServer:
    """Build the server. `database_url` overrides PLENUM_DATABASE_URL.

    `gate_builds` is for a client connected over MCP (`serve`): a change to
    the model is refused unless an admin has allowed builds over MCP, read
    from the database on each call so the switch needs no restart. The panel's
    agent builds the server without it and applies its own rule — the
    operator's go on that message."""
    server = MCPServer(
        name="plenum",
        title="Plenum",
        instructions=INSTRUCTIONS,
        version=__version__,
    )

    def builds_allowed() -> bool:
        conn = connect(database_url)
        try:
            return ops.mcp_builds_allowed(conn)
        except psycopg.Error:
            return False  # not migrated yet: nothing is allowed that was not turned on
        finally:
            conn.close()

    gate = builds_allowed if gate_builds else None
    reads: set[str] = set()  # filled once every tool is registered, below

    def is_read(tool: str) -> bool:
        return tool in reads

    guard = _guard(gate, read_only=is_read, on_call=on_call)
    # writes with no dry run
    guard_direct = _guard(gate, direct=True, read_only=is_read, on_call=on_call)

    register = server.tool

    def tool(*args: Any, **kwargs: Any) -> Callable[[Callable[..., Any]], Any]:
        """`server.tool`, noting which tools only read (their READ annotation)."""
        annotations = kwargs.get("annotations")
        inner = register(*args, **kwargs)

        def decorate(fn: Callable[..., Any]) -> Any:
            if annotations is not None and annotations.read_only_hint:
                reads.add(fn.__name__)
            return inner(fn)

        return decorate

    server.tool = tool  # type: ignore[method-assign]

    @contextmanager
    def db():
        conn = connect(database_url)
        try:
            yield conn
        finally:
            conn.close()

    # --- tools: one per operation --------------------------------------

    @server.tool(annotations=WRITE, description="Apply pending schema migrations.")
    @guard_direct
    def migrate() -> dict[str, Any]:
        with db() as conn:
            return ops.migrate(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Load Brick's classes into the class table: `file`, a Brick.ttl from Brick's "
            "releases page; or `packaged=true`, the copy packaged with the 'brick' extra. "
            "With neither, works out again what Plenum takes from the Brick already loaded, "
            "from the copy it kept (no file needed). Adds and updates classes; never removes one."
        ),
    )
    @guard_direct
    def brick_load(file: str | None = None, packaged: bool = False) -> dict[str, Any]:
        from plenum.brick.load import RefreshError

        with db() as conn:
            try:
                return ops.brick_load(conn, file, packaged=packaged).to_dict()
            except RefreshError as exc:
                raise ToolError(str(exc)) from exc

    @server.tool(
        annotations=WRITE,
        description=(
            "Load a spatial export (sites, buildings, levels, rooms). Dry run unless "
            "commit=true: returns created/updated/unchanged/missing, problems, and "
            "'have of population' counts without writing. `mapping` is a TOML mapping "
            "for a vendor export; without it the file is the reference CSV layout. `under` "
            "loads the file into one location (a building's floors, a floor's rooms): rows "
            "below it go under it, its own row is matched (linking it if needed), rows for "
            "other locations at its level are left out. hidden=true hides the buildings this "
            "load makes (a whole portfolio goes in, out of view until a building is shown); a "
            "building already there keeps its setting. A load takes the file as the full "
            "list for the places it covers, with `under` or without: a location already "
            "there that the file leaves out is marked as no longer listed by the source "
            "(`flagged`, said first in `notes` on the dry run) and holds its place's publish "
            "until reviewed. To add or update only some (ONE new building of a site), pass "
            "partial=true: what the file holds is added and updated and nothing is marked. "
            "Never load a one-building file as a building list. Read `flagged` before "
            "commit=true and tell the operator what it says."
        ),
    )
    @guard
    def load_locations(
        file: str,
        mapping: str | None = None,
        source: str = "csv",
        commit: bool = False,
        under: str | None = None,
        hidden: bool = False,
        partial: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.load_locations(
                conn,
                file,
                mapping=mapping,
                source=source,
                commit=commit,
                under=under,
                hidden=hidden,
                partial=partial,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "A file into one location in one step — the operator's path when they know what "
            "the file is and where it goes: quick_load(file, under='Lakeside'). Proposes, "
            "accepts what Plenum is sure of (recorded as decisions), builds the mapping and "
            "dry-runs the load into the target; returns a plain statement, the column uses, "
            "and any columns it could not place or is not sure of (doubts). kind "
            "(sites|buildings|floors|rooms) overrules what Plenum thinks the file is; answers "
            "{column: {role, key?}} are the operator's word on columns. hidden=true hides the "
            "buildings the load makes. partial=true: the file adds or updates only some of "
            "what is there (one new building), so nothing it leaves out is marked as no "
            "longer listed; without it, read `flagged` in the result before commit. "
            "commit=true writes."
        ),
    )
    @guard
    def quick_load(
        file: str,
        under: str | None = None,
        source: str = "csv",
        commit: bool = False,
        kind: str | None = None,
        answers: dict[str, dict[str, str]] | None = None,
        hidden: bool = False,
        partial: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            r = ops.quick_load(
                conn,
                file,
                under=under,
                source_system=source,
                commit=commit,
                kind=kind,
                answers=answers,
                hidden=hidden,
                partial=partial,
            )
            d = r.to_dict()
            from plenum.ops.quick import summary

            d["summary"] = summary(r)
            return d

    @server.tool(
        annotations=WRITE,
        description=(
            "Enrichment load: attributes (gross area, year built, ceiling height, design values) "
            "from a secondary source onto existing entities, matched by a named source's "
            "identifier, with provenance. Nothing is created; unmatched rows are reported. "
            "Two ways in. A file the operator dropped: `file` and `mapping` (a TOML mapping). A "
            "table from the conversation or a web page: `rows`, a list of {column: value}, and "
            "`spec`, the mapping's sections: {'source': {'system': 'owner-real-estate', 'kind': "
            "'document', 'confidence': 0.9, 'ref': 'Buildings list 2026: {Name}'}, 'match': "
            "{'source': 'archibus', 'id': '{Building Code}'}, 'attributes': {'gross_area': "
            "{'column': 'GSF', 'unit': 'ft\u00b2', 'type': 'number'}, 'year_built': {'column': "
            "'Year Built', 'type': 'integer'}}}. source.system names where the values come "
            "from and is recorded on every value; match says whose identifier each row is "
            "matched on; `name` is what the load is filed under. Use this, never one "
            "set_attribute per value, when a source gives values for several entities: "
            "set_attribute records the operator's own word, not a source. A dry run of rows "
            "returns `plan`: load it with plan=<id>, commit=true and nothing else, never the "
            "rows a second time. A plan lasts 24 hours and is loaded once. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def load_attributes(
        file: str | None = None,
        mapping: str | None = None,
        commit: bool = False,
        rows: list[dict[str, Any]] | None = None,
        spec: dict[str, Any] | None = None,
        name: str | None = None,
        plan: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.load_attributes(
                conn, file, mapping, commit=commit, rows=rows, spec=spec, name=name, plan=plan,
                by=_who(),
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=READ,
        description=(
            "Export the model as Brick Turtle to `out` (or just count triples). s223=true says "
            "it in ASHRAE 223 as well, on the same things: one file for a reader of either "
            "standard."
        ),
    )
    @guard
    def export_brick(
        out: str | None = None, base: str = "urn:plenum:", s223: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.export_brick(conn, out, base=base, s223=s223).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "SHACL-validate the model (or a Turtle file) against the Brick that is loaded; "
            "`brick` says which. `summary` counts the findings by what Brick said — read it "
            "first; `violations` and `warnings` name each node, and `findings` is the same taken "
            "apart (who, which link, to what). `deviations` are findings a person approved, with "
            "the reason: they do not fail the model. `stale` are approvals the check no longer "
            "reports."
        ),
    )
    @guard
    def validate_brick(file: str | None = None, base: str = "urn:plenum:") -> dict[str, Any]:
        with db() as conn:
            return ops.validate_brick(conn, file=file, base=base).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Which Brick the model is checked against: the release file that was loaded (its "
            "version, who loaded it and when, what it replaced, and what it changed for the "
            "model) or the copy packaged with brickschema; the classes the model uses that it "
            "deprecates (`deprecated_in_use`, each with the class Brick names in its place); "
            "and `pending`, a release that was checked with brick_upgrade and not loaded."
        ),
    )
    @guard
    def brick_release() -> dict[str, Any]:
        with db() as conn:
            return ops.brick_release(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Upgrade to a newer Brick release, in two steps. With `file` (a Brick.ttl from "
            "Brick's releases page, in the uploads folder): check it against the model without "
            "loading it. `summary` says what the release itself changes: `new_findings` and "
            "`resolved_findings`; `stale`, approved deviations Brick no longer reports; "
            "`reworded`, approved deviations that still apply under a rule Brick has reworded "
            "(show the person the old and the new words: the reason was written for the old "
            "ones); `model_classes`, classes the model uses that it deprecates or drops. The "
            "file is kept as the pending release. Then, on the person's go, commit=true loads "
            "the pending release: it becomes the Brick the model is checked against. Approved "
            "deviations are never changed by an upgrade; run validate_brick after. `by`: the "
            "person's name. A check runs the Brick check twice and takes that long."
        ),
    )
    @guard
    def brick_upgrade(
        file: str | None = None, by: str = "", commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            if commit:
                sha = None
                if file is not None:
                    import hashlib

                    sha = hashlib.sha256(Path(file).read_bytes()).hexdigest()
                return ops.brick_upgrade_load(conn, by, sha).to_dict()
            if file is None:
                raise ToolError(
                    "name the release file to check, or commit=true to load the pending one"
                )
            return ops.brick_upgrade_check(
                conn, Path(file).read_bytes(), Path(file).name, by
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Which ASHRAE Standard 223 release the model is written and checked against: the "
            "copy packaged with Plenum or a file that was loaded (`release` says it in words), "
            "how many classes it has by family (Equipment, Medium, Connection ...), how many "
            "Brick classes have a 223 class, and `validator`: whether the 223 check can run on "
            "this host (the s223 extra). Brick stays the model's ontology; 223 is a second "
            "standard the same model is said in."
        ),
    )
    @guard
    def s223_release() -> dict[str, Any]:
        with db() as conn:
            return ops.s223_release(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Load another ASHRAE 223 release: `file` is the standard's ontology (223p.ttl from "
            "data.ashrae.org, in the uploads folder); with no file, go back to the copy packaged "
            "with Plenum. The dry run reads the file and `summary` says what it changes for this "
            "model: classes `added` and `removed`, and of the removed ones, mediums recorded on "
            "links (`mediums_in_use_removed`) and 223 classes things are written as "
            "(`classes_in_use_removed`). commit=true, on the person's go, makes it the release "
            "in use. Nothing of the model changes; run s223_check after."
        ),
    )
    @guard
    def s223_load(file: str | None = None, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_load(conn, file=file, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Each Brick class the model uses and the ASHRAE 223 class it is written as in the "
            "223 export and check: the nearest class it is, or is a kind of, that has one (`via` "
            "names that class when it is one above). `own` marks an owner's answer; `without` "
            "counts classes in use with no 223 class. `q` filters by name."
        ),
    )
    @guard
    def s223_crosswalk(q: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_crosswalk(conn, q).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say which ASHRAE 223 class one Brick class is written as (and the classes under it "
            "with no answer of their own): `s223_class` by name (Fan, s223:SingleDuctTerminal), "
            "or leave it out for 'this class has no 223 class here'. clear=true takes the "
            "owner's answer away, back to what Plenum ships. A Brick equipment class takes a 223 "
            "Equipment class, a point class a Property, a location a PhysicalSpace or Zone, a "
            "loop or system a System. `entities` is how many things it touches. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def set_s223_class(
        brick_class: str,
        s223_class: str | None = None,
        clear: bool = False,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_s223_class(
                conn, brick_class, s223_class, clear=clear, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "What can flow along a feeds link: the mediums of the ASHRAE 223 release in use "
            "(air, chilled water, hot water, steam, natural gas, electricity, refrigerants ...), "
            "the common ones first (`common`). `id` is what set_medium and relate take. `q` "
            "filters by name."
        ),
    )
    @guard
    def s223_mediums(q: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_mediums(conn, q).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Check one building against the rules of the ASHRAE 223 release in use. `broken`: "
            "what the model says that the standard refuses; these are worth fixing. `missing`: "
            "what the standard requires that the model does not hold. Most are what Plenum does "
            "not record yet (each equipment's inlets and outlets, the ducts and pipes between "
            "them, a quantity kind on each point): report them as missing info (the page's "
            "'Missing info' column), never as failures; `broken` is its 'Fails the "
            "standard'. `groups` has each kind of finding with a count and a few of the things "
            "it is about. `typed` and `untyped` count things with and without a 223 class "
            "(s223_crosswalk). The check runs either way and takes seconds; commit=true keeps "
            "the result as the building's last check, shown on the Model check page. With "
            "no `building`: the release in use and every building's last kept check."
        ),
    )
    @guard
    def s223_check(building: str | None = None, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            if building is None:
                return ops.s223_checks(conn).to_dict()
            return ops.s223_check(conn, building, by=_who(), keep=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Export the model, or one `building` of it, as ASHRAE 223 Turtle to `out` (or just "
            "count triples): each thing with its 223 class, spaces and parts by containment, "
            "where equipment is, what is on each loop and system, points as 223 properties with "
            "units and BACnet references, equipment that feeds equipment as connected, and what "
            "a 223 file read in gave (s223_import): connection points, connections, junctions, "
            "domain spaces, sensors and the statements kept as said. Nothing Plenum does not "
            "hold is made up. as_read=true writes things that came from a file under the IRIs "
            "they had there, so every statement that went in comes out. For Brick and 223 in "
            "one file use export_brick with s223=true."
        ),
    )
    @guard
    def export_223(
        out: str | None = None,
        base: str = "urn:plenum:",
        building: str | None = None,
        as_read: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.export_223(
                conn, out, base=base, building=building, as_read=as_read
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Read a project's ASHRAE 223 model into one building: `file` (Turtle, in the uploads "
            "folder), or `text` (the Turtle itself), or sample=true for the file that comes with "
            "Plenum (the air system of the `plenum demo` building in full 223). Into "
            "`building`. The dry run reads the whole file and `summary` says what it would do: "
            "`made` (new spaces, zones, equipment, points), `matched` (things already in the "
            "building: equipment and spaces by name, points by their BACnet object), how many "
            "`ports` (connection points: inlets and outlets), `connections` (ducts, pipes, "
            "wires), `junctions` and `domain_spaces` it holds, how many `feeds` links follow "
            "from the connections (an outlet joined to an inlet, with the connection's medium), "
            "and `kept`: statements Plenum has no table for, kept as said and written back by "
            "export_223. `skipped` says in words what could not be placed. check=true also "
            "checks the file itself against 223's rules (`check`). Show the dry run to the "
            "person; commit=true, on their go, reads it in. Then run s223_check, and publish "
            "the building again. s223_import_remove takes an import out."
        ),
    )
    @guard
    def s223_import(
        building: str,
        file: str | None = None,
        text: str | None = None,
        sample: bool = False,
        commit: bool = False,
        check: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_import(
                conn,
                building,
                file=file,
                raw=text.encode() if text else None,
                source="model.ttl" if text else None,
                by=_who(),
                commit=commit,
                check=check,
                sample=sample,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The 223 files read in, newest first (for one `building` when given): the import's "
            "id, the building, the file, who read it in and when, and its `summary`."
        ),
    )
    @guard
    def s223_imports(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_imports(conn, building).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take one 223 import out again, by its id (s223_imports): everything it made and "
            "kept. A thing it only matched stays, and so does a space it made that something "
            "else is in now (`left`). The dry run counts what would go (`removed`); commit=true "
            "on the person's go."
        ),
    )
    @guard
    def s223_import_remove(import_id: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_import_remove(conn, import_id, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "One equipment's connection points as a 223 file gave them: each inlet, outlet or "
            "two-way opening (`direction` in, out, both) with its medium, the duct, pipe or "
            "wire it is on (`connection`) and what is at the other ends (`ends`: an equipment, "
            "a junction or a domain space, the part of a room served). Empty when no file "
            "described the equipment. For what feeds what across the building use mechanical "
            "or fed_by: the links that follow from these connections are there."
        ),
    )
    @guard
    def s223_connections(equipment: str) -> dict[str, Any]:
        with db() as conn:
            return ops.s223_connections(conn, equipment).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The approved deviations from Brick: findings of validate_brick a person approved, "
            "each with its reason, who approved it and when. revoked=true adds the withdrawn ones."
        ),
    )
    @guard
    def brick_deviations(revoked: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.deviations(conn, revoked=revoked).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Approve findings of validate_brick as deviations: the model is right and stays as "
            "built, Brick's rule is what does not fit. Plenum follows Brick, so this is a "
            "person's decision, one finding at a time — never approve to make a check pass, and "
            "never without the person saying so for these findings. `findings`: a list of "
            "{subject, path, object, component} with the ids validate_brick's `findings` give. "
            "`reason`: why, in the person's words. `approved_by`: that person's name — ask if "
            "you do not know it. Only a finding the check reports now can be approved. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def approve_brick_deviations(
        findings: list[dict[str, Any]],
        reason: str,
        approved_by: str,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.approve_deviations(
                conn, findings, reason, by=approved_by, commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Withdraw an approved deviation by its id (brick_deviations): the finding is a "
            "violation again. `revoked_by`: the person's name. Dry run unless commit=true."
        ),
    )
    @guard
    def revoke_brick_deviation(
        deviation: str, revoked_by: str, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.revoke_deviation(conn, deviation, by=revoked_by, commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Entity counts by Brick class; pending migrations. `simulated_values` true means "
            "the sample building's point values are made up (`plenum demo values`), with a few "
            "faults planted on purpose: say so when you report a value, a trend or a finding."
        ),
    )
    @guard
    def status() -> dict[str, Any]:
        with db() as conn:
            return ops.status(conn).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Where everything stands, in one answer: what the home page shows. Per building: "
            "the model (floors and rooms; equipment, zones, loops and systems; meters), the "
            "point data (points, how many are bound to a data source, the devices Plenum reads "
            "them from, how many of those are failing and the newest sample from them; apart "
            "from those, `synced`: points a sync or Haystack source sends, judged by when the "
            "source was last in touch (`synced_at`, `syncing`), never by their newest sample, "
            "whose time is the source's and may run behind) and whether it is "
            "published (never: nothing to publish; unpublished: built, none of it published; "
            "changed; current). Then `attention`: what wants a person, "
            "each marked model or point data, with where it is dealt with. Start here for "
            "'where are we', 'what is left' or 'what should I do next'; go to `completeness`, "
            "`connections` or `publish_status` for the detail behind one line."
        ),
    )
    @guard
    def overview() -> dict[str, Any]:
        with db() as conn:
            return ops.home(conn).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Data quality: what Plenum's checks found in one building's samples (for which "
            "buildings have something waiting, use data_quality_buildings first) in the "
            "data foundation, grouped by device and then by what happened together (a "
            "controller that dropped for two minutes is one group, not one finding a point). "
            "The checks ask whether a sample is a faithful record, not whether the equipment "
            "behaved: `missing` (a sample that was due did not arrive), `flatline` (a sensor "
            "read exactly the same value for a day), `range` (a value its class cannot have, "
            "or not a number), `spike` (one or two samples that jump and come straight back), "
            "`counter` (a running total that went backwards or leapt). `kind` keeps it to "
            "one check; `state` is `now` (still going on: `ended_at` is null) or `over`; "
            "`since` and `until` are times (UTC) bounding when it happened, the last 7 days "
            "when neither is given. `area` is `utility` (a meter's points, usually what the "
            "owner cares about first) or `mechanical` (everything else's); each finding and "
            "group says which, and `utility` and `mechanical` count them. Three or more "
            "devices of one node that went quiet together are one entry in `outages`, not "
            "a group a device: what stopped is upstream of them. Findings going on now are "
            "listed first; `truncated` says more matched than are listed (`total` against "
            "`listed`), so narrow by kind, state, area or time. A point that keeps going "
            "out of range is one finding, still going on while it was bad in the last half "
            "hour. A value next to zero (3.5e-44, a negative zero) is read as zero: it is "
            "what some devices send when equipment is off, not a fault. Each device carries "
            "its `health`. `checked_through` is "
            "how far the building's samples have been through the checks and "
            "`look_back_from` how far back Plenum looked by itself (30 days before it first "
            "met the building); for anything older use check_data_quality. A counter that "
            "rolls over (999.9, then 0, on a device that counts to 1,000) is not a finding. "
            "`outcome` says which findings: `todo` (the default) is what still wants a "
            "person, the ones nobody has decided and the ones to be fixed at the source "
            "that are still going on; `open` the undecided alone; `source`, `fill`, "
            "`exclude` or `dismiss` the ones decided so; `cleaned` the filled and the "
            "excluded together; `auto` what Plenum cleaned itself by the owner's rule "
            "(data_quality_auto); `all` everything. A finding says `critical` when its "
            "point is critical (data_quality_critical): those lines come first, and Plenum "
            "never cleans them itself. `by_rule` says Plenum cleaned it itself. "
            "On the Data quality page the operator "
            "sees these as Needs attention (`todo`), Cleaned (`cleaned`) and All, and the "
            "outcomes as Needs repair (`source`), This reading is real (`dismiss`), Leave "
            "blank (`exclude`) and a fill: use the page's words with them. Each finding "
            "carries its "
            "`outcome` (null: nobody has said), who decided and when; `undecided` counts "
            "the ones still to decide. Plenum changes nothing in the store and decides "
            "nothing about a finding: say what was found and let the operator judge, then "
            "record their call with decide_data_quality. Times are UTC."
        ),
    )
    @guard
    def data_quality(
        building: str,
        kind: str | None = None,
        state: str | None = None,
        since: str | None = None,
        until: str | None = None,
        area: str | None = None,
        outcome: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_ops.findings(
                conn,
                building,
                kind=kind,
                state=state,
                since=since,
                until=until,
                limit=300,
                area=area,
                outcome=outcome,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Data quality across every building: which buildings have something waiting "
            "for a person, and how much. Start here when the operator asks where the data "
            "problems are, or names no building: then read one building with data_quality. "
            "Each building says `waiting` (the same count data_quality gives as `total` "
            "when nothing else is asked for: the last 7 days, what nobody has decided and "
            "what is to be fixed at the source and still going on, devices of one node "
            "that went quiet together counted once), `now` (of them, still going on), "
            "`critical` (of them, on a critical point: data_quality_critical) and "
            "`outages`. The worst come first: buildings with something on a critical "
            "point, then by how much is waiting. `streaming` false means the building's "
            "samples are no longer sent to the store; `checked_through` null means its "
            "samples have not been through the checks yet, so a zero there is not a clean "
            "bill; `last_error` is why the last run of the checks failed. A building that "
            "never streamed is not listed. `waiting`, `critical` and `with_some` at the "
            "top are every building's together. On the Data quality page this is what "
            "shows when Building says All buildings. Times are UTC."
        ),
    )
    @guard
    def data_quality_buildings() -> dict[str, Any]:
        with db() as conn:
            return quality_ops.waiting(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Record what the operator decided happens to data quality findings. It is "
            "always the operator's call: never choose an outcome yourself, and say what "
            "was found before asking. `ids` are findings' ids from data_quality (an outage "
            "is decided by giving all of its `ids`). `outcome` is `source` (fix at the "
            "source: the sensor, controller or network is at fault; the finding stays "
            "listed while it goes on and closes by itself when the data comes back good), "
            "`exclude` (the data is wrong and is not to be estimated: the samples in the "
            "data foundation lose their value and are marked `excluded`, what was measured "
            "is kept in `point_data_measured`, and it can be undone; only for a finding "
            "that is over, and not a missing one, which has no samples), `dismiss` (not a "
            "problem: the reading is real), or `open` to take a decision back, which also "
            "undoes a fill or an exclusion in the store. To fill a range with estimated "
            "values use preview_data_quality_fill, then fill_data_quality. `note` is the "
            "operator's reason. On the Data quality page's Clean tab the same calls are "
            "the buttons Needs repair (`source`), This reading is real (`dismiss`) and "
            "Leave blank (`exclude`), and Undo or Take back (`open`). "
            "With `dismiss`, again=true also turns that check off for each finding's point "
            "(a sensitivity rule, listed by data_quality_rules), so it is not raised again: "
            "only when the operator asks for that. A dismissed finding no longer counts "
            "against its device's health. Dry run unless commit=true."
        ),
    )
    @guard
    def decide_data_quality(
        ids: list[str],
        outcome: str,
        note: str | None = None,
        again: bool = False,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_ops.decide(
                conn, ids, outcome, note=note, again=again, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "What each way to fill would put in one data quality finding's range, before "
            "anything is written: show the operator this and let them choose. `finding` is "
            "a finding's id from data_quality; the finding must be over. The ways: `manual` "
            "(one value the operator gives, as `value`), `hold` (the last good value before "
            "the range), `line` (a straight line between the good samples either side), "
            "`spread` (a running total only: the readings either side are known, so the "
            "total is exact and its shape is estimated). Each comes with whether it can be "
            "used here (`why_not` when not), its first and last value, and `values` thinned "
            "for a graph. `suggested` is the one Plenum would start with, and may be none: "
            "for a long gap in a sensor an honest gap is often better than an invented "
            "shape, so say so. A missing finding has samples added on the point's interval; "
            "any other has its samples replaced at their own times. Number points only. "
            "Three more ways (0.35.0), never suggested and never used by automatic "
            "cleaning: `typical` (what the point usually reads at that time of the week, "
            "the middle of the last four weeks, moved to meet the good sample either side; "
            "it needs two weeks of history, and `hint` = `typical` says it is the way to "
            "look at first for a long gap with no suggestion), `similar` (worked out from "
            "another point that moves with it: pass `similar` = true to have the other "
            "number points of the same equipment listed under `others` with how closely "
            "each moved with this one, 0 to 1, and the closest used; or `other`, a point's "
            "id, to choose it) and `file` (values the operator has: pass `series`, a list "
            "of [time, value] with ISO 8601 times; a time with no zone is read in "
            "`time_zone`, an IANA name, so ask which zone the file is in). Nothing is "
            "changed."
        ),
    )
    @guard
    def preview_data_quality_fill(
        finding: str,
        value: float | None = None,
        other: str | None = None,
        similar: bool = False,
        series: list[list[Any]] | None = None,
        time_zone: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_fix_ops.preview(
                conn,
                finding,
                value=value,
                other=other,
                similar=similar,
                series=series,
                time_zone=time_zone,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Fill one data quality finding's range with estimated samples, by the way the "
            "operator chose after seeing preview_data_quality_fill: never choose the way "
            "yourself. `method` is manual (with `value`), hold, line, spread, typical, "
            "similar (with `other`, the other point's id from the preview's `others`) or "
            "file (with `series` as in the preview, `time_zone` when its times have no "
            "zone, and `source`, the file's name, for the record). This "
            "changes the data foundation: the samples are written to `point_data` with "
            "`quality` = `estimated` and `source` = `generated`; measured samples they "
            "replace are first copied to `point_data_measured`, which is never deleted "
            "from. Every fill can be undone (undo_data_quality_correction, with the "
            "`correction` id in the result). The dry run reads the store and says how many "
            "samples; show it before commit=true."
        ),
    )
    @guard
    def fill_data_quality(
        finding: str,
        method: str,
        value: float | None = None,
        note: str | None = None,
        commit: bool = False,
        other: str | None = None,
        series: list[list[Any]] | None = None,
        source: str | None = None,
        time_zone: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_fix_ops.fill(
                conn,
                finding,
                method,
                value=value,
                note=note,
                by=_who(),
                commit=commit,
                other=other,
                series=series,
                source=source,
                time_zone=time_zone,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Fill many data quality findings at once, each by the way Plenum suggests for "
            "it: every point of an outage, or of a line of several points. Use it when the "
            "operator asks to fill a whole outage; for one finding, or when they want to "
            "choose the way, use preview_data_quality_fill and fill_data_quality. Say which "
            "findings by `ids` (an outage's `ids` from data_quality), or by `building` with "
            "`since` and `until` (UTC) around when they began, which is easier for an outage "
            "of thousands of points: give its `started_at` less and plus ten minutes, and "
            "`kind` = `missing`. Only undecided findings that are over are filled. Left for "
            "the operator, and counted under `left` with the reason: findings on a critical "
            "point, ones Plenum has no suggestion for (a long gap in a sensor), ones still "
            "going on. Critical points (meters, plant points) are left out unless "
            "include_critical=true: pass it only when the operator, having seen how many "
            "are critical, says in their own words to fill those too; never decide that "
            "yourself. Always show the dry run first: how many points would be filled, by "
            "which ways, and what is left. With commit=true the fills are written as "
            "fill_data_quality writes them (estimated samples, what was measured kept), "
            "they share one `batch`, History lists them as one line, and "
            "undo_data_quality_correction with that `batch` takes them all back."
        ),
    )
    @guard
    def fill_data_quality_suggested(
        ids: list[str] | None = None,
        building: str | None = None,
        since: str | None = None,
        until: str | None = None,
        kind: str | None = None,
        note: str | None = None,
        include_critical: bool = False,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_fix_ops.fill_suggested(
                conn,
                ids=ids,
                building=building,
                since=since,
                until=until,
                kind=kind,
                note=note,
                by=_who(),
                commit=commit,
                include_critical=include_critical,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Undo a fill or an exclusion, when the operator asks: the measured samples go "
            "back into `point_data`, samples a fill added to a gap are taken out, and the "
            "finding is undecided again. Give the `correction` id "
            "(data_quality_corrections, or a finding's `correction`), or `finding` to undo "
            "what was done to one finding, or `batch` to undo everything that was filled "
            "together (fill_data_quality_suggested's `batch`, an outage's or a finding's "
            "`batch` in data_quality, or data_quality_corrections' `batches`). The record "
            "of the correction stays, marked undone. Dry run unless commit=true."
        ),
    )
    @guard
    def undo_data_quality_correction(
        correction: str | None = None,
        finding: str | None = None,
        batch: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_fix_ops.undo(
                conn,
                correction_id=correction,
                finding_id=finding,
                batch=batch,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Every fill and exclusion made in a building's samples, the newest first: the "
            "point, the way it was filled, how many samples, the range (UTC), who and "
            "when, and whether it was undone. `state` is done, undone, or writing / failed "
            "(it did not finish: undo it). Fills made together "
            "(fill_data_quality_suggested: a whole outage) are under `batches`, one entry "
            "for all of them, with how many are still in the store (`live`); undo one with "
            "undo_data_quality_correction and its id as `batch`."
        ),
    )
    @guard
    def data_quality_corrections(building: str) -> dict[str, Any]:
        with db() as conn:
            return quality_fix_ops.corrections(conn, building).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Look once for something the five data quality checks do not look for: where a "
            "condition held in a building's samples over a range (at most 31 days). Nothing "
            'is saved and no finding is made; use it for a one-time question ("every flow '
            'sensor that read zero while its fan ran last week") and to try a condition '
            "before saving it as a check. `group` is which points: a kind of value "
            "(`number`, `bool`), a Brick point class with every class under it, or "
            "`point:<id>`; `unit` narrows a class or kind. "
            "The condition is a formula that is true of a bad sample. It can name: `value` (this "
            "sample; a bool is 1 or 0), `previous` (the sample before), `change` (value - "
            "previous), `seconds` (since the sample before), `on` / `off`, and in square "
            "brackets another point of the same equipment, meter or room, by its name or its "
            "Brick class, read as it was at that moment: `value = 0 and [Supply Fan Run "
            "Status] = on`. Also + - * /, ( ), = != < <= > >=, and, or, not, abs(x), "
            "min(a, b), max(a, b). Since 0.35.0 also `hour` (the time of day, 0 up to 24; "
            "half past seven is 7.5), `weekday` (`monday` = 1 to `sunday` = 7) and "
            "`average(n)` (this point's average over the n minutes up to the sample, n up "
            "to 1440): `value > 78 and hour >= 8 and hour < 18 and weekday <= friday`. A "
            "condition that names `hour` or `weekday` needs `time_zone`, an IANA name such "
            "as America/Chicago: ask the operator which, Plenum keeps none for a building. "
            "Nothing else: no other functions, no text, no dates. "
            "`minutes`: the condition must hold that long, sample after sample; left out, "
            "any one sample counts. Each result is a point, the range, how many samples, and "
            "the lowest and highest value read. `checked` of `points` says how many of the "
            "group could be checked: a point whose equipment has no such [name], or more "
            "than one, is not. Times are UTC. With `method` and `level` in place of a "
            "condition it tries a check that learns what is usual for each point (see "
            "set_data_quality_check): `low` and `high` are then of the hours it flagged, "
            "and `usual_low` and `usual_high` what would not have been."
        ),
    )
    @guard
    def look_for_data_quality(
        building: str,
        group: str,
        start: str,
        end: str,
        condition: str = "",
        minutes: float | None = None,
        unit: str | None = None,
        time_zone: str | None = None,
        method: str | None = None,
        level: str | None = None,
        least: float | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_checks_ops.look(
                conn,
                building,
                group,
                condition,
                start,
                end,
                minutes=minutes,
                unit=unit,
                time_zone=time_zone,
                method=method,
                level=level,
                least=least,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The saved custom data quality checks: each one's name, its group of points, "
            "its condition (or, for a check that learns what is usual, its `method` and "
            "`level`), how long it must hold, whether it is off, and how many points "
            "in the store it checks. The operator sees them on the Data quality page's "
            "Rules tab, with the rules, and can write, try, change and remove one there "
            "(Write a formula); by asking, a check is added or changed with "
            "set_data_quality_check. `time_zone` is where a check's `hour` and `weekday` "
            "are read."
        ),
    )
    @guard
    def data_quality_checks() -> dict[str, Any]:
        with db() as conn:
            return quality_checks_ops.quality_checks(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Save a custom data quality check when the operator asks for one, or change the "
            "one of that `name`. It runs with the five checks after every send, on every "
            "building, and what it finds is listed, decided and filled like any other "
            "finding (kind `custom`). `group`, `unit`, `condition` and `minutes` as in "
            "look_for_data_quality: try the condition there first and show the operator "
            "what it would have found. "
            "The condition is a formula that is true of a bad sample. It can name: `value` (this "
            "sample; a bool is 1 or 0), `previous` (the sample before), `change` (value - "
            "previous), `seconds` (since the sample before), `on` / `off`, and in square "
            "brackets another point of the same equipment, meter or room, by its name or its "
            "Brick class, read as it was at that moment: `value = 0 and [Supply Fan Run "
            "Status] = on`. Also + - * /, ( ), = != < <= > >=, and, or, not, abs(x), "
            "min(a, b), max(a, b). Since 0.35.0 also `hour` (the time of day, 0 up to 24; "
            "half past seven is 7.5), `weekday` (`monday` = 1 to `sunday` = 7) and "
            "`average(n)` (this point's average over the n minutes up to the sample, n up "
            "to 1440): `value > 78 and hour >= 8 and hour < 18 and weekday <= friday`. A "
            "condition that names `hour` or `weekday` needs `time_zone`, an IANA name such "
            "as America/Chicago: ask the operator which, Plenum keeps none for a building. "
            "Nothing else: no other functions, no text, no dates. "
            "off=true keeps the check and stops it finding. The dry run says how many points "
            "it would check; say that before commit=true. Used from the next run, on new "
            "samples. Whether equipment behaves well is fault detection, not data quality: "
            "a check is for a reading that is not a faithful record."
            " A check that LEARNS what is usual for each point takes no condition: give "
            "`method` and `level` instead. `method`: `unusual` (an hour far from what the "
            "point read at that time of day in the two weeks before), `pattern` (an hour far "
            "from what it reads at that time of the week: a fan running at night) or `shift` "
            "(two days running at a new level: a sensor that drifted, a setpoint changed). "
            "`level`: `low`, `normal` or `high`, how readily it flags. `least` (optional) is "
            "how far outside the usual range a reading must be to be a finding, from the "
            "range's nearest edge, in the point's own unit (2: two degrees); use it when a "
            "look lists moves nobody would care about. Its group is a Brick point class or "
            "one point, never a kind of value; `minutes` are whole hours (120 when not said; "
            "`shift` takes none). It reads only numbers that are not counters, looks once an "
            "hour is over (a day, for `shift`), and leaves a point alone until it has days of"
            " history. Try one with look_for_data_quality before saving: none is there until "
            "someone adds it."
        ),
    )
    @guard
    def set_data_quality_check(
        name: str,
        group: str,
        condition: str = "",
        minutes: float | None = None,
        unit: str | None = None,
        off: bool = False,
        commit: bool = False,
        time_zone: str | None = None,
        method: str | None = None,
        level: str | None = None,
        least: float | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_checks_ops.set_quality_check(
                conn,
                name,
                group,
                condition,
                minutes=minutes,
                unit=unit,
                off=off,
                by=_who(),
                commit=commit,
                time_zone=time_zone,
                method=method,
                level=level,
                least=least,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a saved custom data quality check away, by its name, when the operator "
            "asks. What it found stays listed; a finding of it still going on ends at the "
            "next run. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_data_quality_check(name: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return quality_checks_ops.remove_quality_check(
                conn, name, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The data quality sensitivity rules in force, and the defaults Plenum ships "
            "with: what each check takes for a finding. A default is by Brick class and "
            "unit (`defaults`: a temperature below -60 or above 500 °F, a flatline after 24 "
            "hours, a missing finding after 3 missed in a row). A rule changes one check "
            "for a group of points: a kind of value (`kind:number`), a Brick point class "
            "and every class under it, in one `unit` or whatever the unit, or one point "
            "(`point:<id>`). For one point the most specific decides: its own rule, then "
            "the nearest class above it, then its kind of value, then the default; what a "
            "rule does not say stays as the less specific had it. Each rule says its "
            "check, its group, what it says (`words`), who set it and `points`: how many "
            "points in the store its group has. The operator reads, adds, changes and "
            "removes the same rules on the Data quality page's Rules tab ('What counts as "
            "a problem'); they are no longer listed in Settings."
        ),
    )
    @guard
    def data_quality_rules() -> dict[str, Any]:
        with db() as conn:
            return quality_rules_ops.quality_rules(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Set what one data quality check takes for a finding, for a group of points, "
            "when the operator asks ('flag supply air temperature flatlines after 30 "
            "minutes', 'boiler water can reach 250 °F', 'stop checking that meter for "
            "spikes'). `check` is missing, flatline, range, spike or counter. `group` is a "
            "kind of value (`number`, `bool`, `enum`, `string`), a Brick point class by "
            "name (`brick:Supply_Air_Temperature_Sensor`, 'Supply Air Temperature "
            "Sensor'), which covers every class under it, or one point by its id "
            "(`point_id` in data_quality). Give off=true to turn the check off for the "
            "group, or its settings: missing has `intervals` (this many missed in a row is "
            "a finding; 3 by default); flatline has `hours` (the same value this long, up "
            "to 168) and `zero_ok` (a flat zero is equipment that is off); range has `low` "
            "and `high`; spike has `size` (a jump of more than this, there and back); "
            "counter has none: setting it checks the group's points as running totals, "
            "except one marked as not one (to say it of a point for readers too, use "
            "set_point's `totalized`; which points are counters comes from that). `unit` "
            "keeps a class or kind rule to points in that unit (limits are in a unit: give "
            "it with low, high and size). What a rule does not say stays as it was, so "
            "high alone keeps the default low. A group that has a rule for the check gets "
            "the new one. The dry run says how many points in the store the group has: "
            "tell the operator before committing. A rule is used from the next run of the "
            "checks, on new samples: a finding going on that it no longer makes one ends "
            "there, and what was found before stays as found. An operator can set the "
            "same rule themselves on the Data quality page: Rules tab, Add a rule, or "
            "Change on a rule; say so when they ask where rules are. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def set_data_quality_rule(
        check: str,
        group: str,
        off: bool = False,
        low: float | None = None,
        high: float | None = None,
        size: float | None = None,
        hours: float | None = None,
        zero_ok: bool | None = None,
        intervals: int | None = None,
        unit: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_rules_ops.set_quality_rule(
                conn,
                check,
                group,
                off=off,
                low=low,
                high=high,
                size=size,
                hours=hours,
                zero_ok=zero_ok,
                intervals=intervals,
                unit=unit,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a group's data quality rule for one check away, when the operator asks: "
            "its points go back to the next rule that covers them, or to the default. "
            "`check`, `group` and `unit` as in set_data_quality_rule. Used from the next "
            "run of the checks. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_data_quality_rule(
        check: str, group: str, unit: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_rules_ops.remove_quality_rule(
                conn, check, group, unit=unit, commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Which points are critical. A critical point is never cleaned by Plenum itself "
            "(automatic cleaning leaves it for a person) and what is found on it is listed "
            "first. A line is a Brick point class (`group`, with every class under it), what "
            "the point is on (`on`: a class of equipment, meter, loop or system, with every "
            "class under it), or both; or one point, which can also be said not critical. "
            "Plenum comes with lines for every point on a meter, water temperature and "
            "water flow sensors, power on chillers, boilers, cooling towers and pumps, and "
            "supply air temperature and static pressure on air handling units; an owner "
            "changes the list. Each line says how many points in the store it covers; "
            "`points` is how many are critical in all. `groups` and `on` are what a new "
            "line can be for. The operator sees and edits the same list on the Data quality "
            "page: Rules tab, Critical points."
        ),
    )
    @guard
    def data_quality_critical() -> dict[str, Any]:
        with db() as conn:
            return quality_auto_ops.critical(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add a line to the critical points, or take one away (remove=true), when the "
            "operator asks ('treat every chilled water valve as critical', 'that sensor is "
            "not critical'). Give `group` (a Brick point class by name), `on` (the class of "
            "what the point is on: `AHU`, `Meter`, `Chiller`), or both; or `point` (one "
            "point by its id, `point_id` in data_quality) with critical=false to say it is "
            "not critical whatever the lines say. The dry run says how many points in the "
            "store the line covers: tell the operator before committing. Used from the next "
            "run of the checks. Dry run unless commit=true."
        ),
    )
    @guard
    def set_data_quality_critical(
        group: str | None = None,
        on: str | None = None,
        point: str | None = None,
        critical: bool = True,
        remove: bool = False,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_auto_ops.set_critical(
                conn,
                group=group,
                on=on,
                point=point,
                critical=critical,
                remove=remove,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Automatic cleaning: whether Plenum may commit its own suggested fill on a small "
            "finding without a person, and by what limits. It is off unless an owner turned "
            "it on. `auto.on` is the master switch; `kinds` are the kinds of finding "
            "switched on (missing, spike, range, counter; a stuck value is never cleaned). "
            "A finding is cleaned only when all of this is true: its kind is on; the point "
            "is not critical (data_quality_critical); the point has a Brick class of its "
            "own; the point is established (its unit, adjustment and binding unchanged for "
            "`established_days`); the finding is over and no longer than `short_minutes` "
            "(`long_minutes` once the point is `long_days` old); Plenum has a suggestion "
            "for it (a straight line over a short stretch of a sensor, the last value held "
            "for a setpoint or command, the total spread for a counter); fewer than "
            "`per_day` were cleaned on that point in the last day; and no person undid "
            "Plenum's fix of it before. No model decides: it is a fixed rule. `would` is "
            "what the next run would clean and `would.left` why the other waiting findings "
            "are left for a person; `cleaned_7d` is how many Plenum cleaned in the last 7 "
            "days. What it cleaned is listed by data_quality with outcome=`auto` "
            "(`by_rule` on a finding), recorded by 'Plenum, by rule' in "
            "data_quality_corrections with the rule that allowed it (`auto`), and undone "
            "like any correction (undo_data_quality_correction). The operator sees the "
            "same on the Data quality page: Rules tab, What Plenum cleans without asking."
        ),
    )
    @guard
    def data_quality_auto() -> dict[str, Any]:
        with db() as conn:
            return quality_auto_ops.auto(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Change the switches and limits of automatic cleaning, when the operator asks "
            "('let Plenum fill short gaps itself', 'stop automatic cleaning'). What is not "
            "given stays. `on` is the master switch: false stops all new automatic "
            "cleaning at once, and what was cleaned stays until it is undone. `missing`, "
            "`spike`, `range` and `counter` switch one kind of finding. "
            "`established_days` (30), `long_days` (90), `short_minutes` (15), "
            "`long_minutes` (60, at most 120) and `per_day` (3) are the limits "
            "data_quality_auto explains. The dry run counts what the next run would clean "
            "with the new switches (`would`): always tell the operator that number, and "
            "that every fix can be undone, before committing. Never turn it on or widen a "
            "limit unless the operator asked for exactly that. Dry run unless commit=true."
        ),
    )
    @guard
    def set_data_quality_auto(
        on: bool | None = None,
        missing: bool | None = None,
        spike: bool | None = None,
        range: bool | None = None,  # noqa: A002 - the check's name
        counter: bool | None = None,
        established_days: int | None = None,
        long_days: int | None = None,
        short_minutes: int | None = None,
        long_minutes: int | None = None,
        per_day: int | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_auto_ops.set_auto(
                conn,
                on=on,
                missing=missing,
                spike=spike,
                range=range,
                counter=counter,
                established_days=established_days,
                long_days=long_days,
                short_minutes=short_minutes,
                long_minutes=long_minutes,
                per_day=per_day,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Device health: for every device with points in the data foundation (one "
            "building's when `building` is given), two measured numbers over the last 7 "
            "days. `delivery` is the percentage of the samples that were due that arrived; "
            "`data` is the percentage of the samples that arrived with no finding against "
            "them. They are kept apart because they are fixed by different people: a device "
            "can answer every poll and send nonsense. `colour` is from the worse one: green "
            "at 99 and up, yellow from 95, red below, `none` when nothing was due. `now` is "
            "how many findings are going on. Give the two numbers, never only the colour. "
            "data_quality lists a device's findings."
        ),
    )
    @guard
    def device_health(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return quality_ops.device_health(conn, building).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "How the install itself is keeping up: the Diagnostics page (admins only). Use "
            "it when the operator asks whether Plenum is healthy, why it is slow, how full "
            "a disk is, whether the send to the store is keeping up, or what version is "
            "running. `warnings` is what is over its warning line now, in words: say those "
            "first, and say so plainly when there are none. `sections` are System (the "
            "version of Plenum and of each node's packages), Machines (processor, memory "
            "and disks of the Plenum host, each node and the data foundation's host), "
            "Stores, Size of the model, Freshness (how far behind the newest sample is, how "
            "many of the devices nodes poll are sending, and whether each came back after its "
            "node last took new settings), "
            "VOLTTRON nodes (is the software that polls the devices keeping up and staying up: "
            "the share of each node's polls on time over the last hour, polls its driver "
            "skipped, its processes, restarts and stalls in 24 hours; read this first for 'how "
            "is VOLTTRON doing' or when many devices of one node went quiet together), "
            "Jobs (the scheduled work: when each last ran, how long it took, whether it "
            "failed) and Pages (the web app's slowest routes). Each figure is a row with "
            "`label` and `text`; `warn` marks one over its line. `view` is `recent` (the "
            "last 24 hours) or `long` (a value a week: use it for 'is it getting slower as "
            "we add buildings', and read the run times against the number of points in "
            "`size`). `collected_at` null means plenum-web has not taken figures in the "
            "last five minutes. `series=false` (the default) leaves the charts' points out."
        ),
    )
    @guard
    def diagnostics(view: str = "recent", series: bool = False) -> dict[str, Any]:
        with db() as conn:
            doc = diagnostics_ops.report(conn, view).to_dict()
        if not series:
            doc["size"] = []
            for section in doc["sections"]:
                for group in section["groups"]:
                    for block in group["blocks"]:
                        if block.get("chart"):
                            block["chart"]["points"] = []
        return doc

    @server.tool(
        annotations=READ,
        description=(
            "Who changed what in Plenum, and when: the Activity page. Use it when the operator "
            "asks who changed, added or removed something, what a person did, what changed "
            "today, or what an AI assistant did. `entries` are newest first; each is one change "
            "as it was made: `at`, `who`, `via` (the web app, the agent in Plenum, an AI "
            "assistant, the command line) and `lines`, one per kind of thing (`area`: Spaces, "
            "Equipment, Points, Devices ...) with how many were added, changed or removed and "
            "the names of up to five. Narrow it with `who` (a username), `area` (one of "
            "`areas`) or `find` (part of a name). `older` is what to pass as `before` for "
            "the page before; null means there is no more. It says that something changed, "
            "not the value before and after. Nothing from before the upgrade to 0.26.0 is "
            "here (`kept_since`). The setup (users, tokens, credentials, settings) and "
            "sign-ins (ask with area `Sign-in`) are shown only to an admin connected with "
            "their own access token."
        ),
    )
    @guard
    def activity(
        who: str | None = None,
        area: str | None = None,
        find: str | None = None,
        before: str | None = None,
        limit: int = 50,
    ) -> dict[str, Any]:
        caller = CALLER.get()
        admin = caller is not None and caller.role == "admin"
        with db() as conn:
            return activity_ops.activity(conn, admin, before, who, area, find, limit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Put an older range of a building's samples through the data quality checks, "
            "when the operator asks ('check last March's chilled water meter data'). By "
            "itself Plenum checks new samples and looked back 30 days when it first met a "
            "building; it goes further back only when asked. `start` and `end` are times "
            "(UTC), such as 2026-03-01; `point` (a point's id) keeps it to one point. The "
            "dry run says how many points and what range would be read: tell the operator, "
            "a long range of a whole building takes a while. With commit=true a call works "
            "for about a minute and a half; when `more` is true, call again with `start` "
            "set to `checked_through` until it is false. What it finds appears in "
            "data_quality and on the Data quality page with everything else. It changes "
            "nothing in the store. Dry run unless commit=true."
        ),
    )
    @guard
    def check_data_quality(
        building: str,
        start: str,
        end: str,
        point: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return quality_ops.check_range(
                conn, building, start, end, point=point, commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The sampling rules in force: which of a point's samples are kept in the "
            "data foundation. Every point is read at its device's rate and Plenum holds every "
            "sample for its window; a rule keeps fewer in the store for a group of points. "
            "Each rule names its group (a kind of value such as `kind:bool`; a Brick point "
            "class, which covers every class under it; or `all`, for any point nothing else "
            "covers), what is kept (`words`), who set it, and `points`: how many bound points "
            "it decides for now. `default` rules are the ones by kind of value and the one "
            "for any other point; Plenum ships with analog points (numbers) every sample and "
            "binary and multi-state points on change with a one-hour heartbeat, and an owner "
            "can set them to something else. For one point the most specific rule decides: "
            "the nearest class above it with a rule, else its kind's, else the one for `all`. "
            "`read_every` is how often the devices are read, which is what 'every sample' "
            "comes to. A rule with a `problem` decides nothing."
        ),
    )
    @guard
    def sampling_rules() -> dict[str, Any]:
        with db() as conn:
            return sampling_ops.sampling_rules(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Set how often a group of points is kept in the data foundation, when the "
            "operator asks for it ('keep energy sensors every 15 minutes', 'binary points on "
            "change'). `group` is a kind of value (`number` for analog points, `bool` for "
            "binary, `enum` for multi-state, `string`), a Brick point class by name "
            "(`brick:Energy_Sensor`, 'Energy Sensor'), which covers every class under it, or "
            "`all` for any point nothing else covers. Give `every_minutes` for "
            "one sample every so many minutes on the clock, or `on_change=true` for one when "
            "the value or a status flag changes and at least every `heartbeat_minutes` (60 "
            "when left out); give neither for every sample. A group that already has a rule "
            "gets the new one. The dry run says how many points would be kept differently "
            "and in which buildings: tell the operator before committing. A rule changes "
            "nothing in the store by being set: those buildings read as changed on the "
            "Publish page, and the rule applies from the publish a person makes of their "
            "point data. It does not change how often a device is read: 'on change' is a "
            "sample that differs from the last one kept, as read at the device's rate, not a "
            "change-of-value subscription. Dry run unless commit=true."
        ),
    )
    @guard
    def set_sampling_rule(
        group: str,
        every_minutes: int | None = None,
        on_change: bool = False,
        heartbeat_minutes: int | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return sampling_ops.set_sampling_rule(
                conn,
                group,
                every_minutes=every_minutes,
                on_change=on_change,
                heartbeat_minutes=heartbeat_minutes,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a group's sampling rule away, when the operator asks: its points go back "
            "to the next rule that fits them (a class further up, the default for their kind "
            "of value, or the one for any other point). `group` as in set_sampling_rule. The "
            "rule for `all` cannot be removed, only set. Like setting one, it applies to a "
            "building from the next publish of its point data. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_sampling_rule(group: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return sampling_ops.remove_sampling_rule(
                conn, group, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "What of the model is published to the data foundation, where the people and "
            "agents who ask questions read it: each building's spatial, mechanical and "
            "utilities areas — `never`, `current` (the store holds what the model holds) or "
            "`changed` (edited since; readers still see the earlier publish), with who "
            "published and when, and `blocked` when its spatial area must be published first. "
            "`wiki` is the building's wiki page, published on its own. "
            "`points` is the building's point data (0.19.0): `never` until a person starts "
            "it, then `streaming` says whether its samples are being sent to the store, "
            "`status` `changed` can also be a device added, renamed or given another address "
            "(a building's devices are published with its points), "
            "`newest_sent` the newest sample there, `flowing` how many points are sending, "
            "`waiting` how many bound points are held because they were bound or changed in "
            "unit, kind or binding since the last publish (they send once a person publishes "
            "the building's points), `removed` how many published points are gone from the "
            "model (their samples stay), and `last_error` why the last run sent nothing. "
            "A building's own record (name, address, gross area, aliases) goes with its "
            "spatial publish; `records_changed` counts the buildings whose record the store "
            "does not hold as the model has it, which Publish all building records sends at "
            "once. `unplaced` names equipment, zones, loops and meters that are in no "
            "building and so in no publish. `added` names each building total that is "
            "several meters added together: tell the person, since two meters on one line "
            "(a utility company's and the owner's own) would read double. Buildings with "
            "nothing published are left out unless "
            "all=true. Read-only: publishing, and starting or stopping a building's point "
            "data, is a person's act on the Publish page (or `plenum publish` in a shell); "
            "there is no tool for it."
        ),
    )
    @guard
    def publish_status(all: bool = False) -> dict[str, Any]:  # noqa: A002 - the tool's argument
        with db() as conn:
            r = publish_ops.publish_status(conn)
        d = r.to_dict()
        d["store"] = {k: d["store"][k] for k in ("host", "database", "configured")}
        if not all:
            d["buildings"] = [
                b
                for b in d["buildings"]
                if any(b[a]["status"] != "never" for a in publish_design.AREAS)
            ]
        return d

    @server.tool(
        annotations=READ,
        description=(
            "Completeness report: 'have of population' per check, blocking gaps first, "
            "each naming the source that closes it. `site` is a site name or external id; "
            "omit for every site."
        ),
    )
    @guard
    def completeness(
        site: str | None = None, stage: str | None = None, blocking_only: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            r = ops.completeness(conn, site=site, stage=stage, blocking_only=blocking_only)
        if site is not None and not r.site_ids:
            raise ToolError(f"no site named {site!r}; see the plenum://tree resource")
        d = r.to_dict()
        d["passes"] = r.passes
        d["blocking_gaps"] = [c.code for c in r.blocking]
        return d

    @server.tool(
        annotations=READ,
        description=(
            "The location tree from `root` (a name or external id; omit for every root) down "
            "`depth` levels, with identifiers and provenanced attributes on each node. "
            "`child_count` says what lies below a node even past `depth`. Hidden buildings, "
            "and sites with every building hidden, are left out unless hidden=true "
            "(`hidden_children` on a node says how many); a `root` given by name is returned "
            "either way. A building's `aliases` are its other names. A `root` name that more "
            "than one thing shares (every building has a 'Level 02') is refused with each "
            "match and its building: ask again as 'Level 02 (North Tower)' "
            "or by id."
        ),
    )
    @guard
    def tree(
        root: str | None = None, depth: int = 2, attributes: bool = True, hidden: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            r = ops.tree(conn, root=root, depth=depth, attributes=attributes, hidden=hidden)
        if root is not None and not r.roots:
            raise ToolError(r.refusal(root))
        return r.to_dict()

    # --- tools: operator edits to the tree --------------------------------

    @server.tool(
        annotations=WRITE,
        description=(
            "Rename a location (display name only; the source identifier is untouched and a "
            "reload keeps this name). `target` is an id, a source external id or an exact name. "
            "Dry run unless commit=true."
        ),
    )
    @guard
    def rename_location(
        target: str, name: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.rename(conn, target, name, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Move a location (with its subtree) under another parent; parent=null makes it a "
            "root (site level). A reload keeps this placement. Dry run unless commit=true."
        ),
    )
    @guard
    def move_location(
        target: str, parent: str | None, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.move(conn, target, parent, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Create a location no source has: a new site (brick_class rec:Site, no parent), or "
            "a level or room under a parent. Origin 'operator'. Dry run unless commit=true."
        ),
    )
    @guard
    def create_location(
        name: str,
        brick_class: str = "rec:Site",
        parent: str | None = None,
        space_type: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.create(
                conn, name, brick_class, parent, space_type, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Remove a location and its subtree from the tree. A source-derived one is hidden "
            "and kept (restore_location brings it back; the source cannot propose it back); an "
            "operator-created one is deleted. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_location(
        target: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.remove(conn, target, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description="Bring a removed location back into the tree. Dry run unless commit=true.",
    )
    @guard
    def restore_location(
        target: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.restore(conn, target, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Hide a building (hidden=true) or show it again (hidden=false). A hidden building "
            "stays in the model with everything under it and is published like any other; the "
            "screens, the pickers and `tree` leave it out. Only a building takes it: a site is "
            "hidden when every building in it is, and comes back when one is shown. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def set_hidden(
        target: str, hidden: bool = True, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_hidden(
                conn, target, hidden, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description="The hidden buildings, and the sites hidden with them.",
    )
    @guard
    def hidden_locations() -> dict[str, Any]:
        with db() as conn:
            return ops.hidden(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Give a building, an equipment or a meter another name it goes by — a construction "
            "name, an abbreviation, a design tag, what the operators call it. The display name "
            "is untouched; the alias is matched wherever the thing is given by name and is "
            "published with it. `target` is its name or id; an equipment or meter whose name "
            "is in more than one building is given as `Building/Name`. Another thing in the "
            "same building already going by the alias is allowed and said in `notes`. Take "
            "aliases from the operator, never make one up. Dry run unless commit=true."
        ),
    )
    @guard
    def add_alias(
        target: str, alias: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_alias(conn, target, alias, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take one of the other names off a building, an equipment or a meter. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def remove_alias(
        target: str, alias: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_alias(
                conn, target, alias, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say what a source calls a location: attach external_id in source (e.g. archibus, "
            "1001) to a location created by hand, so the next load of that source resolves to "
            "it instead of creating a duplicate. Dry run unless commit=true."
        ),
    )
    @guard
    def link_location(
        target: str, source: str, external_id: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.link(
                conn, target, source, external_id, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description="Detach a source identifier from a location. Dry run unless commit=true.",
    )
    @guard
    def unlink_location(
        target: str, source: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.unlink(conn, target, source, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Record a fact about a location or an equipment the operator knows: "
            "set_attribute(target, key, value[, unit]). An equipment (a meter is one) is "
            "named as Mechanical names it: by id, by name, or 'Building/Name' when the name is "
            "in more than one building. Standard keys (see attribute_defs) are typed, and a "
            "key with a standard list takes one of its values (control_type: 'BAS' or 'None "
            "(mechanical)'); any other key is stored as given. A design fact "
            "(design_cooling_capacity, design_flow, motor_power: attribute_defs of the class "
            "lists them) is in its own unit unless `unit` gives another of the same kind (kW "
            "for tons); a unit of another kind is refused. Provenance 'operator', and a "
            "reload does not overwrite it. An empty value clears the operator's entry. Facts "
            "for many equipment from a table go in with import_equipment and its `source`, "
            "not one call each. Dry run unless commit=true."
        ),
    )
    @guard
    def set_attribute(
        target: str,
        key: str,
        value: str | float | int | bool | None,
        unit: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_attribute(
                conn, target, key, value, unit, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add a key to the owner's standard set so every location or equipment of those "
            "classes shows it as a field: define_attribute(key, label, "
            "applies_to=[rec:Building,...], datatype, unit, haystack_tag). brick:Equipment in "
            "applies_to is every equipment; a class of equipment (brick:Valve) is only those. "
            "Check attribute_defs first: a fact Brick or REC already names is a standard key. "
            "The usual design facts (design airflow, cooling capacity, motor power) are "
            "standard keys already (0.49.0): attribute_defs('<the class>') lists them, so "
            "define one only when it is on no list, for the class it belongs to, with "
            "datatype='number' and its unit. Values then go in with set_attribute, or a whole "
            "schedule as columns of import_equipment with its `source`. site_facts lists what "
            "the site defined. Dry run unless commit=true."
        ),
    )
    @guard
    def define_attribute(
        key: str,
        label: str,
        applies_to: list[str],
        datatype: str = "text",
        unit: str | None = None,
        haystack_tag: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.define_attribute(
                conn,
                key,
                label,
                applies_to,
                datatype,
                unit,
                haystack_tag,
                by=_who(),
                note=note,
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The keys a class is expected to have (Brick/REC properties with their Haystack "
            "export names, plus the owner's own), e.g. attribute_defs('rec:Building'). "
            "attribute_defs('brick:Equipment') is what every equipment takes: manufacturer, "
            "model_number, serial_number, asset_tag, installation_date, commissioning_date and "
            "control_type (how it is controlled: 'BAS', or 'None (mechanical)' for a device "
            "with no controller, which is why it has no points). A class of equipment also "
            "has its design facts (0.49.0): attribute_defs('brick:Chiller') adds "
            "design_cooling_capacity, design_cop, the design water flows and temperatures and "
            "rated_power_input, each with its unit, its QUDT quantity_kind and its ASHRAE 223 "
            "aspects (Nominal for a design value, Rated for a nameplate one)."
        ),
    )
    @guard
    def attribute_defs(curie: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.attribute_defs(conn, curie).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Every fact this site defined for itself (not Plenum's standard keys), by class, with "
            "its datatype, unit and how many things have a value: the design facts (design "
            "airflow, capacity, motor power) a site adds to compare how equipment runs with how "
            "it was designed, beyond the standard design facts Plenum has for each type "
            "(attribute_defs of the class lists those)."
        ),
    )
    @guard
    def site_facts() -> dict[str, Any]:
        with db() as conn:
            return ops.site_facts(conn).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Remove a fact the site defined by mistake: remove_attribute_def(key). It stops being "
            "a field of its classes. Values already recorded are kept as facts nobody defined "
            "(listed with the other facts, published and exported as before); the dry run says "
            "how many. Plenum's standard keys cannot be removed. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_attribute_def(
        key: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_attribute_def(
                conn, key, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "A building's wiki page: its naming conventions, history and quirks, in Markdown "
            "(`text`; null when it has no page), with who saved it and when, and its "
            "`history` of revisions, newest first. `revision` returns the page as it was "
            "saved then. With no building: every building and which have a page. Read a "
            "building's page before working in the building. It is context written by "
            "people, never the model: where it disagrees with the model, the model is what "
            "is built and checked, so say that they disagree."
        ),
    )
    @guard
    def wiki(building: str | None = None, revision: int | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.wiki(conn, building, revision=revision).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Save a building's wiki page: `text` (Markdown, at most 20,000 characters) becomes "
            "the WHOLE page, so read the page with `wiki` first and send it back with the "
            "change made. Empty text takes the page down. Every save is kept as a revision; "
            "`note` says why. For conventions, history and quirks in the operator's own "
            "words; never structure (what serves what, what is where, other names, values): "
            "that goes in the model. Saving does not publish it. Dry run unless commit=true."
        ),
    )
    @guard
    def set_wiki(
        building: str, text: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_wiki(conn, building, text, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Plenum's help, as the operator's Help button shows it: how a screen works and how "
            "to build the model with it. No topic lists the topics; a topic (e.g. 'mechanical') "
            "returns its text. Answer how-to questions from this, not from memory."
        ),
    )
    @guard
    def help(topic: str | None = None) -> dict[str, Any]:  # noqa: A001
        return ops.help(topic).to_dict()

    # --- Mechanical: equipment and what feeds what ------------------

    @server.tool(
        annotations=READ,
        description=(
            "The mechanical model of `under` (a building — work one at a time), every link by "
            "name: each equipment with its parts, what it feeds and what feeds it (equipment and "
            "spaces), its loops and where it is; `roots`, where a top-down tree starts; and the "
            "loops and systems with their members. Past 100,000 characters it returns a summary "
            "instead (`too_big`): then look up with collections, find_equipment and equipment."
        ),
    )
    @guard
    def mechanical(under: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.mechanical_for_agent(conn, under=under)

    @server.tool(
        annotations=READ,
        description=(
            "The loops and systems (in `under`, a building, when given): each one's class, "
            "building, the system a loop is under, a system's loops, and how many equipment "
            "are on it. Read this before adding a loop, so one is not made twice."
        ),
    )
    @guard
    def collections(under: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.collections(conn, under=under).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The HVAC zones (in `under`, a building, when given): each one's floor, the boxes "
            "that supply it, the boxes that exhaust it, and its rooms. `unzoned` names the "
            "boxes still linked to rooms directly."
        ),
    )
    @guard
    def zones(under: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.zones(conn, under=under).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Equipment whose name has `text` and whose class matches `cls` (a curie like "
            "brick:AHU, or words of its label), in `under` (a building) when given: one line "
            "each — class, building, where it is, what it is part of, how many links of each "
            "kind, its loops — up to `limit` (50, at most 200) from `offset`. `total` counts "
            "every match and `by_class` sorts them by class. Use it to see what is already "
            "there; `equipment` gives one in full."
        ),
    )
    @guard
    def find_equipment(
        text: str | None = None,
        cls: str | None = None,
        under: str | None = None,
        offset: int = 0,
        limit: int = 50,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.find_equipment(
                conn, text=text, cls=cls, under=under, offset=offset, limit=limit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "One equipment in full, by name, alias or id: its class, building, location, what it "
            "is part of, its parts, what it feeds and what feeds it (equipment and spaces), "
            "its loops, its points count, its `aliases` and its `attributes` (the facts on "
            "it: model, asset tag, how it is controlled). One entry per building that has "
            "that name; "
            "`under` narrows it to one."
        ),
    )
    @guard
    def equipment(name: str, under: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.equipment_detail(conn, name, under=under).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Everything upstream of a room or an equipment, as `chains` read upward "
            "([VAV-201, AHU-1, Chiller Plant]; one per source), and `feeds`: what is downstream "
            "of it, to the first space (a room's exhaust path: [EAV-201, EF-1])."
        ),
    )
    @guard
    def fed_by(target: str) -> dict[str, Any]:
        with db() as conn:
            return ops.fed_by(conn, target).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Brick's classes of one kind (Equipment, Point, Location) to pick from; `q` matches "
            "words of the class name ('chill pl' finds Chiller Plant). Each has its parent and "
            "Brick's `definition`: choose by the definition, not the name. A class is always "
            "picked from this list, never invented. Loops and systems are kind=Collection: "
            "under='brick:Loop' or under='brick:System' lists just those. When nothing "
            "matches, `message` says there is no such class and `suggestions` are the nearest "
            "classes (close names, or the parent the words name): pick one of those, or ask."
        ),
    )
    @guard
    def brick_classes(
        kind: str = "Equipment",
        q: str | None = None,
        limit: int = 40,
        under: str | None = None,
        own_only: bool = False,
    ) -> dict:
        with db() as conn:
            return ops.brick_classes(conn, kind, q, limit, under, own_only).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Before binding learned points to an equipment or a space: what each is called on "
            "its controller, the standard name remembered for that name if one was given "
            "before (`suggestion`; never a guess), and the names the target already has."
        ),
    )
    @guard
    def suggest_point_names(target: str, points: list[str]) -> dict[str, Any]:
        with db() as conn:
            return ops.suggest_point_names(conn, target, points).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Put learned points on an equipment, a space, or a loop or system (for a point that "
            "is no single equipment's: a shared duct pressure, a loop's differential pressure), "
            "each named for what it is. `points` "
            "is a list of {point: learned point id, brick_class: a Brick point class from "
            "brick_classes(kind='Point'), qualifier?: a short word when the target has two of "
            "the same ('2', 'North')}. The model point is named for the class, in full; the "
            "controller's name is kept beside it. All or nothing. Dry run unless commit=true."
        ),
    )
    @guard
    def bind_points(
        target: str,
        points: list[dict[str, Any]],
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.bind_points(
                conn, target, points, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Bind the points of a table: one row a point, many devices and targets in one go. "
            "Columns (bind_table_template lists them): device (its name on Data sources or its "
            "device path), object (AV5, BI-3, MSV 1 or analogValue,5), target (the equipment or "
            "space it goes on, or the loop or system for a point no single equipment owns), "
            "brick_class (from brick_classes(kind='Point')), and optionally "
            "qualifier (two of one class on a target), historian_id (the point's record id "
            "where its history is kept today), name and unit (for a device never learned). "
            "`file` is a CSV the operator dropped in, or give `rows`; `columns` maps the "
            "table's own headers onto ours ({'object': 'bacnetCur'}); `under` is the building, "
            "so a bare target means that building's equipment or loop, or else a room in it by "
            "name. No learn is needed: on a device "
            "that was never learned the object is taken as written (`declared` counts those); "
            "on a learned device a row naming an object it does not have is a problem. A row "
            "already bound that way is counted in `already` and left alone, so a table can be "
            "run again. The result counts every row (total, ready, already, declared, devices, "
            "targets, by_class) and pages `rows`, problem rows first (`show`, `offset`). "
            "Nothing is written while any row has a problem. A dry run returns `plan`: build "
            "it with plan=<id>, commit=true and nothing else — never send the rows twice. A "
            "plan lasts 24 hours and is built once. Dry run unless commit=true."
        ),
    )
    @guard
    def bind_table(
        file: str | None = None,
        rows: list[dict[str, Any]] | None = None,
        under: str | None = None,
        columns: dict[str, str] | None = None,
        show: int = 25,
        offset: int = 0,
        note: str | None = None,
        commit: bool = False,
        plan: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.bind_table(
                conn, file, rows, under, columns, by=_who(), note=note, commit=commit,
                plan=plan, show=show, offset=offset,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=READ,
        description=(
            "The point table's columns, what each means, and a two-row example CSV — give it "
            "to an operator who wants to bind many points from a table and drop the file in."
        ),
    )
    @guard
    def bind_table_template() -> dict[str, Any]:
        return ops.bind_table_template()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add a point name Brick does not have, under the Brick point class it is a kind of. "
            "Only when brick_classes(kind='Point') truly has none that fits, and only on the "
            "operator's say-so. Refused if Brick already has that name. no_unit=true says the "
            "class has no unit by nature (a request count): its points are never asked for "
            "one (0.45.4). Dry run unless commit=true."
        ),
    )
    @guard
    def add_point_class(
        label: str, parent: str, no_unit: bool = False, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_point_class(
                conn, label, parent, by=_who(), commit=commit, no_unit=no_unit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Utilities: every meter with the meter it is under, the meters under it, "
            "what it measures (buildings, spaces, equipment, loops and systems), its utility, "
            "whether it is virtual or measures generation, and its meter ID and utility account; "
            "and `custom`, what only a meter knows (an MRI, a transformer — add_equipment "
            "metered_only=true), "
            "each with the meters that measure it, none when it is not measured yet. `totals` "
            "is each building's total per utility as it will be published: `counted` are the "
            "meters read for it (added together when several), `not_counted` measure the "
            "building too and are left out, `note` says it in words. A meter typed as a "
            "Building Meter (`building_meter`) is the one the total is read from. `under` "
            "narrows to a building. Meters are equipment: make one with add_equipment and a "
            "Meter class, rename and remove it like any equipment. `mechanical` leaves meters "
            "and custom items out."
        ),
    )
    @guard
    def utilities(under: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.utilities(conn, under=under).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "One link from a meter, or (remove=true) that link taken away. predicate "
            "'hasSubMeter': `object` is a meter under `meter` (a meter is under one meter at "
            "most). predicate 'meters': `object` is what it measures — a building, a space, an "
            "equipment that is not a meter, or a loop or system (a makeup water meter measures "
            "the loop). This says how meters are wired, not how a reading is shared out: "
            "nothing is calculated. Dry run unless commit=true."
        ),
    )
    @guard
    def meter_link(
        meter: str,
        predicate: str,
        object: str,
        remove: bool = False,
        commit: bool = False,  # noqa: A002
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.meter_link(
                conn, meter, predicate, object, remove=remove, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "A second meter like `meter`: the same kind and building, under the same meter, "
            "measuring the same things, virtual or generation if it is. Meter ID, utility "
            "account, Historian ID, submeters and points are not copied — each is one "
            "meter's alone. `name` left out is the meter's name with its trailing number raised "
            "(EM-1 -> EM-2). Dry run unless commit=true."
        ),
    )
    @guard
    def duplicate_meter(
        meter: str, name: str | None = None, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.duplicate_meter(
                conn, meter, name, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "What an owner writes on a meter; only what is given changes. `meter_id`: the "
            "owner's own number for it. `account`: the utility's account for it. A meter ID is "
            "on one meter only; several meters may share one account (the read lists them as "
            "`account_shared_with`). '' takes a value off. `virtual`: true marks it as "
            "calculated from other meters (Brick's isVirtualMeter) — the mark only, nothing is "
            "calculated. `generation` (0.49.1): true says it measures what the site produces, such "
            "as solar; false, the default, what it uses. It changes no building total. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def set_meter(
        meter: str,
        meter_id: str | None = None,
        account: str | None = None,
        virtual: bool | None = None,
        generation: bool | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            out: dict[str, Any] = {"ok": True, "changes": []}
            steps = [
                (
                    meter_id,
                    lambda v: ops.set_meter_identifier(
                        conn, meter, "meter-id", v, by=_who(), commit=commit
                    ),
                ),
                (
                    account,
                    lambda v: ops.set_meter_identifier(
                        conn, meter, "utility-account", v, by=_who(), commit=commit
                    ),
                ),
                (
                    virtual,
                    lambda v: ops.set_meter_virtual(conn, meter, v, by=_who(), commit=commit),
                ),
                (
                    generation,
                    lambda v: ops.set_meter_generation(conn, meter, v, by=_who(), commit=commit),
                ),
            ]
            for value, step in steps:
                if value is None:
                    continue
                r = step(value).to_dict()
                out["changes"].append(r)
                if r.get("problems"):
                    out["ok"] = False
                    break
            return out

    @server.tool(
        annotations=WRITE,
        description=(
            "Write on an equipment (a meter included) or on a model point its record id in "
            "the system that holds its history today — the historian or analytics platform "
            "Plenum sits beside. `equipment` is the equipment's or the point's id or name. "
            "Plenum's own id stays its identity; this id is what a published model is joined "
            "to existing time series by, and a point's is how imported history finds it "
            "(copy_history), once the building's points are published again. On one thing "
            "only: a value another has "
            "is refused, never moved. Take ids from an export the operator gives you, matched "
            "by the operator's confirmation — never guess one from a name. '' takes it off. "
            "Dry run unless commit=true."
        ),
    )
    @guard
    def set_historian_id(equipment: str, value: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.set_historian_id(conn, equipment, value, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add an equipment type Brick does not have, under the Brick class it is a kind of "
            "— 'Steam Meter' under brick:Meter. Only when Brick has nothing that fits and the "
            "operator asks for it; it is then in the list like Brick's own. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def add_equipment_class(label: str, parent: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.add_equipment_class(conn, label, parent, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Change what a model point already has; only what is given changes. `brick_class`: "
            "what it is, a Brick point class (the point is renamed for it and keeps its "
            "qualifier). `qualifier`: the word that tells two of the same apart; '' removes it. "
            "`unit`: one from the units list (see `units`); '' gives the unit back to the device. "
            "The unit is a label only: it does not convert the value, so never use it to turn "
            "°C into °F. `no_unit`: true says the point rightly has no unit (a request count), "
            "so it is not listed as missing one; false asks again (0.45.4). It is not "
            "published and does not hold the point. `totalized` (0.49.1), for a number point: "
            "true says it is a running total, like a meter's dial, which readers subtract to "
            "get usage; false says each sample stands by itself (an amount for its interval, "
            "or a plain measurement); 'default' takes that back, and then an energy or usage "
            "point read from a device is a running total, one from anywhere else is undecided "
            "(null), and any other point is not. It changes no "
            "sample and does not hold the point; readers see it once the building's points "
            "are published. `point` is the model point's id (names repeat). Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def set_point(
        point: str,
        brick_class: str | None = None,
        qualifier: str | None = None,
        unit: str | None = None,
        no_unit: bool | None = None,
        totalized: bool | str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_point(
                conn,
                point,
                brick_class=brick_class,
                qualifier=qualifier,
                unit=unit,
                no_unit=no_unit,
                totalized=totalized,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Every model point of a building in one list (Data integration, the Points tab): "
            "what each is, its unit, the equipment or space it belongs to, the device it is "
            "read from and its name there, how its number is adjusted, and whether it is "
            "flowing to the data foundation, held (changed since it was published) or not "
            "published. `building` is a building's id or name; none is every building. "
            "`query` narrows by name, owner or device; missing='unit' lists the number "
            "points with no unit (an on/off or a state never has one; nor does a point "
            "someone said has none, or one whose class is a count by the Brick ontology or "
            "was added saying it has none: `unitless` says which, 0.45.4). `totalized` says "
            "whether a point is a running total, and `totalized_from` whether that is the "
            "point's own mark or the default; null is undecided, an energy or usage point no "
            "device sends and nobody has marked (0.49.1). compact=true gives "
            "each point only its id, name, class and unit: use it to give units in bulk "
            "(then set_points with the ids). Use it to find what still needs a unit or a "
            "class."
        ),
    )
    @guard
    def points(
        building: str | None = None,
        query: str | None = None,
        missing: str | None = None,
        limit: int = 500,
        compact: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.model_points(
                conn, building, query, missing, limit=limit, compact=compact
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Give several model points the same Brick class, unit or Totalized mark at once. The "
            "unit is a label, as in set_point: it converts nothing (adjust_point converts). "
            "no_unit=true says each rightly has no unit (request counts), so none is listed "
            "as missing one; false asks again (0.45.4). `totalized` is true, false or "
            "'default', as in set_point (0.49.1). `points` are model point ids. Every "
            "point is checked first; if one is refused none is changed. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def set_points(
        points: list[str],
        brick_class: str | None = None,
        unit: str | None = None,
        no_unit: bool | None = None,
        totalized: bool | str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_points(
                conn,
                points,
                brick_class=brick_class,
                unit=unit,
                no_unit=no_unit,
                totalized=totalized,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Change how a bound point's number is made from what its device sends: for a "
            "value that reads wrong (a register of tenths: divide=10) or is in a unit that "
            "is not the one to keep (convert_from='°F', convert_to='°C'). The value is "
            "multiplied, divided, added to, then converted, in that order; 1, 1 and 0 take a "
            "step away and convert_from='' stops converting. Only what is given changes. "
            "Number points only; two units convert only when they measure the same thing. "
            "The dry run's before.reads and after.reads are the point's latest sample under "
            "the old and new setting: show them before committing. A point that is streaming "
            "is held until the building's points are published again, and samples already in "
            "the store stay as they were sent. `point` is the model point's id. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def adjust_point(
        point: str,
        multiply: float | None = None,
        divide: float | None = None,
        add: float | None = None,
        convert_from: str | None = None,
        convert_to: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.adjust_point(
                conn,
                point,
                multiply=multiply,
                divide=divide,
                add=add,
                convert_from=convert_from,
                convert_to=convert_to,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The virtual points of a building (or of every building): points Plenum works "
            "out from other points by a formula, not read from a device. Each has its "
            "formula as it reads now, the points it reads, its step, what a step does when "
            "an input has no reading (missing: carry or gap) and where its "
            "calculation stands (state, words: not published, held, waiting, calculating, "
            "up to date, or why it stopped)."
        ),
    )
    @guard
    def virtual_points(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.virtual_points(conn, building).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Check a formula for a virtual point and see what it gives, before saving it. "
            "`owner` is the equipment, meter, space, loop or system the point would belong "
            "to. The formula is arithmetic over points named in [square brackets]: "
            "[Point name] for a point of the same owner, [Owner: Point name] for another's, "
            "or [a point id]. The owner may be written by its name, its meter ID, another "
            "name it goes by, or as Name (Building); a name several owners share is refused "
            "with the choices listed, never guessed. Allowed: numbers, + - * / ( ), abs(x), "
            "min(a, b), max(a, b), true/false or on/off read as 1/0; at most 12 points "
            "(long names are fine: the limit is the points, not the characters), "
            "virtual points reading virtual points at most 5 deep. Example: "
            "[Chiller 1: Electric Power Sensor] + [Chiller 2: Electric Power Sensor]. "
            "Returns the formula as Plenum reads it, the points it names (with "
            "synced_every_s for an input from a sync source), the step and the suggested "
            "step (for synced inputs it follows their spacing), what is wrong in words "
            "(problems), and with draw=true the values it gives over start..end (UTC; by "
            "default the last day in the store) with each input's values beneath. A synced "
            "input's samples that arrive late are worked out again when they come. "
            "`missing` is what a step does when an input has no reading of its own in it: "
            "carry (its last reading counts for a while: levels such as temperature or "
            "power) or gap (the step is left empty: usage such as energy, water, gas). Not "
            "given: the point's own setting, or for a new point what `brick_class` suggests "
            "(suggested_missing: gap for a class at or under Energy Sensor or Usage Sensor). "
            "The drawing follows it, and with gap an input whose readings are not one a "
            "step is said in notes. Changes nothing."
        ),
    )
    @guard
    def check_virtual_point(
        owner: str,
        formula: str,
        step_s: int | None = None,
        point: str | None = None,
        draw: bool = False,
        start: str | None = None,
        end: str | None = None,
        missing: str | None = None,
        brick_class: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            if not draw:
                return ops.check_virtual_formula(
                    conn, owner, formula, step_s, point, missing, brick_class
                )
            return ops.preview_virtual_point(
                conn,
                owner,
                formula,
                step_s,
                point,
                dt.datetime.fromisoformat(start) if start else None,
                dt.datetime.fromisoformat(end) if end else None,
                missing=missing,
                brick_class=brick_class,
            )

    @server.tool(
        annotations=READ,
        description=(
            "Before writing a meter's formula: the meter above it, the meters under it "
            "with their building, meter ID, what each measures and its points (each "
            "written as a formula writes it), the formula adding the submeters' points of "
            "one kind (brick_class, or the one kind they all have) in usage, and for a "
            "meter marked virtual why no total is suggested (why_no_total). `owner` is the "
            "meter. meter is null when the owner is not a meter. Changes nothing."
        ),
    )
    @guard
    def virtual_meter(owner: str, brick_class: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.virtual_meter_context(conn, owner, brick_class)

    @server.tool(
        annotations=WRITE,
        description=(
            "Make a virtual point (give owner, brick_class and formula) or change one (give "
            "point, and only what changes): a point whose value Plenum works out from other "
            "points. Use it for a total of several meters, a difference, an average, a "
            "value scaled from another. For the same point on many equipment of a kind use "
            "a template (set_virtual_template); a point a template made is changed through "
            "its template. Not for a device value that reads wrong: that is "
            "adjust_point on the bound point. `name` defaults to the class's name; `unit` "
            "is the unit of the result (Plenum converts nothing inside a formula); `step_s` "
            "is one value every that many seconds, by default the longest interval among "
            "its inputs. `missing` is what a step does when an input has no reading of its "
            "own in it: carry (its last reading counts while recent: levels such as "
            "temperature or power) or gap (the step is left empty: usage in an interval "
            "such as energy, water, gas, where a carried reading invents use). A new point "
            "takes gap when its class is at or under Energy Sensor or Usage Sensor, else "
            "carry; an existing point keeps its own until changed. To switch one, give "
            "point and missing alone. Check the formula first with check_virtual_point and "
            "show the person what it gives. Nothing is worked out until the building's "
            "points are published; changing the formula, step, unit or missing of a "
            "published one holds it until they are published again, and its whole history "
            "is then worked out again. Dry run unless commit=true."
        ),
    )
    @guard
    def set_virtual_point(
        point: str | None = None,
        owner: str | None = None,
        brick_class: str | None = None,
        name: str | None = None,
        unit: str | None = None,
        formula: str | None = None,
        step_s: int | None = None,
        missing: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_virtual_point(
                conn,
                point,
                owner=owner,
                brick_class=brick_class,
                name=name,
                unit=unit,
                formula=formula,
                step_s=step_s,
                missing=missing,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Set what many virtual points do when an input has no reading for a step "
            "(missing: carry or gap, as set_virtual_point says), in one building or in all: "
            "by default only those whose class is at or under Energy Sensor or Usage Sensor "
            "(usage=false: every class). Formulas and steps stay as they are. Lists each "
            "point that changes (points, with what it was) and those left out with why "
            "(skipped: a point a template made is set on its template). Each changed point "
            "is held until its building's points are published again, and its whole "
            "history is then worked out again. Dry run unless commit=true."
        ),
    )
    @guard
    def set_virtual_missing(
        missing: str,
        building: str | None = None,
        usage: bool = True,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_virtual_missing(
                conn, missing, building, usage=usage, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a virtual point out of the model. Its samples stay in the store. Refused "
            "while another virtual point's formula reads it. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_virtual_point(point: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_virtual_point(conn, point, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The virtual point templates: a virtual point written once for a kind of "
            "equipment and made on every equipment of that kind (the temperature "
            "difference across every air handler). Each has the equipment class it is for, "
            "the point it makes, its formula, how many points it has made (`made`), how "
            "many more equipment can have it now (`could`) and how many it is for that "
            "cannot (`cannot`). Templates are of no building."
        ),
    )
    @guard
    def virtual_templates() -> dict[str, Any]:
        with db() as conn:
            return ops.virtual_templates(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Make a virtual point template (give name, for_class, brick_class and formula) "
            "or change one (give template, its name or id, and only what changes). "
            "`for_class` is the Brick equipment class it is for; classes under it are taken "
            "in, and a meter class is an equipment class. `brick_class`, `point_name` and "
            "`unit` are the point it makes (the name defaults to the class's; '' for no "
            "unit). In the formula each [name] is read on each equipment: a point of that "
            "equipment with that name, else its one point of that Brick class or of a class "
            "under it; only the equipment's own points can be named. Example, for Air "
            "Handling Unit: [Return Air Temperature Sensor] - [Supply Air Temperature "
            "Sensor]. `step_s` is seconds between values; 0 lets each point take the "
            "longest interval among its inputs. `missing` (carry or gap) is what each point "
            "does when an input has no reading in a step, as set_virtual_point says; a new "
            "template takes what its point class suggests. Making a template makes no "
            "point: the "
            "result lists each equipment as `will` or `cannot` (with why), and "
            "apply_virtual_template makes them. Changing a template changes every point it "
            "made (`changed`, `same`, or `kept` as it was with why); a changed point that "
            "is published is held until its building's points are published again. Tell "
            "the person how many points change before committing. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def set_virtual_template(
        template: str | None = None,
        name: str | None = None,
        for_class: str | None = None,
        brick_class: str | None = None,
        point_name: str | None = None,
        unit: str | None = None,
        formula: str | None = None,
        step_s: int | None = None,
        missing: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_virtual_template(
                conn,
                template,
                name=name,
                for_class=for_class,
                brick_class=brick_class,
                point_name=point_name,
                unit=unit,
                formula=formula,
                step_s=step_s,
                missing=missing,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Make a template's virtual point on the equipment it is for, in one building "
            "or in all. Each equipment comes back as `will` get the point (made, when "
            "commit=true), `has` it already, or `cannot`, with why in words (it has no such "
            "point; two of its points fit the name; it already has a point of that name). "
            "An equipment that cannot is a gap in the model to fix where it is (bind the "
            "point, give it its class), not an error. `only`: the ids of the equipment to "
            "make it on, when the person does not want all. Plenum never applies a "
            "template by itself: run this again after equipment or points are added. Show "
            "the person the dry run first. The points are worked out once their building's "
            "points are published. Dry run unless commit=true."
        ),
    )
    @guard
    def apply_virtual_template(
        template: str,
        building: str | None = None,
        only: list[str] | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.apply_virtual_template(
                conn, template, building, only, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Make a point a template made an ordinary virtual point: the template no "
            "longer changes it and it can be changed with set_virtual_point. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def detach_virtual_point(point: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.detach_virtual_point(conn, point, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Remove a virtual point template. Its points stay, as ordinary virtual points, "
            "unless remove_points=true: then they leave the model too (their samples stay "
            "in the store), refused while another formula reads one. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def remove_virtual_template(
        template: str, remove_points: bool = False, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_virtual_template(
                conn, template, remove_points, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "For each meter marked virtual (a sum of the meters under it), the virtual "
            "points Plenum would make: one for each thing every meter under it measures, "
            "with their sum as its formula. Nothing is made: show them to the person, and "
            "make the ones they confirm with set_virtual_point."
        ),
    )
    @guard
    def virtual_point_proposals(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.virtual_total_proposals(conn, building)

    @server.tool(
        annotations=READ,
        description=(
            "Points over time, read from the data foundation: what the Trends page shows. "
            "`points` are model point ids (at most 24; find them with mechanical, utilities "
            "or virtual_points). `start` and `end` are times (ISO, UTC unless they say "
            "otherwise). `interval` is 'auto' (the shortest that keeps it readable), a number "
            "of seconds (60, 300, 900, 3600, 86400) or 'samples' for every sample as stored "
            "(refused over 20,000). With an interval each value is [time, mean, lowest, "
            "highest, mark]; an on/off point gives its last sample; mark is 'estimated' "
            "(filled by a person) or 'excluded' (no value). `time_zone` (an IANA name) is "
            "where a day starts. Each point also carries the data quality findings against "
            "it in the range. Reads only: it changes nothing. For a long range ask for a "
            "long interval; the answer is one row per interval per point."
        ),
    )
    @guard
    def point_trend(
        points: list[str],
        start: str,
        end: str,
        interval: str = "auto",
        time_zone: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.trend(conn, points, start, end, interval, time_zone).to_dict()

    @server.tool(annotations=READ, description=ask_ops.LIST_DESCRIPTION)
    @guard
    def list_store_tables(tables: list[str] | None = None) -> dict[str, Any]:
        with db() as conn:
            return ask_ops.store_tables(conn, tables).to_dict()

    @server.tool(annotations=READ, description=ask_ops.QUERY_DESCRIPTION)
    @guard
    def query_store(sql: str) -> dict[str, Any]:
        with db() as conn:
            return ask_ops.run_query(conn, sql).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "History import: where it stands. A building's past samples, held by another "
            "system, are sent to a landing table in the data foundation (history_landing) "
            "and copied from there into point_data under the points that claim their source "
            "ids: a point's historian id, as last published. With `building`: how many of "
            "its published points carry a historian id, what waits in the landing table by "
            "month and each month's state (waiting, copied, failed), points that would be "
            "left out and why (left_out), and points with an id and no rows (no_history). "
            "Always: the buildings that could take history, and source ids in the landing "
            "table that no published point claims (unclaimed), which is also a check on "
            "the historian ids. Read this before copy_history."
        ),
    )
    @guard
    def history_status(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.history_status(conn, building).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The columns of the file load_history takes (source_id, ts, value, unit) and "
            "an example. Send the file with upload_table first."
        ),
    )
    @guard
    def history_file_template() -> dict[str, Any]:
        return ops.history_file_template()

    @server.tool(
        annotations=WRITE,
        description=(
            "Send a CSV file of past samples to the landing table: one row a sample, "
            "columns source_id (the id the Plenum point carries as its historian id), ts "
            "(ISO 8601; no offset means UTC), value and optionally unit. `file` is a file "
            "in the uploads folder (upload_table). Nothing reaches point_data by this; "
            "copy_history does that. Loading the same file twice adds nothing. It suits a "
            "building's worth: years of a large site are sent to the landing table by a "
            "sender of the store's own. Dry run unless commit=true: it reads the whole file "
            "and counts."
        ),
    )
    @guard
    def load_history(file: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.load_history(conn, file, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Copy a building's history from the landing table into point_data, a month at "
            "a time: every month that is waiting, or only `month` ('2025-03'). Each row is "
            "written under the published point that claims its source id, marked source = "
            "historian. For each point the copy stops at its first sample of its own, a "
            "number in another unit is converted or the point is left out (left_out says "
            "why), and only what a point does not already have is added, so a repeat is "
            "safe. A dry run counts what the copy would add (`would_add`, also per month): "
            "less than the landing rows when the points already have some of them. "
            "`overlap` counts copied samples that lie at or after a point's first sample "
            "of its own (left by a copy before 0.41.1 on a host not kept in UTC): the "
            "copy of a month takes them out, and a dry run only counts them. "
            "`again=true` takes every month that has rows, copied before or not: use "
            "it after a historian id was put right and the points published. A person "
            "decides this: show the dry run's months and counts first, and a wrong "
            "historian id puts one point's history under another, so check unclaimed and "
            "no_history in history_status before it. Dry run unless commit=true."
        ),
    )
    @guard
    def copy_history(
        building: str, month: str | None = None, again: bool = False, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.copy_history(
                conn, building, month=month, again=again, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Delete a building's rows from the landing table once every month of them has "
            "been copied, so the store does not hold its history twice. What was copied "
            "into point_data stays; rows no point of the building claims are not touched. "
            "It cannot be undone: the rows would have to be sent again. Do it when the "
            "person has looked at the building in Trends. Dry run unless commit=true."
        ),
    )
    @guard
    def clear_history(building: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.clear_history(conn, building, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Take a point's history only from `since` (a UTC time) on: for a point whose "
            "id in the old system meant something else before that date (re-ranged, moved "
            "to other equipment). Leave `since` out to go back to its first sample. It "
            "decides what later copies take; samples already copied are taken out with "
            "remove_history. Dry run unless commit=true."
        ),
    )
    @guard
    def set_history_start(
        point: str, since: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_history_start(
                conn,
                point,
                dt.datetime.fromisoformat(since) if since else None,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a point's imported samples (source = historian) out of point_data: for a "
            "point that was matched to the wrong historian id. Its own samples, and any a "
            "person filled or excluded, stay. Then put its historian id right "
            "(set_historian_id takes a point too), publish the building's points, and "
            "copy_history with again=true while the rows are still in the landing table. "
            "Dry run unless commit=true: it counts."
        ),
    )
    @guard
    def remove_history(point: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_history(conn, point, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The sync sources: systems that already hold samples with their own times (another "
            "historian, a feed) and send them to Plenum, where a device is read by a node and "
            "stamped by Plenum. Each source sends its point list, which shows on Data sources "
            "as groups of points (`connections`, kind sync; `learned_points` lists a group's "
            "points) that are bound like any learned point (`bind_points`). A bound point then "
            "takes the samples the source sends. For each source: its groups, points and bound "
            "points, when it last called (seen_at) and what it says it is (sender), samples "
            "taken and not taken with the last reason (last_refusal), and status: never (it "
            "has not called), ok, or quiet (nothing heard for three of its intervals)."
        ),
    )
    @guard
    def sync_sources() -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            return sync.sync_sources(conn).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "A sync source's points as a tree, one level a call (a source can list a hundred "
            "thousand points). With only `source`: its sites, each with its id, how many "
            "points it lists, how many are bound and how many equipment it has. With `site` "
            "(a site's id from the first call): that site's equipment as the source names "
            'it; "" is the points on no equipment. With `site` and `equip`: the points, each '
            "with the id `bind_points` takes and bound_to when it is in the model. `find` "
            "keeps the points whose name, id or equipment contains the text, at every level; "
            "`unbound` keeps those not yet in the model. An equipment comes with `path`: "
            "where it is inside the site as the source arranges it (a floor, a room, the "
            "equipment it is part of). Give that path back as `place` with `equip` for the "
            "points of that one where two equipment share a name."
        ),
    )
    @guard
    def sync_tree(
        source: str,
        site: str | None = None,
        equip: str | None = None,
        find: str | None = None,
        unbound: bool = False,
        place: list[str] | None = None,
    ) -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            return sync.sync_tree(conn, source, site, equip, find, unbound, place).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The points of a sync source that are in the model: each with its name there and "
            "what it is on, what the source calls it, its site and equipment at the source, "
            "the time of its newest sample received (received_through) and how many samples "
            "it has taken. missing: the source no longer lists it. Up to `limit` (200, at "
            "most 1000) from `offset`; `find` keeps the points whose name, here or at the "
            "source, or whose site or equipment holds that text. `total` counts what "
            "matched and `truncated` says more are left."
        ),
    )
    @guard
    def sync_points(
        source: str, find: str | None = None, offset: int = 0, limit: int = 200
    ) -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            out = sync.sync_points(conn, source).to_dict()
        if find and find.strip():
            text = find.strip().lower()
            out["points"] = [
                row
                for row in out.get("points") or []
                if any(text in str(v).lower() for v in row.values() if isinstance(v, str))
            ]
        return _page(out, "points", offset, limit)

    @server.tool(
        annotations=READ,
        description=(
            "The MQTT sources: brokers Plenum listens to. For each: the broker (host, port, "
            "tls), the name of its login in the credential store (never the login), the "
            "client name Plenum connects under, the topics it subscribes to, the layout its "
            "messages are read by, and what the listener last saw: status (off; no listener: "
            "Plenum is not listening, restart it; connected; not connected, with "
            "last_error), messages heard, unreadable ones with the last reason "
            "(last_unreadable), values of points nobody bound (unbound), samples taken and "
            "not taken. `presets` are the layouts a source can be added with. Its devices and "
            "values are a tree like a sync source's: sync_tree with the source's code, and "
            "bind_points to keep a value's samples."
        ),
    )
    @guard
    def mqtt_sources() -> dict[str, Any]:
        from plenum.ops import mqtt

        with db() as conn:
            return mqtt.mqtt_sources(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add an MQTT source: a broker Plenum listens to. Plenum only subscribes; it never "
            "publishes. `code` is a short name (lowercase letters, digits, dashes) that "
            "starts its points' paths; `host` is the broker's name or address alone. `tls` "
            "(default true) with `port` 8883, or false with 1883, unless a port is given; "
            "a broker with a private certificate needs its CA file, a file on the Plenum host, "
            "which is set on the screen or with `plenum mqtt set --ca-file`, not here. "
            "`credential` names a broker login in the credential store (source kind mqtt): "
            "ask the person to add it there, never take a password here. `layout` is a "
            "preset's name (mqtt_sources lists them: lorawan-uplink, json, value) or a "
            "layout's fields {kind, device_part, values_at, time_at, name_at, group_at}; "
            "a json layout also reads a list of records ({id, value} with an optional "
            "time each) where the values are; "
            "`topics` default to the preset's. `client_id` is the name Plenum connects "
            "under; left out, Plenum makes one. It must not be a name another system uses on "
            "that broker: a broker keeps one connection a name and would disconnect the "
            "other. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def add_mqtt_source(
        code: str,
        host: str,
        label: str | None = None,
        port: int | None = None,
        tls: bool = True,
        topics: list[str] | None = None,
        layout: str | dict[str, Any] = "lorawan-uplink",
        credential: str | None = None,
        client_id: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import mqtt

        with db() as conn:
            return mqtt.add_mqtt_source(
                conn, code, host, label, port, tls, topics, layout, credential, None,
                client_id, by=_who(), commit=commit,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=WRITE,
        description=(
            "Change an MQTT source (`source`: its code); only what is given changes. The "
            'fields are add_mqtt_source\'s. `credential` "" takes the login away. '
            "`discover` false: devices and values not seen before are no longer listed. "
            "`enabled` false: Plenum disconnects from its broker. The listener takes a change "
            "up within seconds. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def set_mqtt_source(
        source: str,
        label: str | None = None,
        host: str | None = None,
        port: int | None = None,
        tls: bool | None = None,
        topics: list[str] | None = None,
        layout: str | dict[str, Any] | None = None,
        credential: str | None = None,
        client_id: str | None = None,
        discover: bool | None = None,
        enabled: bool | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import mqtt

        with db() as conn:
            return mqtt.set_mqtt_source(
                conn, source, label, host, port, tls, topics, layout, credential, None,
                client_id, discover, enabled, by=_who(), commit=commit,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=READ,
        description=(
            "The Haystack sources: servers that already keep history and answer the open "
            "Haystack protocol (a building controller with a Haystack service, another "
            "historian), which Plenum signs in to and reads. Plenum reads only the stored "
            "history of points a person bound, one small request at a time; it never "
            "subscribes to live values and never writes to the server. For each: the "
            "address (uri), the name of its login in the credential store (never the login), "
            "the filter Learn lists by, the tag that groups its points, how often bound "
            "points are read (every_s) and the pause between requests (pause_ms), and what "
            "the reader last saw: status (off; no reader: Plenum is not reading, restart it; "
            "connected; not connected, with last_error), what the server says it is, the "
            "last round (cycle_at, cycle_s, cycle_points), how many bound points are still "
            "catching up (behind), requests and failed ones, samples taken. Its points are a "
            "tree like a sync source's: learn_sync_source with the source's code asks for "
            "its point list, sync_tree shows it, bind_points keeps a point's history."
        ),
    )
    @guard
    def haystack_sources() -> dict[str, Any]:
        from plenum.ops import haystack

        with db() as conn:
            return haystack.haystack_sources(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add a Haystack source: a server Plenum signs in to and reads stored history "
            "from. `code` is a short name (lowercase letters, digits, dashes) that starts "
            "its points' paths; `uri` is where the server's Haystack operations are, such "
            "as https://host/haystack. `credential` names a server login in the credential "
            "store (source kind haystack): ask the person to add it there, never take a "
            "password here, and advise a user of Plenum's own that may only read. `sign_in`: "
            "auto (ask the server; the default), haystack (the protocol's own), station (a "
            "building controller's web sign-in), basic. `learn_filter` is which records "
            "Learn lists (default 'point and his': points that keep history); narrow it on "
            "a large server. `group_tag` says where a point is: with the default (siteRef) "
            "Plenum uses the site, building and floor tags a record carries, and the "
            "folders the server keeps it in when it has none; name other tags, separated "
            "by commas and outermost first, only for a server that uses other names. "
            "`every_s` (default 900) is how often bound points are read "
            "for new history, `pause_ms` (default 250) the pause between two requests: "
            "raise it to go easier on a small controller. A server with a private "
            "certificate needs its CA file, set on the screen or with `plenum haystack set "
            "--ca-file`. Nothing is read until Learn is asked for (learn_sync_source), and "
            "no history until a point is bound. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def add_haystack_source(
        code: str,
        uri: str,
        label: str | None = None,
        credential: str | None = None,
        sign_in: str = "auto",
        learn_filter: str | None = None,
        group_tag: str | None = None,
        every_s: int | None = None,
        pause_ms: int | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import haystack

        with db() as conn:
            return haystack.add_haystack_source(
                conn, code, uri, label, credential, sign_in, None, learn_filter, group_tag,
                every_s, pause_ms, by=_who(), commit=commit,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=WRITE,
        description=(
            "Change a Haystack source (`source`: its code); only what is given changes. The "
            'fields are add_haystack_source\'s. `credential` "" takes the login away. '
            "`enabled` false: Plenum stops reading the server. The reader takes a change up "
            "within seconds. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def set_haystack_source(
        source: str,
        label: str | None = None,
        uri: str | None = None,
        credential: str | None = None,
        sign_in: str | None = None,
        learn_filter: str | None = None,
        group_tag: str | None = None,
        every_s: int | None = None,
        pause_ms: int | None = None,
        enabled: bool | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import haystack

        with db() as conn:
            return haystack.set_haystack_source(
                conn, source, label, uri, credential, sign_in, None, learn_filter, group_tag,
                every_s, pause_ms, enabled, by=_who(), commit=commit,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=READ,
        description=(
            "Try a Haystack source's address and login, and write nothing in Plenum or on "
            "the server: sign in, ask the server what it is, read three of the points Learn "
            "would list and the last day of the first one's history. Five requests to the "
            "server. Answers connected, signed_in_as (the sign-in that worked), server, "
            "points and history, or problems that say why not. An admin's, since it makes "
            "Plenum connect out with a stored login."
        ),
    )
    @guard
    def check_haystack_source(source: str) -> dict[str, Any]:
        from plenum.ops import haystack

        with db() as conn:
            return haystack.check(conn, source).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Plenum's own MQTT broker, for a site whose devices publish over MQTT and that has "
            "no broker: a standard Mosquitto that Plenum runs. Whether it is switched on, its "
            "status (off; not running: nothing of Plenum is running it, restart Plenum; running; "
            "stopped, with error: most often Mosquitto is not installed on the host), the port "
            "devices connect to and whether that is encrypted, the MQTT source that listens to "
            "it (source), and each device login: the topics it may publish to, whether it is "
            "connected, from where, and when it was last seen. A login's password is never here."
        ),
    )
    @guard
    def mqtt_broker() -> dict[str, Any]:
        from plenum.ops import broker

        with db() as conn:
            return broker.broker(conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Switch Plenum's own MQTT broker on or off (`enabled`), or change the port devices "
            "connect to (`port`, 1883 unless set) or the loopback port Plenum itself reads it on "
            "(`local_port`). Plenum starts or stops the broker within seconds; a port change "
            "starts it anew and devices reconnect. Encryption is set on the screen or in a "
            "shell, since it names files on the host. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def set_mqtt_broker(
        enabled: bool | None = None,
        port: int | None = None,
        local_port: int | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import broker

        with db() as conn:
            return broker.set_broker(
                conn, enabled, port, local_port, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "A login to Plenum's own MQTT broker for one device, gateway or system that "
            "publishes. `name`: lowercase letters, digits, _ . -. `topics`: what it may publish "
            "to, with + and # as in a subscription (left out: devices/<name>/#). It can read "
            "nothing. Committed, the result carries the login's `password` ONCE: show it to the "
            "person to enter in the device, and do not keep it. Plenum stores only its hash. "
            "An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def add_broker_login(
        name: str,
        topics: list[str] | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import broker

        with db() as conn:
            return broker.add_broker_login(
                conn, name, topics, note, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Change a login of Plenum's own MQTT broker; only what is given changes. `topics`: "
            "what it may publish to. `enabled` false: the broker turns it away and closes its "
            "connections. `new_password` true: a new password, returned ONCE in `password` "
            "(the old one stops working). An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def set_broker_login(
        name: str,
        topics: list[str] | None = None,
        enabled: bool | None = None,
        note: str | None = None,
        new_password: bool = False,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import broker

        with db() as conn:
            return broker.set_broker_login(
                conn, name, topics, enabled, note, new_password, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a login of Plenum's own MQTT broker away: the broker turns it away from then "
            "on and closes its connections. What it sent stays. An admin's. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def remove_broker_login(name: str, commit: bool = False) -> dict[str, Any]:
        from plenum.ops import broker

        with db() as conn:
            return broker.remove_broker_login(conn, name, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add an MQTT source that listens to Plenum's own broker: add_mqtt_source with the "
            "broker's address, port and Plenum's own login filled in. `code` and `label` name "
            "the source; `topics` are what to listen to (left out: everything); `layout` says "
            "how the messages are read, as for any MQTT source (mqtt_sources lists the "
            "presets). The broker must have been switched on once. An admin's. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def add_broker_source(
        code: str,
        label: str | None = None,
        topics: list[str] | None = None,
        layout: str | dict[str, Any] = "json",
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import broker

        with db() as conn:
            return broker.add_broker_source(
                conn, code, label, topics, layout, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add a sync source: a system that will send Plenum its points and their samples. "
            "`code` is a short name (lowercase letters, digits, dashes) that starts its "
            "points' paths; `label` is what people call it. Committed, the result carries the "
            "source's token ONCE: show it to the person to put in the sender with Plenum's "
            "address, and do not keep it. Plenum stores only its hash. An admin's. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def add_sync_source(
        code: str, label: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            return sync.add_sync_source(conn, code, label, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say which one project (database, tenant) at the source system a sync source is "
            "for (`source`: its code; `scope`: the project's name there, exactly; empty for "
            "any). A system may hold several projects and its sender can run in each: with "
            "this set, Plenum takes a point list and samples only from a sender that says it "
            "runs in this one. sync_sources shows it as `scope`, and what was refused as "
            "last_refusal. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def set_sync_source(
        source: str, scope: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            return sync.set_sync_source(conn, source, scope, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Learn: ask a sync source for its point list (`source`: its code). Plenum does not "
            "reach into the source: the sender is told at its next call and sends the list, "
            "usually within minutes. sync_sources then shows points_asked_at (set while the "
            "ask waits), points_at (when the last whole list ended) and listed (how many "
            "points it had). Use it when the source has new points. For a Haystack source "
            "(via = haystack) Plenum's own reader does the asking: one read of the source's "
            "filter, within seconds. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def learn_sync_source(source: str, commit: bool = False) -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            return sync.ask_points(conn, source, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Where bringing in past data stands for a sync source (`source`: its code; none: "
            "the requests of every source). `sites`: each site of the source with `ready`, "
            "the points that take past data from it (published points whose historian id is "
            "one of the source's ids: binding a source's point fills that in), and "
            "`sent_from`, how far back they have all been sent. `requests`, newest first: "
            "each with its state (waiting: the source's sender has not picked it up yet; "
            "sending; done; stopped: an error, see `error`, retry_past_data takes it up; "
            "cancelled), its months newest first (waiting, sending, sent: in the landing "
            "table and waiting for the copy, copied, skipped, failed), the rows the sender "
            "wrote and the samples added to point data. Read this before bring_in_past_data. "
            "Lists the newest `limit` requests (10, at most 100) from `offset`, each with its "
            "counts (`months_all`, `months_done`) and no month list; `months=true` adds each "
            "request's months, which is long for years of history, so ask for it with a "
            "small `limit` when a request has stopped. `total` counts the requests and "
            "`truncated` says older ones are left."
        ),
    )
    @guard
    def past_data(
        source: str | None = None, months: bool = False, offset: int = 0, limit: int = 10
    ) -> dict[str, Any]:
        from plenum.ops import past

        with db() as conn:
            out = past.past_data(conn, source).to_dict()
        _page(out, "requests", offset, limit, most=100)
        if not months:
            for request in out["requests"]:
                request.pop("months", None)
        return out

    @server.tool(
        annotations=WRITE,
        description=(
            "Bring in past data: ask a sync source for the history it holds from before "
            "Plenum had it. `site`: one site (its name or id in past_data), or none for every "
            "site with points ready. `since`: the first month wanted ('2024-01'; two years "
            "back when not given). Plenum holds the request; the source's sender picks it up "
            "at its next call, sends a month at a time, newest first, to the landing table in "
            "the store, and Plenum copies each month to the points as it arrives (as "
            "copy_history does), so nobody runs anything at the source. Only points that know "
            "where their past data comes from are asked for: published, with a historian id "
            "that is one of the source's ids. A point sent before is sent only for months "
            "further back, unless `again=true` (after a historian id was put right). It sets "
            "the source system reading for a long time (hours for years of a large site), so "
            "a person decides: show the dry run's sites, points and months first. Progress: "
            "past_data. Needs a sender that takes these requests and has its store settings. "
            "An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def bring_in_past_data(
        source: str,
        site: str | None = None,
        since: str | None = None,
        again: bool = False,
        commit: bool = False,
    ) -> dict[str, Any]:
        from plenum.ops import past

        with db() as conn:
            return past.ask_past(
                conn, source, site, since, again, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Stop a request for past data (`request`: its id in past_data). Months not yet "
            "sent are not sent; what was copied into point data stays, and a month the "
            "sender is in the middle of is still copied when it ends. An admin's. Dry run "
            "unless commit=true."
        ),
    )
    @guard
    def cancel_past_data(request: str, commit: bool = False) -> dict[str, Any]:
        from plenum.ops import past

        with db() as conn:
            return past.cancel_past(conn, request, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Take up a request for past data that stopped on an error (`request`: its id in "
            "past_data, state stopped): the month that failed is sent, or copied, again and "
            "the rest follows. Read the request's `error` first and put its cause right (the "
            "sender's store settings, the store itself). An admin's. Dry run unless "
            "commit=true."
        ),
    )
    @guard
    def retry_past_data(request: str, commit: bool = False) -> dict[str, Any]:
        from plenum.ops import past

        with db() as conn:
            return past.retry_past(conn, request, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "A new token for a sync source (`source`: its code). Its earlier token stops "
            "working at once, so the sender sends nothing until it is given the new one: use "
            "this when a token was lost or seen by someone who should not have it. Committed, "
            "the result carries the token ONCE. An admin's. Dry run unless commit=true."
        ),
    )
    @guard
    def renew_sync_token(source: str, commit: bool = False) -> dict[str, Any]:
        from plenum.ops import sync

        with db() as conn:
            return sync.renew_sync_token(conn, source, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Which adjustment each stretch of a point's samples in the data foundation was "
            "sent under, the corrections made to them, and whether there is anything to "
            "correct (can_correct, why_not). Read this after adjust_point and a publish, "
            "before correct_point_history. `point` is the model point's id."
        ),
    )
    @guard
    def point_history(point: str) -> dict[str, Any]:
        with db() as conn:
            return ops.point_history(conn, point).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Rewrite a point's samples already in the data foundation to its present "
            "adjustment: every stretch that was sent under another setting, from `since` "
            "(a UTC time) or from the first sample. Use it after adjust_point and a publish "
            "of the building's points, when the earlier samples were wrong too (a meter a "
            "factor of ten out since it was bound). What was first sent is kept in "
            "point_data_measured and the correction can be undone. Refused while samples in "
            "the range are filled or excluded. A person decides this: show the dry run's "
            "count first. Dry run unless commit=true."
        ),
    )
    @guard
    def correct_point_history(
        point: str, since: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.correct_history(
                conn,
                point,
                since=dt.datetime.fromisoformat(since) if since else None,
                by=_who(),
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a correct_point_history back: the samples read again as they were sent. "
            "Only a point's newest correction can be undone; its id is in point_history. "
            "Dry run unless commit=true."
        ),
    )
    @guard
    def undo_point_history(correction: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.undo_history(conn, correction, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say where an equipment's point physically is: the room a VAV's zone temperature "
            "sensor hangs in, when the VAV feeds several rooms (Brick: the point isPointOf that "
            "room too). The point stays the equipment's. `point` is the model point's id (names "
            "repeat: every VAV has a Zone Air Temperature Sensor). located_in=null clears it. "
            "Most points have none, and that is right. Dry run unless commit=true."
        ),
    )
    @guard
    def set_point_location(
        point: str, located_in: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_point_location(
                conn, point, located_in, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Points whose class says less than their names do, which the Brick check cannot "
            "catch (a valid but too general class passes it). Two kinds: 'valve on its "
            "equipment' (a valve point on a VAV or AHU instead of on a Reheat / Chilled Water / "
            "Hot Water Valve that is part of it; `suggest` is the class the words name, fix "
            "with move_points and new_part) and 'name and class disagree' (the device's name "
            "says flow, the class says valve). `building` narrows it. Reads only. Run it "
            "after binding a building's points and before fault rules read them. A point a "
            "person left as it is is not listed (`left` counts them). In the web app these "
            "are the 'Wrong type' lines on the Point check page (0.46.1; under Needs "
            "attention on Data integration's Points tab before)."
        ),
    )
    @guard
    def too_general(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.too_general(conn, building).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Hand points to another owner, in one go. Each move is {point: <model point id>, "
            "to: <equipment, space, loop or system>} or {point, new_part: {name, brick_class}}: "
            "the point goes to a part of its own equipment, made when it has no part of that "
            "name yet. Brick says what a valve controls on the VALVE: a reheat box's "
            "Valve Position Command belongs on a Reheat Valve that is part of the box, a "
            "chilled water coil's on a Chilled Water Valve part of the AHU. The point keeps "
            "its id, binding and history. All or nothing. Dry run unless commit=true."
        ),
    )
    @guard
    def move_points(moves: list[dict[str, Any]], commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.move_points(conn, moves, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Setpoints a reader cannot pair with their sensor on its own (0.44.0): no link "
            "says which sensor a setpoint is the target for, and its owner has more than one "
            "sensor that fits it equally well: same quantity and as many words of its class "
            "in common (a chilled water loop with remote differential pressure sensors 1A "
            "and 1B and a setpoint for each). A setpoint that one sensor fits best is not "
            "listed: that pair is clear. A zone's temperature setpoint (occupied or "
            "unoccupied, heating or cooling, by Brick class) is never offered a discharge or "
            "supply air temperature sensor, and when its owner, or the spaces it feeds, has "
            "exactly one Zone Air Temperature Sensor, that is the suggestion (0.45.3). "
            "Otherwise `suggest` is set when the names pair them (same qualifier). Compact by "
            "default: counts (checked, linked, to_link, suggested) and per finding "
            "setpoint_id, setpoint, owner, suggest (the sensor's id, or null) and how many "
            "candidates; detail=true gives each finding's building, class and candidate "
            "sensors with ids and names (narrow it with `building`). Link the suggested ones "
            "with link_setpoints [{setpoint: setpoint_id, sensor: suggest}]. Reads only. In "
            "the web app these are the 'Setpoint not matched' lines on the Point check page, "
            "where linking is called matching (0.46.1; under Needs attention on Data "
            "integration's Points tab before)."
        ),
    )
    @guard
    def setpoints_to_link(building: str | None = None, detail: bool = False) -> dict[str, Any]:
        with db() as conn:
            r = ops.setpoints_to_link(conn, building)
            return r.to_dict() if detail else r.compact()

    @server.tool(
        annotations=READ,
        description=(
            "The setpoints that say which sensor they are for (0.45.3): one row per link, "
            "with setpoint_id, setpoint, owner, building, sensor_id, sensor and the "
            "sensor's owner. Take one away with unlink_setpoint. `building` narrows it. "
            "The web app lists these as Matched, with Unmatch. Reads only."
        ),
    )
    @guard
    def setpoint_links(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.setpoint_links(conn, building).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say which sensor each setpoint is the target for: pairs [{setpoint, sensor}], "
            "model point ids or names. Stored as sensor hasSetpoint setpoint (ASHRAE 223), "
            "published on the setpoint's row of the store's point table as setpoint_for_id, "
            "and exported to 223. A setpoint is for one sensor; a sensor can have several "
            "(heating, cooling). Both must measure the same kind of quantity. All or nothing. "
            "Compact by default: how many, the first 20 pairs as 'setpoint -> sensor', and "
            "how many more; detail=true lists every pair. Dry run unless commit=true."
        ),
    )
    @guard
    def link_setpoints(
        pairs: list[dict[str, str]], commit: bool = False, detail: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            r = ops.link_setpoints(conn, pairs, by=_who(), commit=commit)
            return r.to_dict() if detail else r.compact()

    @server.tool(
        annotations=WRITE,
        description=(
            "Take away the link that says which sensor a setpoint is for (link_setpoints made "
            "it; the web app calls this Unmatch). Dry run unless commit=true."
        ),
    )
    @guard
    def unlink_setpoint(setpoint: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.unlink_setpoint(conn, setpoint, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "What wants a person on a building's points, as one list (the Point check page, "
            "0.46.1; Needs attention on Data integration's Points tab before): 'type' (may be "
            "the wrong type: "
            "too_general's findings), 'setpoint' (a setpoint not matched to a sensor: "
            "setpoints_to_link's) and 'unit' (a number point with no unit that nobody said "
            "has none and whose class is not a count). Alike lines are grouped: each group "
            "has its kind, how many, the first line's sentence (`text`) and fix (`ask`), "
            "the suggestion (type: a class or a valve part; unit: the unit and why), every "
            "point id, and for setpoints each one's suggested sensor id (`sensors`). A "
            "unit is suggested only when nearly all "
            "points of the same class on the same kind of owner, or else of the same Brick "
            "quantity, already carry it. Fix with move_points / set_points(brick_class), "
            "link_setpoints, set_points(unit) or set_points(no_unit=true). `counts`, "
            "`not_asked` (counts by nature, never asked) and `left` (answered as they are). "
            "Reads only."
        ),
    )
    @guard
    def needs_attention(building: str | None = None) -> dict[str, Any]:
        with db() as conn:
            r = ops.needs_attention(conn, building)
            return {
                "ok": r.ok,
                "counts": r.counts,
                "not_asked": r.not_asked,
                "left": len(r.left),
                "matched": len(r.matched),
                "groups": [
                    {
                        "kind": g.kind,
                        "count": len(g.lines),
                        "text": g.lines[0].text,
                        "ask": g.lines[0].ask,
                        "suggest": None if g.kind == "setpoint" else g.lines[0].suggest,
                        "points": [x.point_id for x in g.lines],
                        # setpoint: each point's suggested sensor id, in the same order
                        **(
                            {"sensors": [x.suggest["id"] if x.suggest else None for x in g.lines]}
                            if g.kind == "setpoint"
                            else {}
                        ),
                    }
                    for g in r.groups
                ],
                "problems": r.problems,
            }

    @server.tool(
        annotations=WRITE,
        description=(
            "Add a loop or a system (a Brick Collection class): a Chilled Water Loop, Hot Water "
            "Loop or Air Loop is the set of equipment on one circuit; a system (Chilled Water "
            "System, Heat Recovery Hot Water System) is what loops belong to — `part_of` puts a "
            "loop under its system. Equipment goes on a loop with relate(subject=the loop, "
            "object=the equipment, predicate='hasPart'). Dry run unless commit=true."
        ),
    )
    @guard
    def add_collection(
        name: str,
        brick_class: str,
        part_of: str | None = None,
        located_in: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_collection(
                conn, name, brick_class, part_of, located_in, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Add an equipment. `part_of` makes it a part of another equipment (a chiller of a "
            "plant); `fed_by` puts it downstream of one (an AHU of a plant); neither makes it "
            "top-level. `on` lists the loops it is on — what it is fed with (a reheat box: the "
            "hot water loop and its air loop). `located_in` is its building (always give it; a "
            "floor or room in the building is finer) — where it is, not what it serves. An "
            "existing equipment or loop may be named 'Building/Name'; a bare name several "
            "buildings have means the one in located_in's building. metered_only=true is for "
            "what a "
            "meter measures that is not mechanical equipment (an MRI, a transformer, a breaker "
            "panel): it shows in Utilities, not in Mechanical, and takes no "
            "part_of, fed_by or on. Dry run unless commit=true."
        ),
    )
    @guard
    def add_equipment(
        name: str,
        brick_class: str = "brick:Equipment",
        part_of: str | None = None,
        fed_by: str | None = None,
        located_in: str | None = None,
        on: list[str] | None = None,
        note: str | None = None,
        commit: bool = False,
        metered_only: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_equipment(
                conn, name, brick_class, part_of, fed_by, located_in, on,
                by=_who(), note=note, commit=commit, metered_only=metered_only,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=WRITE,
        description=(
            "Build equipment from a table in one step — the way to add more than a handful. "
            "`file` (a CSV or .xlsx the operator dropped in) or `rows` (a list of "
            "{column: value}, for a table pasted into the chat). Columns, found by header: "
            "name, type, historian_id, located_in, part_of, fed_by, on (loops), feeds (rooms "
            "or equipment), exhaust_name, exhaust_type, exhaust_feeds, exhaust_historian_id; "
            "`columns`={column: header} for any named otherwise. fed_by, on, feeds and "
            "exhaust_feeds take several values separated by ';'. `types` says what a type "
            "value means, once for every row that says it ({'VAV': "
            "'brick:Variable_Air_Volume_Box_With_Reheat'}) — it is remembered. `defaults` "
            "fills blank cells ({'located_in': 'Main Building'}). A supply box with an exhaust "
            "box: exhaust_name (or `exhaust_prefixes`={'VAV-': 'EAV-'} to name it from the "
            "row) makes the partner, fed by the rooms the row feeds and feeding exhaust_feeds. "
            "The result counts every row against the whole table (ready, created, updated, "
            "links, by_type), lists each `unresolved_types` value once with the classes it "
            "might mean, and pages `rows` problem rows first (`show`, `offset`). Nothing is "
            "written unless every row is clean. A row whose equipment is already in that "
            "building is not made twice: missing links and a missing Historian ID are added. "
            "A column headed with a fact's key or label (model_number, Manufacturer, Asset "
            "tag, Control: attribute_defs('brick:Equipment') lists them) is recorded on the "
            "row's equipment, typed by its definition; `columns` may name one "
            "({'model_number': 'Model #'}) and `defaults` may give one for every row. `source` "
            "is a short code for where those facts come from (cmms, tab-report-2015): they "
            "are recorded as that source's, not as the operator's word, so always give it "
            "when the table came from a system or a document. Run a table again with a "
            "changed value and the fact is changed. An exhaust partner with facts of its own "
            "gets a row of its own. "
            "A dry run returns `plan`, an id for the table as it was read: build it with "
            "plan=<id>, commit=true and nothing else — never send the rows a second time. "
            "plan=<id> without commit, plus `columns`, `types`, `defaults` or "
            "`exhaust_prefixes`, answers what the dry run was missing and shows it again. A "
            "plan lasts 24 hours and is built once. Dry run unless commit=true."
        ),
    )
    @guard
    def import_equipment(
        file: str | None = None,
        rows: list[dict[str, Any]] | None = None,
        columns: dict[str, str] | None = None,
        types: dict[str, str] | None = None,
        defaults: dict[str, str] | None = None,
        exhaust_prefixes: dict[str, str] | None = None,
        show: int = 25,
        offset: int = 0,
        note: str | None = None,
        commit: bool = False,
        plan: str | None = None,
        source: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.import_equipment(
                conn, file, rows, columns, types, defaults, exhaust_prefixes,
                by=_who(), note=note, commit=commit, show=show, offset=offset, plan=plan,
                source=source,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=READ,
        description=(
            "The equipment table's columns, what each means, and a two-row example CSV — give "
            "it to an operator who wants to fill in their equipment and drop the file back in."
        ),
    )
    @guard
    def equipment_table_template() -> dict[str, Any]:
        return ops.equipment_table_template()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Remove an equipment, a loop or a system ('Building/Name' or an id). An equipment's "
            "points go with it; its parts, what it fed and what was on the loop stay, without "
            "that link — the result's `before.links` says how many links go. Not undone: show "
            "the dry run first. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_equipment(
        target: str, note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_mechanical(
                conn, target, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Change an equipment's Brick class or where it physically is "
            "(clear_location=true for nowhere). Dry run unless commit=true."
        ),
    )
    @guard
    def set_equipment(
        target: str,
        brick_class: str | None = None,
        located_in: str | None = None,
        clear_location: bool = False,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_equipment(
                conn, target, brick_class, located_in, clear_location,
                by=_who(), note=note, commit=commit,
            ).to_dict()  # fmt: skip

    @server.tool(
        annotations=WRITE,
        description=(
            "Link. `subject feeds object`: equipment to equipment, equipment to a space (a VAV "
            "feeds one room or several), or a space to equipment (a room feeds its exhaust box); "
            "never space to space. `subject hasPart object`: an equipment and its part (one "
            "whole), a loop and an equipment on it (an equipment may be on several loops), or a "
            "system and its loop — always say hasPart: what a plant, a loop or a system groups "
            "is stored as rec:includes, which is how Brick says it. `medium`, on a feeds link "
            "only and only when the person or a document says it: what flows along the link, a "
            "medium of ASHRAE 223 (Fluid-Air, or its label air; s223_mediums lists them). A "
            "meter is refused at either end: link a meter with meter_link (Utilities). Dry "
            "run unless commit=true."
        ),
    )
    @guard
    def relate(
        subject: str,
        object: str,
        predicate: str = "feeds",
        note: str | None = None,
        commit: bool = False,
        medium: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.relate(
                conn,
                subject,
                predicate,
                object,
                by=_who(),
                note=note,
                commit=commit,
                medium=medium,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Join a loop to the loop that supplies it: a building's chilled or hot water loop "
            "to a campus (district) loop. Brick joins two loops through equipment on both, never "
            "a loop feeding a loop: `via` is that equipment, a heat exchanger, or where the "
            "campus water enters directly, the building's pumps or valve (one or more names). "
            "It is put on both loops. Put the campus loop on the site (add_collection "
            "located_in the site), not in a building, and each plant's equipment on it. Never "
            "make a placeholder 'connection' or 'loop piping' equipment. Which loop supplies "
            "which is worked out from what is on them (the side with the chillers or plant); "
            "the result notes when it reads the other way. `direction` states it instead and "
            "is stored: 'supplied_by' (loop takes water from the other), 'supplies', or "
            "'both' (a building with its own plant that feeds the campus loop and takes from "
            "it); leave it out to have it worked out. Only state what the person says. Water "
            "loops only. Dry run unless commit=true."
        ),
    )
    @guard
    def connect_loops(
        loop: str,
        supplied_by: str,
        via: list[str],
        direction: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.connect_loops(
                conn,
                loop,
                supplied_by,
                via,
                by=_who(),
                note=note,
                commit=commit,
                direction=direction,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Take an equipment out of service, or put it back: set_service(target, status="
            "'out_of_service'|'in_service', date='YYYY-MM-DD' (today when left out), note). Its "
            "parts follow unless include_parts=false; a meter takes it too. Out of service, its "
            "points are no longer read from their devices (the device stays, for other "
            "equipment), nothing they send from that day goes to the data foundation, data "
            "quality and Home stop asking about it, Mechanical hides it unless shown, and the "
            "published equipment and point rows say so with the day. History already stored "
            "stays readable. The dry run lists every equipment that changes and its points. "
            "Only on the person's word. Dry run unless commit=true."
        ),
    )
    @guard
    def set_service(
        target: str,
        status: str,
        date: str | None = None,
        note: str | None = None,
        include_parts: bool = True,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_service(
                conn, target, status, date, note, include_parts, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say which way the water goes between two loops already joined with "
            "connect_loops: set_loop_direction(loop, other, direction). direction is "
            "'supplied_by' (loop takes its water from other), 'supplies' (the other way), "
            "'both' (each supplies the other) or 'worked_out' to take the statement away "
            "and let Plenum work it out again. A stated direction wins over what Plenum works "
            "out, everywhere: Mechanical, its diagrams, the building's edge and the published "
            "loop table (supply_stated, supply_both_ways). Only state what the person says. "
            "Dry run unless commit=true."
        ),
    )
    @guard
    def set_loop_direction(
        loop: str,
        other: str,
        direction: str = "worked_out",
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_loop_direction(
                conn, loop, other, direction, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Say what flows along one existing `subject feeds object` link: `medium` is a medium "
            "of ASHRAE 223 by its name (Fluid-Air, Water-ChilledWater, Water-HotWater, "
            "Water-Steam) or its label (air, chilled water); s223_mediums lists them. Leave "
            "`medium` out to take it away. Record only what the person or a document says: "
            "never work a medium out from names or classes. The published serves table carries "
            "it where every link of a chain has the same one. Dry run unless commit=true."
        ),
    )
    @guard
    def set_medium(
        subject: str,
        object: str,
        medium: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_medium(
                conn, subject, object, medium, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Make an HVAC zone (Brick/REC HVACZone) from a supply box and its exhaust partner: "
            "supply feeds the zone, the zone feeds exhaust, the zone has the rooms as parts. "
            "`supply` and `exhaust` are box names (Building/Name where a name repeats). With no "
            "`rooms` the zone takes the rooms the boxes are linked to today; either way the "
            "boxes' own room links are removed, so the rooms are listed once. `name` defaults "
            "to the box's number (VAV-421 -> Zone 421). It is placed on the floor its rooms "
            "share (the building, across floors), or `on`. Dry run unless commit=true."
        ),
    )
    @guard
    def add_zone(
        supply: list[str] | None = None,
        exhaust: list[str] | None = None,
        name: str | None = None,
        rooms: list[str] | None = None,
        on: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_zone(
                conn, name, supply, exhaust, rooms, on, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "add_zone for many at once: `rows` is a list of {supply, exhaust, name?, rooms?, "
            "on?} (supply and exhaust: a box name or a list of them). All of them or none: "
            "any problem is listed by row and nothing is written. Returns how many zones, "
            "room links and replaced box-to-room links; the medium on a box's room links "
            "moves to its zone link (medium_kept counts them; notes name a box whose room "
            "links disagreed). Dry run unless commit=true: always "
            "show the dry run's counts first."
        ),
    )
    @guard
    def add_zones(
        rows: list[dict[str, Any]], note: str | None = None, commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_zones(conn, rows, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take an HVAC zone away. Its supply boxes feed its rooms directly again and its "
            "rooms feed its exhaust boxes, with the medium the zone's links had: no link is "
            "lost. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_zone(zone: str, note: str | None = None, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_zone(conn, zone, by=_who(), note=note, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description="Take one feeds or hasPart link away; neither end is removed. "
        "Dry run unless commit=true.",
    )
    @guard
    def unrelate(
        subject: str,
        object: str,
        predicate: str = "feeds",
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.unrelate(
                conn, subject, predicate, object, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(annotations=READ, description="Locations the operator removed, for restore.")
    @guard
    def removed_locations() -> dict[str, Any]:
        with db() as conn:
            return ops.removed(conn).to_dict()

    @server.tool(annotations=READ, description="The most recent committed loads, newest first.")
    @guard
    def load_runs(limit: int = 20) -> dict[str, Any]:
        with db() as conn:
            return ops.load_runs(conn, limit=limit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Locations a source stopped listing that nobody has answered yet: a load flags "
            "one when its file covers the place and does not list it. Nothing is hidden or "
            "removed by a flag; it holds the place's spatial area back from publishing until "
            "answered. Each says which load flagged it (`run`, with its file); `runs` counts "
            "them by load. Narrow to a `source`, a `run` or a place (`under`)."
        ),
    )
    @guard
    def missing_locations(
        source: str | None = None,
        run: int | None = None,
        under: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.missing_locations(
                conn, source=source, run=run, under=under, limit=limit, offset=offset
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Answer missing flags: the locations are still there, the file that was loaded "
            "was not the whole list. Takes the flags off and keeps who said so and why. Say "
            "which: the load that set them (`run`: every flag of that load, the way to undo "
            "a partial file loaded as a full list), chosen locations (`ids`), or a place "
            "(`under`). Only call this with what the operator actually said; put their "
            "reason in `note`. To retire a location the source really dropped, use "
            "remove_location: that answers its flag too. Dry run unless commit=true."
        ),
    )
    @guard
    def review_missing(
        run: int | None = None,
        ids: list[str] | None = None,
        under: str | None = None,
        source: str | None = None,
        decision: str = "still_there",
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.review_missing(
                conn,
                decision=decision,
                run=run,
                ids=ids,
                under=under,
                source=source,
                by=_who(),
                note=note,
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description="The completeness check registry: code, stage, severity, what closes each.",
    )
    @guard
    def checks() -> list[dict[str, str]]:
        return _checks()

    # --- tools: source onboarding (proposals) ----------------------

    @server.tool(
        annotations=READ,
        description=(
            "Sniff a CSV export: encoding, delimiter, where the header row is, each column's "
            "type, distinct count, uniqueness and sample values, and which known mapping "
            "presets fit the header. Reads only."
        ),
    )
    @guard
    def inspect_source(file: str) -> dict[str, Any]:
        with db() as conn:
            return ops.inspect_source(file, conn).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Propose a mapping for an export under `scope` (a draft name): a column role per "
            "column, one room_type proposal (REC class + ASHRAE 170 space type) per room-type "
            "value, and any "
            "preset that fits — from learned aliases, the shipped vocabulary, value shape and "
            "preset fingerprints. Returns the proposal groups plus `unclassified_columns` and "
            "`unclassified_values` for you to fill with `propose`. Rerunning supersedes "
            "pending proposals; decisions stand."
        ),
    )
    @guard_direct
    def propose_mapping(file: str, scope: str, source_system: str = "csv") -> dict[str, Any]:
        with db() as conn:
            return ops.propose_mapping(conn, file, scope, source_system).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Write one proposal of your own (method 'agent'): kind column_role with subject "
            "{column} and proposed {role} (an `attribute` is kept with provenance on the "
            "lowest level it varies at - building, level or room - so an address on a rooms "
            "export lands on the building, not on every room); room_type with subject "
            "{column, value} and "
            "proposed {class: 'rec:...', space_type: code-or-null} (one decision per "
            "room-type value; use rec:Room when REC has no fitting class; codes and classes "
            "from the vocabulary tool). Say what you saw in `evidence`. It is pending until "
            "the operator decides; nothing proposed this way auto-applies."
        ),
    )
    @guard_direct
    def propose(
        scope: str,
        kind: str,
        subject: dict[str, Any],
        proposed: dict[str, Any],
        evidence: dict[str, Any] | None = None,
        confidence: float = 0.75,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.propose(conn, scope, kind, subject, proposed, _who(), evidence, confidence)

    @server.tool(
        annotations=READ,
        description=(
            "Proposals in a scope collapsed into review groups (same kind, method and "
            "proposed value): present each group to the operator as one decision. With no "
            "scope: every scope that has something pending, newest first, each with `draft` "
            "(a mapping draft's open questions about one file's columns and values: nothing "
            "in the model waits on them; discard_draft closes a draft that will not be built) "
            "and `disagreements` (a source that now says something else than an operator's "
            "edit: those are the ones to decide, and the ones Home counts)."
        ),
    )
    @guard
    def proposals(
        scope: str | None = None, status: str = "pending", kind: str | None = None
    ) -> dict[str, Any]:
        with db() as conn:
            if not scope:
                return ops.pending_scopes(conn).to_dict()
            return ops.proposals(conn, scope, status, kind).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Close a mapping draft that will not be built (the file was loaded another way, or "
            "given up): the draft's pending proposals are marked superseded. Not a rejection — "
            "nothing is learned from it, so do this, never `decide reject`, to clear a draft. "
            "Decisions already made in the scope and any mapping saved from it stay; a "
            "source's disagreements in the scope are kept for a decision (`kept`). Dry run "
            "unless commit=true; commit only on the operator's go."
        ),
    )
    @guard
    def discard_draft(scope: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.discard_draft(conn, scope, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Record the operator's decision on a group (`group_key`) or on specific `ids`: "
            "accept, correct (with `value`, the replacement proposed dict) or reject. Only "
            "call this with what the operator actually said. Accepted and corrected values "
            "teach the alias dictionary."
        ),
    )
    @guard_direct
    def decide(
        decision: str,
        group_key: str | None = None,
        ids: list[int] | None = None,
        value: dict[str, Any] | None = None,
        scope: str | None = None,
        by: str | None = None,
        note: str | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.decide(conn, decision, group_key, ids, value, scope, by, note).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Assemble the mapping TOML from a scope's decisions (an accepted preset wins). "
            "Dry run returns the TOML and any problems; with commit=true and a `name` it is "
            "saved and usable as `mapping` in load_locations. Pass `file` so skip_rows and "
            "encoding are detected and so each `attribute` column lands on the right level: "
            "a value constant within a building code goes on the building, within a floor on "
            "the level, otherwise on the room (reported in `notes`)."
        ),
    )
    @guard
    def build_mapping(
        scope: str,
        name: str | None = None,
        source_system: str = "csv",
        file: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.build_mapping(conn, scope, name, source_system, file, commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "The values a proposal may use: column roles, ASHRAE 170 space-type codes, and "
            "the REC location classes the model knows. Read before proposing."
        ),
    )
    @guard
    def vocabulary() -> dict[str, Any]:
        with db() as conn:
            return ops.vocabulary(conn).to_dict()

    @server.tool(annotations=READ, description="Saved mappings and package presets, by name.")
    @guard
    def mappings() -> dict[str, Any]:
        with db() as conn:
            return ops.mappings(conn).to_dict()

    # --- acquisition: nodes, connections, learned points, binding ---------

    @server.tool(
        annotations=READ,
        description=(
            "Acquisition nodes (VOLTTRON instances) with health: connections, bound points, "
            "last sample, samples in the last 24h, and `config`: whether the node holds the "
            "device configs Plenum wants it to poll (never: it has not asked, so its sync "
            "service is not running | current | behind: it has not applied the latest yet, "
            "normally under a minute | error, with `config_error`). A node fetches its configs "
            "itself; nothing is pushed by hand. Bound points that are not sampling: look here."
        ),
    )
    @guard
    def nodes() -> dict[str, Any]:
        with db() as conn:
            return ops.nodes(conn).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Connections (devices as the acquisition layer reaches them), optionally for one "
            "node or one group: address, poll interval, learned and bound point counts, last "
            "sample, and status (unknown | ok | fail | disabled, with why and since when — from "
            "polling when the device has bound points, else from its last ping or learn). This "
            "is the Data sources page. For which devices a building has and which rooms each "
            "serves, as published, read the tables `device` and `device_serves` with "
            "query_store."
        ),
    )
    @guard
    def connections(node: str | None = None, group: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.connections(conn, node, group).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Read a device list the operator dropped in (a CSV path) without writing anything. "
            "Plenum's own format is name,address,group,vendor,model,notes (address = the "
            "bacnet:// URI); a BACnet device table export or a Haystack connector export is "
            "mapped into it automatically; anything else is mapped by `columns` ({'name': "
            "'Device', 'address': 'IP', ...}) — propose a map from the header, show it, let the "
            "operator "
            "correct it. Returns the layout, the mapping used, every device's name and "
            "bacnet:// address and device path (first 50; pass prefix to see full paths — "
            "'/' and spaces in names become '_' in the path, the label keeps them), the networks "
            "and which router serves each, rows skipped and problems. Show it as the list of "
            "what would be created, then import_devices with the same columns."
        ),
    )
    @guard
    def inspect_device_list(
        file: str, columns: dict[str, str] | None = None, prefix: str | None = None
    ) -> dict[str, Any]:
        from plenum.connectors.device_list import inspect_device_list as _inspect

        return _inspect(file, columns=columns, prefix=prefix)

    @server.tool(
        annotations=WRITE,
        description=(
            "Put a table file in the uploads folder from its text, so a device list, a bind "
            "table or an equipment table you built does not need a person to drop it in. "
            "name: the file's name, ending .csv, .tsv or .txt (other characters become '_'); "
            "text: the whole file, header row first. Returns `path`: pass it as `file` to "
            "inspect_device_list, import_devices, bind_table, import_equipment or "
            "inspect_source. A name already there is never overwritten: the new file gets a "
            "numbered suffix, so use the path returned, not the name you sent. This changes no "
            "model, so it works while builds over MCP are off: the tool that reads the file still "
            "does its dry run, and the operator still gives the go. 20 MB of text at most; a "
            "larger file is dropped on the Data sources page by a person."
        ),
    )
    @guard  # in FILES_ONLY: not held by the builds switch
    def upload_table(name: str, text: str) -> dict[str, Any]:
        from plenum.uploads import save_table

        root = FILE_ROOT.get()
        if root is None and CALLER.get() is not None:
            raise ToolError("refused: this connection does not read or write host files")
        return save_table(name, text, root)

    @server.tool(
        annotations=READ,
        description=(
            "The Plenum device list CSV template and what each column means — give it to an "
            "operator who wants to fill in their devices by hand and drop the file back in."
        ),
    )
    @guard
    def device_list_template() -> dict[str, Any]:
        from plenum.connectors.device_list import COLUMNS, TEMPLATE

        return {
            "columns": list(COLUMNS),
            "required": ["name", "address"],
            "csv": TEMPLATE,
            "address": "bacnet://host/deviceID, or bacnet://routerIP/deviceID?dnet=N&dadr=MAC "
            "behind a router; also downloadable at /api/connections/template.csv",
        }

    @server.tool(
        annotations=WRITE,
        description=(
            "Create connections from a device list CSV (see inspect_device_list for the "
            "formats and the `columns` map) under a node. kind: 'bacnet' (default) or "
            "'distech-rest' — for Distech each address is a controller (https://host or a bare "
            "host; REST API v1/v2 is detected at Learn), and `credentials` maps a group to the "
            "NAME of the stored login its controllers use ('*' for the rest). Never assume one "
            "login per building: ask the operator which credential each group uses (list them "
            "with `credentials`); controllers left without one are reported. With a "
            "device-path prefix (campus/building — the start of every topic, permanent once data "
            "lands), a tuning profile name (default the kind's '1 min') and routers: a map of "
            "BACnet network number -> router IP, e.g. {'1010': '10.0.0.41'}, so devices behind "
            "those routers get a reachable bacnet:// address. An address that already names its "
            "router (bacnet://routerIP/id?dnet=..&dadr=..) keeps it and needs no entry; "
            "`route_unknown` counts only devices left with none (ask the operator per network; "
            "unknown ones come in as bacnet://unknown/… to fix later with set_connection). "
            "Devices already there (same node and name) are updated, never duplicated; a row "
            "whose address or device path belongs to a different device is skipped and listed "
            "in `skipped` while the rest goes through. Dry run unless commit=true; commit only "
            "on the operator's go."
        ),
    )
    @guard
    def import_devices(
        node: str,
        file: str,
        prefix: str,
        tuning: str | None = None,
        routers: dict[str, str] | None = None,
        columns: dict[str, str] | None = None,
        commit: bool = False,
        kind: str = "bacnet",
        credentials: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.import_devices(
                conn,
                node,
                file,
                prefix,
                tuning,
                routers=routers,
                columns=columns,
                commit=commit,
                kind=kind,
                credentials=credentials,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Remove a device (connection, by id, device path or label) and its learned points. "
            "Bound points stay in the model but stop sampling; history is kept. Dry run unless "
            "commit=true; commit only on the operator's go."
        ),
    )
    @guard
    def remove_connection(connection: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_connection(conn, connection, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "One device as the acquisition layer reaches it: node, kind (bacnet | modbus | "
            "distech-rest), label, address — for BACnet the URI "
            "bacnet://10.0.0.11/202201 or, behind a router, "
            "bacnet://10.0.0.201/101004?dnet=1010&dadr=04 (host = the router) — device_path "
            "(campus/building/device), group, tuning profile name, vendor, model. "
            "Dry run unless commit=true."
        ),
    )
    @guard
    def add_connection(
        node: str,
        kind: str,
        label: str,
        address: str,
        device_path: str,
        device_instance: int | None = None,
        group: str | None = None,
        tuning: str | None = None,
        vendor: str | None = None,
        model: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.add_connection(
                conn,
                node,
                kind,
                label,
                address,
                device_path,
                device_instance,
                group,
                tuning,
                vendor,
                model,
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Change a connection (by id, device path or label): tuning profile name, enabled, "
            "group, label, address (the bacnet:// URI — this is how a router gets filled in), "
            "device_instance, vendor, model, credential (the NAME of a stored login, from "
            "credentials; '' detaches). You never see or set a secret: the operator enters "
            "those in Data sources › Credentials. Dry run unless commit=true."
        ),
    )
    @guard
    def set_connection(
        connection: str,
        tuning: str | None = None,
        enabled: bool | None = None,
        group: str | None = None,
        label: str | None = None,
        address: str | None = None,
        device_instance: int | None = None,
        vendor: str | None = None,
        model: str | None = None,
        credential: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_connection(
                conn,
                connection,
                tuning,
                enabled,
                group,
                label,
                address,
                device_instance,
                vendor,
                model,
                None,
                credential=credential,
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Stored logins, by name: the kind of data source each is for (a credential attaches "
            "only to devices of that kind), kind, username, how many connections use each and on "
            "which nodes, and whether the master key is usable. Never the secret — there is "
            "no tool that returns or sets one."
        ),
    )
    @guard
    def credentials() -> dict[str, Any]:
        with db() as conn:
            return credential_ops.credentials(conn).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Tuning profiles (named polling settings) per source kind, with how many devices "
            "use each."
        ),
    )
    @guard
    def tuning_profiles(kind: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.tuning_profiles(conn, kind).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Ping devices: does each one answer, on the protocol it is polled with, from the "
            "Plenum host? BACnet reads the device object's name (through its router if it has "
            "one); Distech REST detects the API version with the controller's login. Name the "
            "connections (ids, device paths or labels). Each comes back ok with the response "
            "time, or with the reason it failed (no answer, login refused, router unknown). "
            "The model is not touched; the answer becomes the device's status (unknown | ok | "
            "fail | disabled, shown by `connections`), which polling keeps current afterwards. "
            "Use it before a learn, or when a device's status is fail."
        ),
    )
    @guard_direct
    def ping_devices(connections: list[str], timeout_s: float = 3.0) -> dict[str, Any]:
        with db() as conn:
            return ops.ping_devices(conn, connections, timeout_s=timeout_s).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Units. Plenum has one list of units and a point's unit is always one of them, "
            "stored by symbol (kW, kWh, °F, cfm, inH₂O …), never free text. With `query`, the "
            "units a few characters could mean (by symbol, name, quantity or any spelling "
            "Plenum knows), closest first; without, the list. With unmapped=true, the spellings "
            "data sources use that Plenum has no unit for, with how many points say each — "
            "those points have no unit until the spelling is mapped (map_unit)."
        ),
    )
    @guard
    def units(query: str | None = None, unmapped: bool = False, limit: int = 50) -> dict[str, Any]:
        with db() as conn:
            if unmapped:
                return ops.unmapped_units(conn).to_dict()
            return ops.units(conn, query, limit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Teach Plenum a unit spelling: `raw` (what a data source calls it) means `unit` (a "
            "symbol from units). Every learned point that says it gets the unit, on every "
            "device, and so do their model points. Only map what you are sure of — ask the "
            "operator when a spelling is ambiguous (tons: of refrigeration, or mass?). Dry run "
            "unless commit=true; commit only on the operator's go."
        ),
    )
    @guard
    def map_unit(raw: str, unit: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.map_unit(conn, raw, unit, by=_who(), commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Search a maker's Modbus register list (.xlsx or .csv, a path on the host) for the "
            "rows that contain every word of `query` — e.g. 'active power total' — best match "
            "first, each as {column: value} under the sheet's own headings. With no query: the "
            "sheets, their columns and a few sample rows, to see how the list is laid out. "
            "`sheet` narrows to one sheet. Nothing is imported; use it to find the handful of "
            "registers the operator asked for."
        ),
    )
    @guard
    def search_register_list(
        file: str, query: str = "", sheet: str | None = None, limit: int = 20
    ) -> dict[str, Any]:
        from plenum.connectors.register_list import search

        return search(file, query, sheet, max(1, min(limit, 50)))

    @server.tool(
        annotations=READ,
        description=(
            "A Modbus device's points with the parameters each is read with (table, address on "
            "the wire from 0, data type, byte order, word swap, scale, unit) and whether each is "
            "bound. With live=true each is read from the device now: its value, or why not."
        ),
    )
    @guard
    def modbus_points(connection: str, live: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.modbus_points(conn, connection, live=live).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Read a Modbus device with a point's parameters, saving nothing: the value, the raw "
            "registers, and `interpretations` — the same registers (and the ones at address - 1) "
            "read as 16-bit signed/unsigned, 32-bit integer/float in each byte and word order, "
            "and Schneider MOD10000 (int32m10k, int64m10k: four decimal digits a register), "
            "each marked plausible or not. table: coil | discrete_input | input_register "
            "| holding_register. address: on the wire, from 0. data_type: bool | int16 | uint16 "
            "| int32 | uint32 | float | int64 | uint64 | int32m10k | int64m10k (MOD10000: big "
            "byte order; word_swap when the device sends the low register first). Read-only "
            "on the device."
        ),
    )
    @guard
    def read_modbus(
        connection: str,
        table: str,
        address: int,
        data_type: str,
        byte_order: str = "big",
        word_swap: bool = False,
        scale: float = 1.0,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.read_modbus(
                conn, connection, table, address, data_type, byte_order, word_swap, scale
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Make a point on a Modbus device, or change one (point=its id). Parameters as "
            "read_modbus; `unit` must be a unit of the list (units); `scale` multiplies the "
            "value. Read the device with these parameters first (read_modbus) and save only "
            "what read plausibly. The point then waits on the device like a learned point. Dry "
            "run unless commit=true; commit only on the operator's go."
        ),
    )
    @guard
    def set_modbus_point(
        connection: str,
        name: str,
        table: str,
        address: int,
        data_type: str,
        byte_order: str = "big",
        word_swap: bool = False,
        scale: float = 1.0,
        unit: str | None = None,
        writable: bool = False,
        description: str | None = None,
        point: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.set_modbus_point(
                conn,
                connection,
                name,
                table,
                address,
                data_type,
                byte_order,
                word_swap,
                scale,
                unit,
                writable,
                description,
                point,
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Delete a point from a Modbus device (by point id). A point bound into the model "
            "is refused: unbind it first. Dry run unless commit=true."
        ),
    )
    @guard
    def remove_modbus_point(point: str, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.remove_modbus_point(conn, point, commit=commit).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "Modbus templates: saved point lists for a device model. With `template` (name or "
            "id), that one with its points."
        ),
    )
    @guard
    def modbus_templates(template: str | None = None) -> dict[str, Any]:
        with db() as conn:
            return ops.modbus_templates(conn, template).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Save a Modbus device's points as a template for other devices of its model. "
            "replace=true overwrites a template of that name. Dry run unless commit=true."
        ),
    )
    @guard
    def save_modbus_template(
        connection: str,
        name: str,
        description: str | None = None,
        replace: bool = False,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.save_modbus_template(
                conn, connection, name, description, replace, by=_who(), commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Copy a template's points onto Modbus devices (ids, device paths or labels). A "
            "device keeps any point of the same name it already has (reported as skipped). "
            "Afterwards read each device (modbus_points live=true): a template that fits the "
            "model can still miss on a device set up differently. Dry run unless commit=true."
        ),
    )
    @guard
    def apply_modbus_template(
        template: str, connections: list[str], commit: bool = False
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.apply_modbus_template(conn, template, connections, commit=commit).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Learn devices: ask each one over BACnet what points it has and record them "
            "(connection_point). Name the connections (ids, device paths or labels), or a node "
            "with optional group and unlearned_only=true for the ones never learned. One at a "
            "time, at most `limit` (default 50) per call — the rest come back in `remaining`; "
            "call again for them and report progress between calls. A device that fails "
            "(router unknown, no answer) is listed with its problem and the run continues. "
            "Takes up to timeout_s per silent device. Dry run unless commit=true; commit only on "
            "the operator's go."
        ),
    )
    @guard
    def learn_devices(
        connections: list[str] | None = None,
        node: str | None = None,
        group: str | None = None,
        unlearned_only: bool = False,
        local_address: str = "host",
        timeout_s: float = 5.0,
        limit: int = 50,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.learn_devices(
                conn,
                connections,
                node,
                group,
                unlearned_only,
                local_address,
                timeout_s,
                limit,
                commit=commit,
            ).to_dict()

    @server.tool(
        annotations=READ,
        description=(
            "What a learn found on a device: its points with ids (to bind), kind, unit, and "
            "whether each is already bound to a model point. Up to `limit` (200, at most "
            "1000) from `offset`; `find` keeps the points whose name or description holds "
            "that text, and unbound=true the ones not yet in the model. `total` counts what "
            "matched and `truncated` says more are left: read on with `offset` before "
            "saying what a device has."
        ),
    )
    @guard
    def learned_points(
        connection: str,
        find: str | None = None,
        unbound: bool = False,
        offset: int = 0,
        limit: int = 200,
    ) -> dict[str, Any]:
        with db() as conn:
            out = ops.learned_points(conn, connection).to_dict()
        rows = out.get("points") or []
        if unbound:
            rows = [row for row in rows if not row.get("bound_to")]
        if find and find.strip():
            text = find.strip().lower()
            rows = [
                row
                for row in rows
                if text in f"{row.get('name') or ''} {row.get('description') or ''}".lower()
            ]
        out["points"] = rows
        return _page(out, "points", offset, limit)

    @server.tool(
        annotations=WRITE,
        description=(
            "Create an equipment entity (brick_class an Equipment class, default brick:Equipment) "
            "placed in a location. With `connection`, the device IS the equipment (a VAV "
            "controller is the VAV): the connection links to it. Dry run unless commit=true."
        ),
    )
    @guard
    def create_equipment(
        name: str,
        brick_class: str = "brick:Equipment",
        location: str | None = None,
        connection: str | None = None,
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.create_equipment(
                conn, name, brick_class, location, connection, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Bind one learned point (by id, from learned_points) to an equipment or a location: "
            "the model gets a point entity read from that device's topic. `name` defaults to the "
            "device's name for it. Dry run unless commit=true."
        ),
    )
    @guard
    def bind_point(
        point: str,
        target: str,
        name: str | None = None,
        brick_class: str = "brick:Point",
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.bind(
                conn, point, target, name, brick_class, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=WRITE,
        description=(
            "Bind every unbound learned point of a device to one equipment or location (the "
            "whole-controller drag, when the device is the equipment). Dry run unless commit=true."
        ),
    )
    @guard
    def bind_connection(
        connection: str,
        target: str,
        brick_class: str = "brick:Point",
        note: str | None = None,
        commit: bool = False,
    ) -> dict[str, Any]:
        with db() as conn:
            return ops.bind_connection(
                conn, connection, target, brick_class, by=_who(), note=note, commit=commit
            ).to_dict()

    @server.tool(
        annotations=REMOVE,
        description=(
            "Take a point out of the model; the learned point and its history stay. "
            "The Unbind button on Data integration does this. Dry run unless commit=true."
        ),
    )
    @guard
    def unbind_point(point: str, note: str | None = None, commit: bool = False) -> dict[str, Any]:
        with db() as conn:
            return ops.unbind(conn, point, by=_who(), note=note, commit=commit).to_dict()

    # --- resources: the model, for reading before acting ------------------

    @server.resource("plenum://vocabulary", mime_type="application/json")
    def vocabulary_resource() -> dict[str, Any]:
        return vocabulary()

    @server.resource("plenum://mappings", mime_type="application/json")
    def mappings_resource() -> dict[str, Any]:
        return mappings()

    @server.resource("plenum://proposals/{scope}", mime_type="application/json")
    def proposals_resource(scope: str) -> dict[str, Any]:
        return proposals(scope)

    @server.resource("plenum://status", mime_type="application/json")
    def status_resource() -> dict[str, Any]:
        return status()

    @server.resource("plenum://checks", mime_type="application/json")
    def checks_resource() -> list[dict[str, str]]:
        return _checks()

    @server.resource("plenum://completeness", mime_type="application/json")
    def completeness_resource() -> dict[str, Any]:
        return completeness()

    @server.resource("plenum://completeness/{site}", mime_type="application/json")
    def completeness_site_resource(site: str) -> dict[str, Any]:
        return completeness(site=site)

    @server.resource("plenum://tree", mime_type="application/json")
    def tree_resource() -> dict[str, Any]:
        return tree()

    @server.resource("plenum://tree/{root}", mime_type="application/json")
    def tree_root_resource(root: str) -> dict[str, Any]:
        return tree(root=root)

    @server.resource("plenum://load-runs", mime_type="application/json")
    def load_runs_resource() -> dict[str, Any]:
        return load_runs()

    # The title the SDK writes for every argument repeats its name ("Limit" for
    # `limit`): 15 KB of the tool list that says nothing (0.48.0).
    for info in server._tool_manager.list_tools():
        _untitle(info.parameters)
    return server


def _untitle(schema: Any) -> None:
    if isinstance(schema, dict):
        if isinstance(schema.get("title"), str):
            del schema["title"]
        for value in schema.values():
            _untitle(value)
    elif isinstance(schema, list):
        for value in schema:
            _untitle(value)


# --- the light way in (0.48.0) ------------------------------------------------------
#
# The whole tool list is about 240 KB. A client with tool search loads what it
# needs from it; any other client sends all of it to its model in every
# conversation, and some take no more than 128 tools. For those there is a
# second server with three tools: one finds a tool and says how it is called,
# two call it. Every call goes through the tool's own guard, so the role, the
# switch for builds, the uploads folder and the dry run hold as they do on the
# whole list. The agent docked in the web app has reached its tools this way
# since it had more than a provider would take (`agent.general_tools`).

LITE_PATH = "/mcp/lite"
FIND_LIMIT = 6

LITE_INSTRUCTIONS = """\
This is Plenum's light connection: three tools that reach all of Plenum's
tools. find_tool finds a tool by its name or by a few words for what you want
to do, and returns its description and arguments. read_tool calls a tool that
only reads; use_tool calls any tool, and is the one for a tool that changes
something. Where the text below names a tool (overview, help, completeness,
points and so on), look it up with find_tool once and call it with read_tool
or use_tool. Start with read_tool name=overview.

"""


def match_tools(tools: list[dict[str, Any]], query: str, limit: int = FIND_LIMIT) -> list[Any]:
    """The tools (each a dict with `name` and `description`) that match
    `query`, best first: a tool's exact name, or words found in names and
    descriptions, a word of the name counting most."""
    words = [w for w in query.lower().replace("-", "_").split() if w]
    scored = []
    for t in tools:
        name, desc = t["name"].lower(), (t.get("description") or "").lower()
        if query.strip().lower() == name:
            score = 1000
        else:
            score = sum(5 * (w in name) + (w in desc) for w in words)
            score += sum(3 for w in words if w in name.split("_"))
        if score:
            scored.append((score, t))
    scored.sort(key=lambda p: -p[0])
    return [t for _, t in scored[:limit]]


def _kind(annotations: ToolAnnotations | None) -> str:
    if annotations is not None and annotations.read_only_hint:
        return "reads"
    if annotations is not None and annotations.destructive_hint:
        return "removes"
    return "changes"


def build_lite_server(full: MCPServer) -> MCPServer:
    """The light server on `full`: find_tool, read_tool and use_tool."""
    catalog = [
        {
            "name": info.name,
            "kind": _kind(info.annotations),
            "description": info.description or "",
            "arguments": info.parameters,
        }
        for info in full._tool_manager.list_tools()
    ]
    by_name = {t["name"]: t for t in catalog}
    names = ", ".join(sorted(by_name))
    server = MCPServer(
        name="plenum",
        title="Plenum (light)",
        instructions=LITE_INSTRUCTIONS + INSTRUCTIONS,
        version=__version__,
    )

    def known(name: str) -> dict[str, Any]:
        tool = by_name.get(name.strip())
        if tool is None:
            near = [t["name"] for t in match_tools(catalog, name, 3)]
            hint = f" Did you mean {', '.join(near)}?" if near else ""
            raise ToolError(f"no tool {name!r}.{hint} Find a tool with find_tool.")
        return tool

    async def call(name: str, arguments: dict[str, Any] | None) -> Any:
        result = await full.call_tool(name, arguments or {})
        text = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
        if result.is_error:
            raise ToolError(text or f"{name} failed")
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(text) if text else {}

    @server.tool(
        annotations=READ,
        description=(
            "Find one of Plenum's tools: give its name, or a few words for what you want to "
            f"do. Returns up to {FIND_LIMIT} matches, each with its description, its arguments "
            "and its kind (reads: call it with read_tool; changes or removes: use_tool). The "
            f"tools are: {names}."
        ),
    )
    def find_tool(query: str) -> dict[str, Any]:
        found = match_tools(catalog, query)
        if not found:
            return {"found": [], "note": "No tool matches. Try other words, or a name."}
        return {
            "found": found,
            "note": "Call one that reads with read_tool, another with use_tool: its name, "
            "and its arguments as an object.",
        }

    @server.tool(
        annotations=READ,
        description=(
            "Call a tool that only reads (kind `reads` in find_tool): its name, and its "
            "arguments as an object. Changes nothing. A tool that changes something is "
            "refused here: call it with use_tool."
        ),
    )
    async def read_tool(name: str, arguments: dict[str, Any] | None = None) -> Any:
        if known(name)["kind"] != "reads":
            raise ToolError(f"{name.strip()} changes something: call it with use_tool")
        return await call(name.strip(), arguments)

    @server.tool(
        annotations=REMOVE,
        description=(
            "Call any tool found with find_tool: its name, and its arguments as an object. "
            "Read its arguments with find_tool first. A tool that changes something is a dry "
            "run unless its arguments hold commit: true: show the person the dry run, and "
            "commit on their go. Some tools remove (kind `removes`): say so before the go."
        ),
    )
    async def use_tool(name: str, arguments: dict[str, Any] | None = None) -> Any:
        known(name)
        return await call(name.strip(), arguments)

    return server


def _checks() -> list[dict[str, str]]:
    return [
        {
            "code": c.code,
            "stage": c.stage,
            "severity": c.severity,
            "description": c.description,
            "closes_by": c.closes_by,
        }
        for c in ops.CHECKS
    ]


# --- over HTTP, with a sign-in (0.13.0) -------------------------------------------
#
# `plenum web` serves this at /mcp. Every request must carry an access token
# (`Authorization: Bearer plm_…`, made under Settings); the token's user and
# that user's role are what the tools see. There is no mode without it.

MCP_PATH = "/mcp"

# Why the last few connections were refused (0.17.3), so the person setting a
# client up can see that it reached Plenum and what was wrong, instead of
# "never used". Kept in memory, never in the database, and bounded: a string
# that never was a token still writes nothing anywhere that can fill up
# (ops/users.py, token_user). What was sent is never kept, only why it failed.
REFUSALS: deque[dict[str, Any]] = deque(maxlen=200)
REFUSAL_REASONS = {
    "no-header": "no token was sent",
    "not-bearer": "the Authorization header does not start with the word Bearer",
    "not-a-token": "what was sent is not a Plenum token (one starts with plm_)",
    "refused": "the token is not recognised, or is revoked or expired",
}


def recent_refusals(ip: str | None = None, minutes: int = 15) -> list[dict[str, Any]]:
    """Refused connections in the last `minutes`, newest first; from one
    address when `ip` is given."""
    since = datetime.now(UTC) - timedelta(minutes=minutes)
    out = [r for r in REFUSALS if r["at"] >= since and (ip is None or r["ip"] == ip)]
    return [
        {"at": r["at"].isoformat(), "ip": r["ip"], "reason": REFUSAL_REASONS[r["why"]]}
        for r in reversed(out)
    ]


class TokenGate:
    """ASGI: refuse a request without a valid access token; run the rest as
    the token's user. Each request is checked — nothing is remembered between
    requests, so a revoked token or a disabled user stops at the next call."""

    def __init__(
        self, app: Any, database_url: str | None = None, file_root: Path | None = None
    ) -> None:
        self.app = app
        self.database_url = database_url
        self.file_root = file_root

    def _user(self, secret: str | None, ip: str | None) -> Any:
        from plenum.ops import users

        conn = connect(self.database_url)
        try:
            return users.token_user(conn, secret, ip)
        except psycopg.Error:
            return None  # not migrated yet: no one is signed in
        finally:
            conn.close()

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        import anyio.to_thread

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        scheme, _, secret = headers.get("authorization", "").partition(" ")
        forwarded = headers.get("x-forwarded-for", "").split(",")[0].strip()
        ip = forwarded or (scope.get("client") or (None,))[0]
        user = None
        if not headers.get("authorization", "").strip():
            why = "no-header"
        elif scheme.lower() != "bearer" or not secret.strip():
            why = "not-bearer"
        elif not secret.strip().startswith(TOKEN_PREFIX):
            why = "not-a-token"
        else:
            why = "refused"
            user = await anyio.to_thread.run_sync(self._user, secret.strip(), ip)
        if user is None:
            REFUSALS.append({"at": datetime.now(UTC), "ip": ip, "why": why})
            # the client shows this to the person: say what is wrong and what to do
            body = json.dumps(
                {
                    "detail": f"Plenum refused the connection: {REFUSAL_REASONS[why]}. "
                    "Send the header Authorization: Bearer <token>, with an access token "
                    "made under Settings in Plenum."
                }
            ).encode()
            await send(
                {
                    "type": "http.response.start",
                    "status": 401,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"content-length", str(len(body)).encode()),
                        (b"www-authenticate", b'Bearer realm="plenum"'),
                        (b"cache-control", b"no-store"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return
        caller = CALLER.set(Caller(username=user.username, role=user.role))
        actor = ACTOR.set(f"{user.username} (MCP)")
        root = FILE_ROOT.set(self.file_root)
        try:
            # what the assistant changes is kept under its user's name (0.26.0)
            with acting(user.username, "assistant"):
                await self.app(scope, receive, send)
        finally:
            FILE_ROOT.reset(root)
            ACTOR.reset(actor)
            CALLER.reset(caller)


def http_app(
    database_url: str | None = None,
    file_root: Path | None = None,
    on_call: Callable[[str, float], None] | None = None,
) -> tuple[Any, MCPServer]:
    """The MCP server as an ASGI app behind the token gate, and the server
    (its `session_manager.run()` must be entered by whoever serves the app).

    `file_root` is the uploads folder: a tool's path argument must be a file
    in it. With none, a call that names a path is refused.

    Stateless: every call is a request of its own, signed in by its own
    token. The origin check the transport does for an open localhost server
    is off — the token, which no web page can send, is what guards it."""
    from mcp.server.transport_security import TransportSecuritySettings

    server = build_server(database_url, gate_builds=True, on_call=on_call)
    inner = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return TokenGate(inner, database_url, file_root), server


def lite_http_app(
    full: MCPServer, database_url: str | None = None, file_root: Path | None = None
) -> tuple[Any, MCPServer]:
    """The light server over HTTP, at `LITE_PATH`, behind the same token gate
    as `http_app`, whose server it is given."""
    from mcp.server.transport_security import TransportSecuritySettings

    server = build_lite_server(full)
    inner = server.streamable_http_app(
        streamable_http_path=LITE_PATH,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    )
    return TokenGate(inner, database_url, file_root), server


def serve(database_url: str | None = None, lite: bool = False) -> None:
    """Over stdio, for a client on the host (or reaching it over SSH): the
    caller is whoever may run this command. Over the network it is `plenum
    web`'s /mcp, with an access token. `lite`: the light server."""
    server = build_server(database_url, gate_builds=True)
    (build_lite_server(server) if lite else server).run(transport="stdio")
