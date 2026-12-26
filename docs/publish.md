# Publish

How the model leaves Postgres. This is the design for the first publish of
the model (no time-series, no points yet): what triggers it, which tables it
writes, what is in each, and how it is tested. `decisions.md` (2026-11-16)
records the calls behind it; `architecture.md` has the one-paragraph version.

Built so far: the connection, the tables Plenum makes for itself, the
Publish page, the building list and the spatial area (0.14.0), the
mechanical area (0.14.1), the utilities area (0.14.2) and point data
(0.19.0: the switch, `point`, `point_data` and what Postgres keeps),
history import (0.29.0: the landing table and the copy of past samples into
`point_data`) and devices (0.48.1: `device`, `device_serves`). What is left is the rest of Point data (a sender that runs
inside an existing historian, the relay of points only it holds), what is
under Reserved, and keeping the previous publish (R-27).

## Who reads it

The reader of the published tables is an agent, a language model writing
SQL, far more often than a person. The design follows from where a model
goes wrong on tables, not from what is tidy to store:

| Where a model goes wrong | What the publish does about it |
|---|---|
| A fact has two homes; it picks the wrong one | One table per fact. No second copy the reader can see |
| The answer needs a chain walked (room → zone → box → air handler), hop by hop | Plenum walks every chain at publish time; `serves` holds the result |
| "Nothing there" and "not built yet" look the same | `coverage` says, per building and area, whether it is published |
| Meaning is hidden in a map, a tag list or a class code | Real columns; no maps or packed lists; `class` holds every definition |
| The same id is a number in one table and text in another | One type per id, everywhere (below) |
| A rule it must remember (a keyword that removes duplicates) | Tables hold current rows only; a plain `select` is correct. `point_data` keeps every sample, and the sender does not send one twice (Point data) |
| It must join only to learn a name | Every row carries the names beside the ids |

Plenum's own agent for this reader is the Ask page (0.46.0,
[`ask.md`](ask.md)): it reads the descriptions written on these tables
from the store itself, and the `list_store_tables` and `query_store` tools
give an outside assistant the same. A table's description is what such a
reader is told, so a new table says in its description how it is read,
and a working table says "Not for reading" (Ask leaves those out).

The Postgres model is unchanged by any of this. The publish is a projection
of it (2026-10-29).

## What triggers a publish

- **A person publishes.** Never a schedule, never a mirror: someone may stop
  halfway through a building, and half-built work must not reach a reader.
  Editing stays immediate in Postgres (2026-11-10: Postgres is the workshop,
  the publish is the deliberate act).
- **Per building, per area.** The areas are the model workflows: spatial,
  mechanical, utilities. Each area has its own tables, so "this building,
  mechanical" replaces that building's rows in the mechanical tables and
  touches nothing else. Nothing finer than an area: not a floor, not one
  equipment.
- **A Publish page.** One row per building per area: never published,
  changed since the last publish, or up to date. Publish asks for
  confirmation, then replaces. The building records (each building's own
  record, and the sites) are not tied to one area and have their own row;
  since 0.14.5 a building's record also goes with its spatial publish, so
  that row is never a step that has to come first.
- **Spatial first.** A building's mechanical or utilities cannot be
  published until its spatial is: zones and meters point at rooms and
  buildings.
- **The wiki page is a fourth area (0.15.0).** A building's page is words
  about the building, not the model, so it waits for nothing: it is
  published from its own column whenever it is right, and takes the
  building's own record with it as spatial does. A page taken down after it
  was published reads as changed, and publishing then removes it.
- **A link publishes when both ends are published.** This covers a link
  across areas (a meter that measures a chiller) and across buildings (a
  plant that feeds another building's air handlers). Until then the row is
  left out, and `coverage` shows the other end as not published.
- **Hidden buildings publish.** Hidden is a screen setting (2026-11-15) and
  is not written to the store.
- **Admin or operator** may publish; a viewer may not.

## How "changed since" is worked out

For each published area of each building, Plenum builds the rows it would
publish now, takes their hash, and compares it with the hash kept from the
last publish. Nothing is marked as changed when it is edited; the
comparison is the only source, so it cannot drift.

That is seconds of work on a few hundred buildings, and Home asks for it
too. Since 0.28.2 the answer is kept until the model changes: the database
counts every saved change to the model (`model_change`, migration 0066),
and the answer is worked out again only when the count has moved. The
first load after a change takes the full time, the ones after it do not.
How the send of a building's samples stands is read fresh every time.
A token being used, a sign-in and a job recording its own progress are
not changes to the model and do not move the count (0.28.3). Diagnostics,
System, shows when the model last changed and which table it was.
`src/plenum/ops/model_stamp.py` has the rules, and the decisions log
(2026-12-07) the reasons.

## Where it goes, and who makes the tables

- One database in the data foundation, named `plenum` by default. Beside
  whatever is there already, never into it: an owner replacing an older
  reference schema runs both until the new one is proven, then drops the
  old.
- **Plenum writes; the store does not pull.** A pull or a change stream is
  a continuous mirror, which is what "a person publishes" rules out.
- **Plenum makes and alters its own tables**, on the first publish and when
  an upgrade changes this design, versioned the way the Postgres migrations
  are. Nobody builds tables by hand. The one-time setup an administrator of
  the store does (commands in the runbook when this is built): make the
  empty database, make Plenum's account with full rights on that database
  only, give the readers read access.
- **Plenum writes a description on every table and every column** (the
  store's own comments), so the schema explains itself to any reader with
  no prompt of ours.
- ClickHouse first. The ClickHouse-specific code stays in one module (R-25).

## Rules every table follows

- **One row is one thing**, and says so in its description.
- **Ids.** `<thing>_id` is Plenum's own id (UUID): it never changes, not on
  a rename, and it is what the tables join on. The codes people use ride
  beside it as text: `building_code`, `room_code`, `floor_code`. An id from
  another system (the existing historian's, the owner's meter number) is its
  own named column, text. One type per column name across every table.
- **Names beside ids.** A row that points at a building carries
  `building_id`, `building_code` and `building_name`; the same for a room,
  an equipment, a meter.
- **Types in words.** A row carries `class_id` (`brick:AHU`) and
  `class_label` (`AHU`); the definition is in `class`.
- **No maps, no arrays.** A thing with several of something gets a table
  with one row per pair.
- **Unknown is empty, not guessed.** A column Plenum has no value for is
  null, and its description says what null means.
- **One unit per quantity.** A measured column names its unit in a column
  beside it, taken from Plenum's unit list (QUDT behind it).
- **Current rows only.** No row versions in the tables. Every row carries
  `publish_no`, the publish that wrote it.

## The tables

Column lists are the design, not yet the DDL; types are settled when it is
built. "→" marks a column that points at another table.

### Spatial

**`building`** — one row per building.

| Column | What it is |
|---|---|
| `building_id` | Plenum's id |
| `building_code` | The owner's code for the building, from the spatial source |
| `building_name` | Display name. Other names it is known by are in `lookup` |
| `site_id`, `site_code`, `site_name` | The site the owner groups it under |
| `address`, `city`, `region`, `postal_code`, `country` | |
| `latitude`, `longitude`, `time_zone` | |
| `primary_function` | From the standard list |
| `gross_area`, `area_unit` | |
| `year_built` | |

**`room`** — one row per room or other space below a floor.

| Column | What it is |
|---|---|
| `room_id`, `room_code`, `room_name` | |
| `class_id`, `class_label` | The kind of room (`rec:OperatingRoom`, "Operating room") |
| `building_id`, `building_code`, `building_name` | → `building` |
| `floor_id`, `floor_code`, `floor_name` | The floor it is on |
| `room_area`, `area_unit` | Its floor area. Not `area`: that name is the publish area (`coverage`), and a name has one type everywhere |

A code is the id the owner's space records give the thing, as that source
writes it: a room's may be `0042-02-2305` where its name is `2305`. It is
never taken apart or put together by Plenum. A thing made in Plenum that the
space records do not know has no code.

Sites and floors have no table of their own: a building row carries its
site, a room row its floor. Both are in `entity`.

### Mechanical

**`equipment`** — one row per equipment.

| Column | What it is |
|---|---|
| `equipment_id`, `equipment_name` | |
| `class_id`, `class_label` | |
| `building_id`, `building_code`, `building_name` | → `building` |
| `floor_id`, `floor_code` | Where it is located, when it has a floor |
| `room_id`, `room_code` | Where it is located, when it has a room |
| `zone_id`, `zone_name`, `zone_role` | For a terminal unit: its zone, and whether it supplies or exhausts it |
| `part_of_id`, `part_of_name` | The equipment it is a part of (a fan in an air handler) |
| `historian_id` | Its id in the existing historian, when it has one |
| `in_service` | False for equipment a person took out of service: decommissioned, or shut down for works (0.45.0). Its points are no longer read; leave it out of analytics from `service_changed_at` |
| `service_changed_at` | The start of the day (UTC) it went out of service, or came back. Null when its status was never changed (0.45.0) |

**`zone`** — one row per HVAC zone.

| Column | What it is |
|---|---|
| `zone_id`, `zone_name` | |
| `building_id`, `building_code`, `building_name` | |
| `floor_id`, `floor_code` | |

**`room_zone`** — one row per room in a zone. A room in two zones has two
rows.

| Column | What it is |
|---|---|
| `zone_id`, `zone_name` | → `zone` |
| `room_id`, `room_code`, `room_name` | → `room` |
| `building_id`, `building_code` | |

**`loop`** — one row per loop or system (Brick's collections).

| Column | What it is |
|---|---|
| `loop_id`, `loop_name` | |
| `class_id`, `class_label` | |
| `kind` | `loop` or `system` |
| `medium` | `air`, `chilled water`, `hot water`, `domestic water`, …, from the class |
| `building_id`, `building_code`, `building_name` | The building it is associated with; names repeat across buildings. Null for a campus loop placed on the site: one row, whichever buildings it reaches |
| `site_id`, `site_code`, `site_name` | The site it is on, as on `building`: its building's site, or for a campus loop the site it is placed on. Null when there is none, and on a row published before 0.49.1 |
| `part_of_id`, `part_of_name` | The system it is a part of |
| `supplied_by_loop_id`, `supplied_by_loop_name` | The loop that supplies this one (the campus loop a building's loop takes its water from): as a person stated it, else worked out from what is on them (the side with the chillers or plant, else the one reaching more buildings). With several, the first by name |
| `via_equipment_id`, `via_equipment_name` | The equipment the two loops are joined across (a heat exchanger, entry pumps): it is on both. With several, the first by name; `loop_member` lists each |
| `supply_stated` | True when a person stated the direction (0.45.0), false when Plenum worked it out. Null when no loop supplies this one |
| `supply_both_ways` | True when the water goes both ways between the two loops (a building with its own plant that feeds the campus loop and takes from it). Then each loop's row names the other as its supplier: a row in each direction, with no new table. Null when no loop supplies this one |

**`loop_member`** — one row per equipment on a loop or system.

| Column | What it is |
|---|---|
| `loop_id`, `loop_name`, `medium` | → `loop` |
| `equipment_id`, `equipment_name`, `class_label` | → `equipment` |
| `building_id`, `building_code` | The loop's building; null for a campus loop on the site |

**`serves`** — one row per upstream-to-downstream pair, every chain already
walked. The closure of `feeds`, zone membership and room membership.

| Column | What it is |
|---|---|
| `upstream_id`, `upstream_name` | |
| `upstream_kind` | `equipment`, `zone` or `room` |
| `upstream_class_label` | |
| `upstream_building_code` | |
| `downstream_id`, `downstream_name` | |
| `downstream_kind` | `equipment`, `zone` or `room` |
| `downstream_class_label` | |
| `downstream_building_code` | |
| `medium` | What flows along the chain, when known: the medium recorded on every link of it when they all carry the same one (0.36.0), else the medium of the loop every equipment on the chain is on, when there is exactly one |
| `hops` | Links in the shortest chain; 1 for a direct link |
| `routes` | How many different chains run from this upstream to the downstream (0.15.1). More than 1: it reaches the downstream more than one way. It does not say what else feeds the downstream: that is the rows where the thing is downstream (0.15.2) |
| `path` | ONE chain as names, the shortest, for a person and for checking: `AHU-2A > SVV-246 > Zone 246 > D2305` |

Direction is the direction of flow. On supply air an air handler is upstream
of a room; on exhaust air the room is upstream of the fan. "Which air
handler serves this room" and "which rooms does this air handler serve" are
each one filter on this table.

What was settled in building it (0.14.1):

- **A chain stops at a room.** It follows the flow and never runs from
  equipment through a space and on to equipment, so supply air is not
  followed into the exhaust and an air handler is not "upstream" of an
  exhaust fan. Nor does it run from a room through its zone to the room
  next door. The shortest chain between a pair is the one kept.
- **`path` is one chain; `routes` says how many there are (0.15.1).** A box
  fed by two air handlers has one plant-to-box row. Its path runs through
  one of the two, and a reader that counted each unit's boxes from the
  paths found none for the other. What a thing feeds is the rows where it
  is upstream, and the table's description now says so; `routes` is 2 on
  that row so the path is not taken for the only way.
- **One row per pair, and `medium` only where it is certain.** Brick's
  `feeds` carries no medium; what Plenum knows is which loops each equipment
  is on. `medium` is filled when every equipment on the chain shares loops
  of exactly one medium. A plant and an air handler share chilled water and
  hot water; an air handler and a reheat box share air and hot water, and
  the air handler sends the box no hot water. A row per shared medium, as
  first written here, would state that it does. Those pairs have one row
  and an empty `medium`; `loop_member` says what is on which loop.
- **A recorded medium is said link by link, and wins (0.36.0).** A person
  can now record what flows along a `feeds` link, as a medium of ASHRAE
  223. `relationship.medium` carries it on that link, in the standard's
  label in lower case (`air`, `chilled water`). A `serves` row takes it
  when every link of its chain has one recorded and they are all the same;
  a zone and its room are not links of their own and carry whatever reached
  the zone. One link with nothing recorded, or two mediums along the chain,
  and the row falls back to the loop rule above. Null still means "not
  known", never "nothing flows".
- **223 adds facts to the tables, not tables.** The 223 class of a type is
  one column of `class`. Inlets, outlets and connections (held since 0.39.0,
  from a 223 file read in) are not published as rows. They are walked when
  the file is read, into `feeds` links with the connection's medium, and
  those reach these same `serves` rows: a reader of the store never follows
  a pipe. A return duct or pipe makes no link, so `serves` still runs one
  way.
- **`serves` is worked out when the store is loaded**, from the links each
  published building owns, not kept per building. A chain that crosses
  buildings is there whenever both are published, whichever was published
  last, with no need to publish the other again.
- A link to a floor or a building, where equipment was linked to one, has
  that as its kind (`floor`, `building`) instead of `room`.
- **A building's mechanical area is the equipment located in it**, its HVAC
  zones and the loops and systems placed in it. Equipment, zones and loops
  that are in no building are in no publish; the Publish page counts and
  names them. Meters are the utilities area's.
- Mechanical is published after the building's spatial area, because its
  rows name floors and rooms.

### Utilities

**`meter`** — one row per meter.

| Column | What it is |
|---|---|
| `meter_id`, `meter_name` | Plenum's id and the display name |
| `class_id`, `class_label` | |
| `utility` | `electricity`, `natural gas`, `water`, `steam`, `chilled water`, `hot water`, …, from the class |
| `building_id`, `building_code`, `building_name` | The building it is associated with |
| `owner_meter_id` | The owner's own number for the meter (identifier system `meter-id`), unique per meter. **The join to billing data** |
| `account_number` | The utility's account for it. Several meters may share one |
| `parent_meter_id`, `parent_meter_name` | The meter it is a submeter of |
| `is_virtual` | Calculated from other meters, not read from a device |
| `is_generation` | True when it measures something the site produces, such as solar electricity or solar hot water. False when it measures something the site uses. It changes no total: see below `building_total` (0.49.1) |
| `is_building_meter` | The owner typed it as the building's meter (Brick's Building Meter). Where a building has one, its total is read from it |
| `historian_id` | Its id in the existing historian, which is how its interval data is found until points are published |
| `unit` | Null until points are published |
| `in_service`, `service_changed_at` | As on `equipment`: a meter taken out of service, and the day (0.45.0) |

**`meter_measures`** — one row per thing a meter measures.

| Column | What it is |
|---|---|
| `meter_id`, `meter_name`, `utility` | → `meter` |
| `measured_id`, `measured_name` | |
| `measured_kind` | `building`, `floor`, `room`, `equipment` or `loop` |
| `building_id`, `building_code` | The building of what is measured |
| `share` | The fraction of the meter that goes to it. Null until Plenum holds shares (the virtual-meter work) |
| `counted_in_total` | For a building row: true when the meter is one the building's total is read from, false when it measures the building and is left out. Null for any other row |
| `total_meter_id`, `total_meter_name` | When `counted_in_total` is false: the meter read in this one's place |

**`building_total`** — how a building's total for a utility is formed, so a
reader reads the rule and does not invent it. One row per meter that counts
toward the total; a building and utility with meters but no way to form a
total gets one row that says so.

| Column | What it is |
|---|---|
| `building_id`, `building_code`, `building_name` | |
| `utility` | |
| `status` | `total` (sum the rows), `shared` (as total, but a meter here also measures other buildings), `partial` (meters measure parts of the building, none the whole), `none` |
| `meter_id`, `meter_name` | A meter to sum; null when `status` is `none` |
| `share` | As in `meter_measures` |

The rule for `total`, in this order:

1. Where a meter that measures the building is typed as a building meter
   (Brick's Building Electrical Meter, Building Water Meter, …), the total
   is that meter, wherever it sits on the line. A person chose it.
2. Otherwise it is every meter that measures the building, less a virtual
   meter that has another of them under it (0.18.5): a virtual meter is a
   sum of the meters under it, so those say the same and say it more
   closely. A site total is not read for a building that a meter under it
   measures.
3. Either way, a meter under another counted meter is left out. Nothing is
   summed twice.

A meter that measures the building and is not counted stays in
`meter_measures`, with `counted_in_total` false and the meter read in its
place named. The case this is for: a utility company's meter and the
owner's own meter on the same line. They read the same thing; one is the
total, the other checks it.

**Generation does not change a total (0.49.1).** `building_total` and
`counted_in_total` do not read `is_generation`. A generation meter that
measures the building is counted by the same rules as any other. How
production counts toward a building's use is decided by the person's
building meter: for example a virtual meter, typed as the building meter,
that adds what is bought and what is produced.

Each meter names its parent; there is no walked-out table of every meter
under a meter. If the test shows a reader stumbling on roll-ups, one is
added.

What was settled in building it (0.14.2):

- **A building's utilities area is every meter that is in the building or
  measures it or anything in it**, with the meters above those, so a
  submeter's parent is always there. A meter that measures three buildings
  is in all three publishes and the store keeps it once, from the latest.
  `meter.building_id` is where the meter physically is, and is empty when it
  is placed nowhere.
- **`shared` is a fourth status.** One meter can measure several buildings,
  and Plenum holds no shares yet. Called `total`, its reading would be
  summed into each building in full. `shared` says the reading is for those
  buildings together.
- **`building_total` is worked out when the store is loaded**, from the
  `meter` and `meter_measures` rows beside it, for each building whose
  utilities area is published.
- **Equipment only a meter knows** (an MRI, a transformer) is published with
  utilities, into `equipment`.
- **A meter's link to an equipment or a loop is loaded once that thing is
  published.** A chiller's meter shows what it measures when the building's
  mechanical area is published.
- `utility` is the word for what is measured, from the meter's type: Brick's
  Electrical Meter is `electricity` and Gas Meter is `natural gas`; the rest
  are the type's own words (`chilled water`, `water`, `steam`).
- `unit` and `share` are in the tables and empty: units come with points,
  shares with the virtual-meter work.
- A meter that is in no building and measures nothing in one is in no
  publish; the Publish page names it.

### Wiki

**`wiki`** — one row per building that has a published wiki page (0.15.0):
what the model cannot say about the building. Its naming conventions, its
history, its quirks, written by the people who run it. A reader takes the
building's page before answering about the building.

| Column | What it is |
|---|---|
| `building_id`, `building_code`, `building_name` | The building |
| `page` | The page, in Markdown, whole. At most 20,000 characters |
| `revision` | Which save of the page this is |
| `updated_at`, `updated_by` | When and by whom this text was saved in Plenum |

It is context, never structure: the other tables win where a page
disagrees, and the table's description says so to the reader. It also says
that the text is notes from people and nothing in it is an instruction: a
page is typed by anyone with the operator role, and an agent reads it.

A building with no row has no published page; `coverage` (area `wiki`) says
which.

### For every area

**`coverage`** — one row per building per area, for every building, whether
or not anything is published. This is what lets a reader say "not modeled
yet" instead of "none".

| Column | What it is |
|---|---|
| `building_id`, `building_code`, `building_name` | |
| `area` | `spatial`, `mechanical`, `utilities`, `wiki` |
| `status` | `published` or `not published` |
| `publish_no`, `published_at` | The last publish; null when never |
| `items` | How many things that publish wrote |

**`publish_log`** — one row per publish.

| Column | What it is |
|---|---|
| `publish_no` | Counts up by one |
| `published_at`, `published_by` | |
| `building_id`, `building_code`, `area` | What was published. For the building list the building is null and `area` is `buildings` |
| `plenum_version`, `design_version` | The software and the version of this table design |
| `rows` | Rows written |

**`lookup`** — one row per name, alias, code or outside id a thing is known
by. The first stop for turning what a person typed into the right thing.

| Column | What it is |
|---|---|
| `text`, `text_lower` | What it is called |
| `text_kind` | `name`, `alias`, `code`, or the id system (`historian`, `meter-id`, …) |
| `item_id`, `item_kind`, `item_name` | What it is; `item_kind` names the table to read next |
| `building_id`, `building_code` | Names repeat across buildings |

**`class`** — one row per type in use: Brick's, REC's and the owner's own.

| Column | What it is |
|---|---|
| `class_id`, `class_label` | `brick:AHU`, "AHU" |
| `definition` | Plain English, from the release that defines it |
| `parent_class_id` | The class it is a kind of |
| `origin` | `brick`, `rec` or `owner` |
| `s223_class_id` | The ASHRAE 223 class things of this type are written as (`s223:AirHandlingUnit`), from the nearest type above it that has one; null when none does (0.36.0) |

### The full record

The tables above answer the questions asked most. These three hold
everything, for the question they do not cover.

- **`entity`** — one row per thing: `entity_id`, `entity_name`, `kind`,
  `class_id`, `class_label`, `building_id`, `building_code`, `area`.
- **`relationship`** — one row per link, as stored: `subject_id`,
  `subject_name`, `predicate` (Brick's name), `object_id`, `object_name`,
  the building of each end, and on a `feeds` link `medium`: what flows
  along it where a person recorded it (0.36.0), null otherwise.
- **`attribute`** — one row per extra fact on a thing: `entity_id`,
  `entity_name`, `key`, `label`, `value_text`, `value_number`, `unit`.

A fact with a column in a table above is not repeated in `attribute`.

An equipment's facts are rows here too (0.17.9): `manufacturer`,
`model_number`, `serial_number`, `asset_tag`, `installation_date`,
`commissioning_date` and `control_type`, joined to `equipment` on
`entity_id = equipment_id`. `control_type` is `BAS` or `None (mechanical)`.
An equipment with no points and `control_type = 'None (mechanical)'` has no
controller and never will have points; one with no points and no
`control_type` row is simply not connected yet.

An equipment's design facts are rows here as well (0.49.0), under the same
`key` at every site: `design_cooling_capacity`, `design_airflow`,
`design_flow`, `design_head`, `motor_power` and the rest
([`design-facts.md`](design-facts.md) lists them by type). Each is a
`value_number` with its `unit`. A site may record one in another unit of
the same kind (kW or tons, L/s or cfm), so read `unit` with the value. A
fact nobody recorded has no row.

### Reserved

Designed in outline so that nothing above is redone; empty until built.

- **`point`** and **`point_data`** are no longer reserved: Point data,
  below (built in 0.19.0).
- **`account`** — one row per utility account, when accounts become things
  of their own in Utilities, not a number on a meter. A meter then
  points at its account; `account_number` on `meter` stays.

### Not Plenum's

Billing data (bills, budgets) is the owner's, loaded by the owner's own
pipeline into its own database. The contract between the two is one column:
a bill carries the owner's meter number in the same form as
`meter.owner_meter_id`.

## Point data

Designed 2026-12-03. The model publish above sends what a person built; this
sends what the devices say, and keeps sending it. `decisions.md` (2026-12-03
and 2026-12-04) records the calls.

Built in 0.19.0: the switch, `point`, `point_data`, the job that sends, and
what Postgres keeps. Built in 0.19.1: sampling rules (What is kept). Built
in 0.29.0: the copy of past samples (History import). Built in 0.30.0:
points another system holds and sends with its own times (`origin = sync`;
`data-integration.md`, Sync sources). Not built: a sender that runs inside
an existing historian.

### A switch, not a publish

- **One switch a building**, on the Publish page as a fifth line under the
  building: Point data. A person turns it on when they are satisfied with
  the building's point integration; from then on samples flow on their own.
  It reads off, streaming (with the newest sample sent) or changed. The
  action is not called "publish", which everywhere else means one reviewed
  push: it is **Start streaming** and **Stop streaming**. Publishing a
  change to a streaming building's points is **Publish**, because that is a
  person signing off a change, as for a model area.
- **Turning it on** publishes the building's points to `point` and starts
  copying their samples to `point_data` every few minutes. It needs the
  areas the building's points are on published, since a point's owner must
  be in the store: mechanical for equipment, loops and systems, utilities
  for meters, spatial for rooms. No other area is asked for (0.31.1): a
  building with meters and no equipment has no mechanical area to publish. A
  building's points are the points bound to a device whose owner (an
  equipment or meter, a room, a loop or system) is in the building. A point
  whose owner is in no building is in no publish, and is named on the page.
- **Everything already stored goes too.** The samples Postgres holds for a
  point from before the switch are sent first, then the flow continues.
- **A point bound or changed afterwards waits for a person.** It shows the
  line as changed and flows once that change is published, as a model area
  does. Nothing reaches the store that nobody signed off. Its samples wait
  in Postgres and are sent then. Which changes hold a point's samples:
  - **What the number means: held.** Its binding (which object or register
    of which device), its kind, its unit, and for a Modbus point how its
    registers are decoded and scaled. The point's samples stay in Postgres
    from the change until a person publishes, so a value under a new unit
    never lands beside the unit that was published.
  - **How it is described: not held.** Its name, its class, what it belongs
    to, its historian id, whether it is a running total. Its samples keep
    flowing under the row that was published; the row is updated when a person publishes.
  - **A published change applies from now on.** What was sent under the
    earlier setup is not sent again and nothing is taken out of the store.
    Samples that were wrong at the start of a point's life are left for the
    data quality work to find and correct. Because the finished value is
    made when a sample is sent, the few samples between the job's last run
    and the change go under the new setup.
- **Publish all** publishes a change to the points of a building that was
  started, with everything else that changed. It never starts a building.
- **Turning it off** stops the copying. What is in the store stays, and so
  does how far each point was sent: turning it on again publishes the
  points as they are then and goes on from there.
- A meter's points are a building's points: they start with this switch,
  not with the utilities area. One place starts data flowing.

### The tables

**`point`** — one row per published point. Swapped in whole like every
model table. It is the one model table that is not current rows only: a
point that was unbound or removed after it had samples in the store keeps
its row, with `removed_at`, for as long as those samples are there. A
reader who wants the points a building has now filters on `removed_at IS
NULL`; a reader of history finds what every sample was in one table.

| Column | What it is |
|---|---|
| `point_id`, `point_name` | Plenum's id and the display name |
| `class_id`, `class_label` | The Brick class; the definition is in `class` |
| `building_id`, `building_code`, `building_name` | |
| `owner_id`, `owner_name` | What the point belongs to |
| `owner_kind` | `equipment`, `meter`, `room`, `loop` or `system`. A meter's `owner_id` is its `meter.meter_id` |
| `kind` | `number`, `bool`, `enum` or `string`: which value column of `point_data` holds its samples |
| `unit` | From Plenum's unit list. Null for a point with no unit |
| `states` | The names of the point's states, as the device gave them when it was learned, in JSON. For an `enum`, the number in `val_num` to its name: `{"1": "Occupied", "2": "Unoccupied"}`. For a `bool`: `{"false": "Off", "true": "On"}`. Null when Plenum does not know the names (0.41.1) |
| `totalized` | True for a running total, like a meter's dial: usage over a period is the last value minus the first. False when it is not: each sample is an amount for its interval or a plain measurement. Null when it is undecided: an energy or usage point Plenum does not read from a device itself, and nobody has said yet. Also null on a row published before 0.49.1. See *Running totals* below (0.49.1) |
| `setpoint_for_id` | On a setpoint's row: the `point_id` of the sensor it is the target for (ASHRAE 223 `hasSetpoint`), as a person linked them. A sensor can have several setpoints. Null when no link was made: the owner then has one sensor of the setpoint's quantity, or none (0.44.0) |
| `setpoint_for_name` | That sensor's display name (0.44.0) |
| `origin` | `device` (read from a device by Plenum, which stamps the time), `sync` (sent to Plenum by another system that holds it, with that system's times), `generated` (worked out by Plenum from other points) or `historian` (relayed from the existing historian, below) |
| `sample_interval_s` | How often a sample of it is kept, in seconds: expect one row this often. Null when it is kept on change, and for a synced point, whose samples come at the source's own spacing |
| `heartbeat_s` | Set for a point kept on change: a row when its value or a status flag changes, and at least this often. Null for a point on a fixed interval |
| `historian_id` | Its id in the existing historian. Null when it never had one |
| `device_id`, `device_name` | The device it is read from → `device`. Null when Plenum does not read it from a device (0.48.1) |
| `removed_at` | When Plenum published that the point is gone. Null for a point the building has now |
| `equipment_in_service` | False when the point's equipment (or meter) is out of service: the point is no longer read, and nothing it sends from `equipment_service_changed_at` reaches `point_data`. Null otherwise (0.45.0) |
| `equipment_service_changed_at` | The start of the day (UTC) its equipment went out of service. Null otherwise (0.45.0) |

`kind` says which column, with one case to know: an `enum` point's sample
is in `val_num` when the device sends the state's number and in `val_str`
when it sends its text. A point that was published and had nothing sent
before it was removed has no row: there is nothing of it in the store.

**Running totals (0.49.1).** An energy or usage point can be a meter's dial
that only rises, or the amount used in each interval. Both have the same
class, so `totalized` says which.

- **A person's mark decides.** Where nobody set one, a number point whose
  class is Energy Sensor or Usage Sensor, or any class under them, is a
  running total when its `origin` is `device`. With any other origin it is
  undecided. A point of any other class is not a running total. The rule is
  in one place, `ops/totalized.py`.
- **Null means check before doing math.** An energy or usage point that
  another system sends, or that Plenum works out, can be either. Look at its
  samples: if they only rise, it is a running total. Then mark it.
- **Plenum converts nothing.** `point_data` holds the total as it was read.
  A reader takes the last value minus the first. When a value is lower than
  the one before, the counter started again: add up the steps on either side
  of it.
- Data quality looks for counter faults on the same points
  (`data-quality.md`).

**`point_data`** — one row per sample. The one table that is added to, not
swapped, and that keeps every row: no row is deleted by age.

| Column | What it is |
|---|---|
| `point_id` | → `point` |
| `ts` | When it was sampled, UTC |
| `val_num`, `val_bool`, `val_str` | The value, in exactly one of the three, by the point's `kind`. The finished value: scaled and decoded, as Plenum shows it |
| `in_alarm`, `fault`, `overridden`, `out_of_service` | The device's status flags with the sample. Null where the source does not report them |
| `quality` | Null on a plain measured sample. `estimated`: a person filled it (0.20.5), and `source` is `generated`. `excluded`: a person marked it wrong; the row has no value. Null does not mean "good": a finding nobody has decided changes no row |
| `source` | `device`, `sync`, `generated`, `calculated` or `historian`: where this row came from. `sync` is a sample another system sent with its own time. A point's history copied from the existing historian is `historian` even when the point is now read from a device |
| `sent_at` | When Plenum wrote the row |

- Sorted by point, then time; one partition a month.
- **No names on a sample.** The rule "names beside ids" stops here: a
  building at one-minute sampling is millions of rows a day, and a name on
  each would make a rename rewrite history. A reader goes `point` →
  `point_data`.
- **A row sent twice is kept once, and a reader does not see the repeat.**
  The only way a sample is sent twice is a batch the store took whose
  answer never reached Plenum. Three things, in order:
  1. Plenum writes a batch down before sending it. A run that finds one
     still written down asks the store what it holds of it (by the batch's
     `sent_at`) and records that as sent without sending it again.
  2. The table remembers its latest batches and drops one it is given
     again, row for row, on arrival.
  3. The same point and time written again replaces the earlier row when
     the store next tidies its files. Until then a plain `select` would see
     both, which is why 1 and 2 come first.
  So a reader needs no keyword to remove duplicates in normal running.
- The raw value a device sent is not in the store. It stays in Postgres for
  as long as Postgres keeps the sample.

### Devices

Built in 0.48.1. Two tables, published with the building's points.

**`device`** — one row per device Plenum reads points from.

| Column | What it is |
|---|---|
| `device_id`, `device_name` | Plenum's id and the device's name |
| `building_id`, `building_code`, `building_name` | → `building` |
| `building_from` | `points` or `path`: how the building is known (below) |
| `device_group` | The folder a person keeps it in |
| `vendor`, `model` | As the device or the imported list says. Null when unknown |
| `protocol` | `bacnet`, `modbus` or `distech-rest` |
| `address` | The whole address, as Plenum keeps it |
| `host`, `port` | Where Plenum sends. For a device behind a router this is the router's address |
| `behind_router` | True when the device is on another BACnet network, reached through a router. Null for Modbus, where a gateway cannot be told from a device |
| `bacnet_instance`, `bacnet_network`, `bacnet_mac` | The BACnet device instance; the network and address behind the router |
| `modbus_unit` | The Modbus unit id |
| `enabled` | False when a person turned reading it off |
| `point_count` | Points of the model read from it. 0: known, and not used yet |

**`device_serves`** — one row per device, thing and role, every chain
already walked.

| Column | What it is |
|---|---|
| `device_id`, `device_name` | → `device` |
| `item_id`, `item_name`, `item_kind`, `item_class_label`, `item_building_code` | The thing: an equipment, meter, room, zone, loop or system |
| `role` | `points`: some of its points are the device's. `supply`: what the device controls feeds it. `exhaust`: what the device controls draws from it |
| `point_count` | For `points`: how many |
| `via_id`, `via_name` | For `supply` and `exhaust`: the equipment the device holds points of |
| `hops`, `path` | As in `serves`: links on the shortest chain, and one chain in names |

```sql
-- which devices serve a room, nearest first
SELECT s.device_name, d.host, s.role, s.via_name, s.hops
FROM device_serves s JOIN device d ON d.device_id = s.device_id
WHERE s.item_name = 'D2305' AND d.building_name = 'Building A'
ORDER BY s.hops;

-- when a value last came from each device of a building
SELECT d.device_name, max(x.ts) AS newest
FROM device d
JOIN point p ON p.device_id = d.device_id AND p.removed_at IS NULL
JOIN point_data x ON x.point_id = p.point_id
WHERE d.building_name = 'Building A' AND x.ts > now() - INTERVAL 7 DAY
GROUP BY d.device_name ORDER BY newest;
```

- **What a device is.** A connection Plenum reads itself. A sync, Haystack
  or MQTT source's group is not one: Plenum does not know what is behind it.
- **Its building is worked out, and the row says how.** The model does not
  place a device. `points`: where the things its points belong to are; with
  several buildings, the one with the most. `path`: none of its points are
  used yet, and every placed device under the same device path
  (`campus/building/…`) is in this building. A path whose devices are in two
  buildings places nothing. A device neither rule places is not published.
- **What it serves follows the equipment, and what that is a part of.** The
  drive on a supply fan serves the air handler's rooms, though only the air
  handler is linked to them. Which equipment feeds which is in `serves`, and
  is not repeated here.
- **Never whether it is online.** That changes by the minute and belongs to
  whatever watches the network. A row changes when a person changes the
  device or learns it, and then the building's point data reads as changed.
- **`device_serves` is worked out when the store is loaded**, from the
  published `point`, `equipment` and `serves` rows, so it follows a publish
  of any area.
- **Addresses are in the store.** Anyone who can read the data foundation
  can read them. No login, password or token is.

### What Postgres keeps

Every sample lands in Postgres first, and Postgres is not where years of
them live. Samples older than a set number of days are deleted there once
they are in the store: 90 days by default, a setting an admin changes
(Settings, Data foundation). A sample that has not been sent (its point is
waiting for a person, or the switch is off) is never deleted by age. A day
whose samples were all sent is dropped whole; a day that still holds
samples not sent loses only the sent ones. Two edges:

- A sample filed under a topic no point has (its point was unbound) can
  never be sent. It goes when its day passes the window.
- Where no data foundation is set up there is nowhere to send a sample, and
  a day is dropped when it passes the window, sent or not.
 Inside the window Postgres still
holds every sample as the device sent it, whatever a sampling rule kept;
past it, what is in the store is what there is. Plenum's own screens read Postgres
for the window and the store beyond it.

Volume, measured on the first building (3,900 points on 430 devices, every
point read each minute, 2026-12-04): about 5.6 million samples a day. In
Postgres a sample is about 99 bytes, 560 MB a day, about 50 GB for the
90-day window. In the store a sample is 8.4 bytes, 47 MB a day, about 17 GB
a year. So the store is not what volume presses on, and the place to save
is the window (the admin's setting) before it is the rules below.

### What is kept: sampling rules

Every point is read at its device's rate, and Postgres holds every sample
for its window. What goes to the store is decided by the defaults Plenum
ships with, and by any rule an owner adds for a group of points.

- **The defaults are by kind of value.** Analog points (numbers): every
  sample, so as often as the devices are read. Binary and multi-state
  points: on change, and at least every hour. Any other point: every
  sample. A binary point's value is a state, and a row each minute saying
  it is still on adds nothing a reader cannot carry forward; an analog
  value is a measurement, and each reading is one. A default can be set to
  something else, like any rule; the one for any other point cannot be
  removed.
- **"On change" is as read, not the controller's change of value.** Plenum
  compares each reading with the last one kept. A point read each minute
  that goes on and off within the minute shows no change. Catching that
  takes a subscription at the device (BACnet COV), which is the device's
  tuning under Data sources, not a sampling rule.
- **A rule names a group and what to keep.** The group is a kind of value
  (number, bool, enum, string: "binary points") or a Brick class with every
  class under it ("energy sensors"). What to keep is every sample; one
  every so many minutes, on the clock; or one when the value or a status
  flag changes, and at least every so often (the heartbeat).
- **The most specific rule decides for a point**: the nearest class above
  it that has a rule, else the default for its kind of value, else the one
  for any other point.
- **Rules are set by asking**: the agent, an assistant over MCP
  (`set_sampling_rule`, `remove_sampling_rule`), or `plenum sampling` in a
  shell. The dry run says how many points would be kept differently and in
  which buildings. Settings lists the rules in force, each with who set it
  and how many points it decides for; a point's panel says which rule it
  is under. There is no form: a rule is one sentence, and the count is
  what a person needs to see before saying go.
- **A rule is one line, not a mark on each point.** "Energy sensors every
  15 minutes" covers the energy sensor bound next month, can be read, and
  can be taken away.
- **A rule applies to a building from the next publish of its points.**
  Setting it changes nothing in the store: the building reads as changed,
  and a person publishes. Until then its points are kept as they were
  published. It is not a change to what a number means, so nothing is
  held.
- **What a rule keeps.** On an interval: the first sample of each interval,
  counted on the clock from midnight UTC, so a 15-minute point has rows at
  :00, :15, :30 and :45 when the device is read on the minute, and the
  first sample after a gap stands for its interval. On change: a point's
  first sample, each sample whose value or flags differ from the last one
  kept, and one when the heartbeat has passed. Between two rows of such a
  point the value did not change: a reader carries the last one forward.
- **The store says how each point is kept**: `point.sample_interval_s`, or
  `point.heartbeat_s` for a point kept on change.
- **Samples already in the store are not touched** by a rule set later, and
  a sample a rule did not keep is not sent later if the rule is removed.
  Inside the window Postgres still has it.
- **A rule does not change how often a device is read.** That is the
  device's tuning profile (Data sources), and it is what a node's load
  depends on. The driver can read points of one device at different rates,
  but it publishes every point's last value each time, so reading a point
  less often would store a stale value under a fresh time. Rules by group
  are the table a per-point read rate would follow if the driver is ever
  changed to publish only what it read.
- **A class is kept by its name.** A rule on a class a newer Brick no
  longer has is listed as not in use and decides nothing.

### Meters

`meter` is the meter table: it joins to billing on `owner_meter_id` and,
until points are published, to the existing time-series on `historian_id`.
Once a building streams, a meter's readings are `meter.meter_id` →
`point.owner_id` → `point_data`, and `meter.unit` is filled. `building_total`
already says which meter a total is read from; with points a reader has the
number. A total that adds meters stays the reader's sum until generated
points exist.

Billing stays the owner's (below). Where it is kept in Postgres and the
meter table is here, the store can attach that Postgres database and read
its tables in place, so the join on the meter number is one query.

### Moving off an existing historian

An owner who has run a historian for years has two things Plenum does not:
the history, and points the historian makes for itself.

- **History is copied inside the store**, from the owner's existing
  time-series table to `point_data`, where both are in the same store. A
  row is matched to its point by `point.historian_id`, written under
  `point_id` with `source = historian`. Per building, a month at a time, so
  a part that fails is run again alone; the copy is safe to repeat. For each
  point it stops at that point's first sample from Plenum, so the two
  sources do not overlap.
- **The copy ends with a list**: rows in the old table that no point
  claims, and points with no history. The first is also a check on the
  point integration.
- **A point kept in another unit is converted in the copy**, or not copied.
  One point, one unit.
- **What the historian generates or is loaded with** (interval consumption
  from a running total, uploads from a utility) has no device behind it.
  Until Plenum generates or integrates each, it is a point with `origin =
  historian`: no device binding, a `historian_id`, and its new rows copied
  across on a schedule by the same copy. The points with that origin are
  the list of what still depends on the old historian. Its feed into the
  old table, and the old table, stay until that list is empty.
- **Generated points are Plenum points**, built with the data quality work
  that follows this, not views in the store. When one replaces a relayed
  point it takes that point's `historian_id`, and its history is copied
  then.

The order, for the owner this was designed with:

1. Build point data and prove it on one building.
2. Compare that building side by side with the historian, every point
   through its `historian_id`: coverage, gaps, values.
3. Copy its history and start its relay.
4. Run the reader against the new tables, test only (How it is tested).
5. Integrate the other buildings' points; each repeats 2 and 3.
6. Move the readers over, once, for every building. A reader never reads
   one building from the new tables and another from the old.
7. Replace the relayed points as generation and the utility integrations
   are built; then the old feed and the old table go.

Sampling rules were step 5 when this was designed. They were built early
(0.19.1) and are not a step: this owner keeps every sample.

### History import

Built in 0.29.0 (`ops/history.py`, migration 0068). It is the history copy
of the section above, with one thing added: where the rows come from when
the owner has no table in the store yet.

A building that starts streaming has its samples from that day on. The
years before are in whatever held them. History import brings them in,
once per building, so a point is one series from before Plenum to after
it. The samples never pass through Postgres or the web service: at a large
owner's volume they have to move at the speed of the store.

```
a sender                    the store                    the store
(a file, or anything   ->   history_landing         ->   point_data
that can insert)            source id, time, value       point id, time, value
```

From 0.41.0 a sync source's past data needs none of the steps below done
by hand: a person asks on the source (**Past data**), its sender sends a
month at a time, and Plenum runs this same copy for each month as it comes
in (`data-integration.md`, Bring in past data). What follows is what that
runs on, and the way for a file or any other sender.

**The landing table**, `history_landing`, is the one table of the store
that something other than Plenum writes to. Plenum makes it the first time
history import is opened.

| Column | What it is |
|---|---|
| `source_id` | The point's id in the system it came from, as text |
| `ts` | When it was sampled (UTC) |
| `val_num`, `val_bool`, `val_str` | The value, in one of the three |
| `unit` | The unit the source holds a number in, as it spells it. Null: the point's unit |
| `sender` | Which sender and run wrote the row. May be left out |
| `loaded_at` | When the row arrived. Left out, the store writes it |

It has no names, no equipment and no tags: everything a reader needs beyond
the value comes from Plenum's model through the point. It is kept by month
and ordered by (`source_id`, `ts`); of two rows for one id and time the
later arrival stays, and a batch sent twice byte for byte is dropped on
arrival. A row here is not reviewed. Readers do not read it.

**Senders.** The first is a file read on the Plenum host
(`plenum history load`, or **Send a file…**): a CSV with `source_id`, `ts`,
`value` and optionally `unit`, one row a sample. It suits a building's
worth. Anything that can insert into the table is a sender too, with any
ClickHouse client and an account that may insert there. A sender that runs
inside an existing historian and reads its history in bulk is the next
step and is not built.

**The copy** (`plenum history copy`, or **Copy into point data**) runs
inside the store, one building and one month at a time. A landing row is
copied when a published point of the building claims its `source_id`: the
point's historian id, as it was last published. It is written under the
point's id with `source = historian`. A month that fails is run again
alone. A month with very many rows is copied in stretches, so that no one
statement runs long.

The rules:

- **Only published points, under the id that was published.** A historian
  id changed in Plenum counts once the building's points are published
  again. Rows no published point claims stay in the landing table and are
  listed (`unclaimed`), which is also a check on the historian ids.
- **No overlap.** For each point the copy stops at that point's first
  sample of its own: the oldest row in `point_data` whose source is not
  `historian`. A point with no sample of its own yet takes all of its
  history.
  The copy of a month also takes out any copied sample found at or after
  that time (`overlap` in the result; a dry run counts them). There are
  none after a copy by 0.41.1 or later; a copy by an earlier release on a
  host not kept in UTC stopped late by the host's offset.
- **One point, one unit.** Where the landing rows carry a unit other than
  the point's, a number is converted by Plenum's unit table. A point whose
  history is in a unit that cannot be converted, or in more than one unit,
  is left out and the result says why. Rows with no unit are taken to be
  in the point's. Percent and percent relative humidity are one measure:
  history in either is copied onto a point in the other as it is.
- **Safe to repeat.** Only a time the point does not already have is
  added, so copying a month twice, or after more of it arrived, adds what
  is missing and nothing else. A copy never replaces a row.
- **A change of meaning starts the history later.** Where a source id
  meant something else before a date (re-ranged, moved to other
  equipment), the owner sets the date that point's history is taken from
  (`plenum history start`). Plenum cannot see this for itself.
- **Imported samples carry no status flags**, and their `quality` is null:
  nobody has reviewed them.

**A wrong match is the mistake that matters.** A missing historian id means
a point starts with no past. A wrong one puts another point's history
under it. `plenum history remove <point>` takes a point's imported samples
out again (its own samples, and any a person filled or excluded, stay).
The id is then put right, the building's points are published, and
`plenum history copy --again` copies while the rows are still in the
landing table.

**Clearing** (`plenum history clear`, or **Clear landing rows…**) deletes a
building's landing rows once every month of them is copied, so the store
does not hold the history twice. Until then it does.

What Postgres keeps is who did what: each file loaded, each month copied
(when, by whom, how many samples), each start date, each removal. All of
it is listed on Activity.

Not done in 0.29.0, each left for its own release:

- Data quality checks are not run over an imported range, and a finding
  there would not yet say the data was imported.
- A virtual point is not worked out again over the history its inputs
  gained.
- Rows no point claims are removed in the store by its administrator, not
  from Plenum.
- An owner whose history is already in a table of the same store still
  sends it to the landing table. Reading such a table in place is the
  first bullet of the section above and is not built.
- A point bound to a sync source's point has that point's id as its
  historian id from the binding (0.30.7). For every other point, matching
  a source's points to Plenum's is by the historian ids a person gave. Proposing those matches, and checking a match by comparing the two
  systems' recent values, is designed and not built.

Not measured: how long one month of a large building takes to copy. The
tests run it on a real ClickHouse at a few rows.

### How samples are sent

`plenum publish stream`, run every few minutes by a timer on the Plenum host
(runbook 9.1), sends the waiting samples of every building that is
streaming.

- **What it sends.** A published point's samples, while what its numbers
  mean is what was published: all of them, or those its sampling rule keeps
  (What is kept). The value is the finished one, made when the sample is
  sent.
- **How far a point was sent** is the time of its newest sample in the
  store. It moves only when the store has taken the rows. A sample that
  reaches Postgres late (a node catching up after an outage) is still ahead
  of that mark and is sent.
- **A sample is sent once it is a minute old**, so the status flags the
  driver writes beside it are in.
- **A building catching up** is sent a window of time at a time, oldest
  first, about 200,000 samples a batch. A run works for about four minutes
  and the next goes on from where it stopped, so weeks of stored samples
  take several runs and do not hold another building back. Each window
  starts at the earliest sample still waiting, so a point that reports
  nothing (a meter with no readings) or a stretch with no samples is jumped
  over, not walked a window at a time (0.43.1: before, one silent point
  could keep a building from ever being sent).
- **When the store does not answer**, nothing is recorded as sent, the page
  shows the building as not sending with the store's error, and the next
  run sends it. Nothing is lost while Postgres holds the sample.
- **Two runs never send at once**: the second does nothing.

### Not settled

- A point unbound and bound again to the same object is a new point with a
  new id. The samples Postgres still holds under that topic are sent under
  the new point too, beside the removed point's. Whether the new point
  should instead take up where the removed one stopped.
- Whether a removed point's row should ever leave `point`.
- ~~How Plenum reads both stores at once.~~ Settled 2026-12-04: Plenum
  queries the store directly, and data quality works there
  ([`data-quality.md`](data-quality.md)). Built in 0.20.5: fixes are
  written into `point_data` with `quality` set, and the rows they replace
  are kept in `point_data_measured` (the same columns, never deleted
  from). Not built: `point` gaining `checked_through`.

## How a publish is applied

- **What is published is kept on Plenum's side.** The rows for one building
  and area are built from the model and stored in Plenum's own database, in
  place of that building and area's previous rows, with the publish that
  wrote them.
- **The store is loaded from what is kept, never from the model.** Every
  publish reloads each table from the kept rows of every current publish.
  Work that is in the model and not yet published cannot reach a reader, and
  a store that was emptied or restored is put right by any publish.
- **Each table is swapped in whole.** The new contents are written to a new
  table and exchanged with the live one in one step, so a table never shows
  a building half old and half new. The store has no swap across several
  tables at once: a reader can, for a moment, see a building's new `room`
  rows beside its old `lookup` rows. `coverage` and `publish_log` are
  swapped last. Because a table is always made new from the design, a
  change to the design needs no change in place.
- **If the store fails part way**, nothing is recorded as published: Plenum's
  side is rolled back and the next publish reloads every table.
- **Changed since the last publish** is not a date. The rows the model would
  publish now are compared with the rows that were published; any
  difference, a rename or a removal included, shows as changed. A publish
  made under an older version of this design also shows as changed.
- A thing removed in Plenum is gone from the store at the next publish of
  its building and area. A building removed in Plenum leaves the store, with
  everything published for it, at the next publish of the building list.
- Rows that link two buildings (a loop in one with equipment in another, a
  `feeds` link across the street) are kept with the building that published
  them and loaded only while both ends are published. That is how a link
  appears when its second end is published. `serves` is worked out from
  those links at each load.
- **Reversing a bad publish (R-27).** The store holds current rows only, so
  the previous publish is kept on Plenum's side and published again. A
  reader cannot pin an old version in the store; that is the cost of tables
  that need no version filter. Not built yet: today the previous publish's
  rows are dropped when a new one replaces them, and a bad publish is
  reversed by fixing the model and publishing again.

What was settled after the first test read of a real building (0.14.3):

- **The building meter is the total, not the top meter.** The first
  building had the utility company's electric meter and the owner's own,
  both measuring the building, neither under the other: published, the
  total would have been both, added. Putting one under the other fixes the
  sum but makes position say which meter is used, and an owner who wants
  their own meter used would have to draw it above the utility's, which is
  not how it is wired. Brick already has the statement: a Building Meter.
  So the type chooses the meter and the diagram stays the wiring.
- **Two meters with neither typed and neither under the other are still
  added.** That is right for two services, and Plenum cannot tell the two
  cases apart. It says what it will do instead: Utilities shows
  every building's total as it stands, the Publish page names each total
  that adds several meters, and the assistants are told to raise it.
- **The meter left out is published, with what it is.** A reader told only
  the total would not know the second meter reads the same thing.
  `meter_measures.counted_in_total` and `total_meter_id` say so, and are
  worked out at load with `building_total`, so the two cannot disagree.
- `AREA_VERSION` for utilities is 2: a building published under the first
  rule reads as changed until it is published again.

What was settled about the building list (0.14.5):

- **A building's spatial publish carries the building's own record.** The
  list of every building was a step before any building could be
  published. That suits an owner who loaded a portfolio from a space
  system; it means nothing to someone building one building at a time. Now
  publishing a building's spatial area also makes that building's row in
  `building`, and its site, current. Nothing is ever blocked on the list.
- **Only that building's record.** The other buildings' records stay as
  they were last published: publishing one building does not send what
  someone is still editing in another. In Postgres this is a new publish
  of the `buildings` area made of the rows the store held, with this
  building's and its sites' rows replaced; until the list is published
  whole it reads as changed, and `records_changed` counts the buildings
  still to send.
- **The list is not folded into spatial.** A building with no rooms yet
  must still be in `building`, so a reader can say "it exists and is not
  published" and not "no such building"; and a change to a fact on many
  buildings (gross area) is one publish, not one per building. Publishing
  an empty spatial area to get a building listed would mark as published
  something nobody built or checked.
- **Publish all.** One step publishes everything that needs it: every area
  changed since it was published and, since 0.17.7, every area that holds
  something and has never been published (a building's spatial area ahead
  of the areas that wait on it). One transaction, the store loaded once,
  all or none. The confirmation lists every area and marks the ones going
  out for the first time; an empty area is never sent. Until 0.17.7 a
  first publish was left out on purpose, and the only button called
  "Publish all" sent the building records alone: a person who had just
  loaded rooms pressed it and believed the rooms were published. That
  button is now "Publish building records", and an area that is built and
  unpublished reads "needs publishing" in yellow, on Publish and on Home.
  `publish_changed(first=True)` is the operation; without `first` it is the
  earlier behaviour (`plenum publish changed`, and `--first` for all).

## How it is tested

The design is an opinion until a reader has used it.

1. **A question set.** The questions people have asked the agent, plus the
   ones it could not answer before (which air handler serves a room; what a
   building's total is). Each with its right answer for one fully built
   building, taken from Plenum.
2. **Publish that one building.**
3. **Run the agent against the set and score it.** For every miss, the
   table is fixed, not the prompt. Repeat until it passes.
4. **Run the same set through a second model**, since the aim is any reader.

The set is kept and rerun on every later change to this design. Owner
questions and answers stay out of this repository; a synthetic set over the
example building goes in `examples/`.

Then the rest of the owner's buildings are built and published, and only
when all of it is proven are the readers moved over and the old tables
dropped, in one step.
