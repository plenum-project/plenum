# Changelog

What changed in each release of Plenum, newest first. The upgrade steps for
every release, with its migration, are in the table at the end of
[`docs/runbook.md`](docs/runbook.md). Releases before 0.24.0 are described
there and in [`docs/decisions.md`](docs/decisions.md).

## 0.49.2

Every page in the side panel has an icon in front of its name.

- **Sixteen icons, one for each page**, from Home to Diagnostics. The names
  stay: an icon alone does not say "Data integration". The icons are grey,
  and the icon of the page you are on turns the accent colour with its name.
- **The icons stand in one column.** The pages under MODEL and POINT DATA
  were set in from their heading; now every page starts at the same place,
  and the headings and lines keep the groups apart.
- The icons come from the icon set Plenum already uses in the Spatial tree,
  so nothing new is installed. The panel is as wide as before, and a narrow
  window still shows the dropdown.

Web app only. No migration, nothing needs publishing again, and the node
packages are unchanged but for the version number.

## 0.49.1

A point says whether it is a running total, a meter says whether it measures
what the site produces, and a loop names its site.

**Running totals.** An energy or usage point can be a meter's dial, which only
rises, or the amount used in each interval. Both have the same type, so a
reader of the data foundation could not tell whether to subtract or to add up.

- **New on a number point, Totalized**, on its panel in Data integration: a
  tick for a running total. Nobody has to tick the usual ones. An energy or
  usage point that Plenum reads from a device is a running total unless
  someone says otherwise. One that another system sends, or that Plenum works
  out, can be either: it says **Not decided yet** until someone ticks it or
  clicks **Not a running total**. Every other point is not one, until someone
  ticks it. **Use the default** takes your own answer back.
- **Published** as `totalized` in the data foundation's `point` table, at
  the next publish of a building's points. An undecided point is empty there,
  not false, so a reader knows to check before doing math.
- **Plenum converts nothing.** The mark changes no sample. Readers do the
  subtraction. Marking a point does not hold its samples.
- **Data quality looks for counter faults on the points that are marked**,
  or are running totals by default. For points read from a device nothing
  changes. **An energy or usage point that another system sends was taken
  for a running total before, and now is not checked until it is marked.** If a
  meter from a sync source is a running total, tick it.
- For an assistant or the shell: `set_point` and `set_points` take
  `totalized` (true, false or `"default"`), `points` shows it, and
  `plenum points set` takes `--totalized`, `--not-totalized` and
  `--totalized-default`.

**Generation meters.**

- **New on a meter, Generation**, on its panel in Utilities: tick it when the
  meter measures what the site produces, such as solar electricity or solar
  hot water. Not ticked, it measures what the site uses.
- **Published** as `is_generation` in the `meter` table.
- **It changes no building total.** How production counts toward a building's
  use is decided by the building's meter, for example a virtual meter that
  adds what is bought and what is produced.
- For an assistant or the shell: `set_meter` takes `generation`, and
  `plenum mech generation METER yes` (or `no`) sets it.

**A loop names its site.** The `loop` table has `site_id`, `site_code` and
`site_name`. A campus loop, which has no building, has the site it is placed
on. A building's loop has its building's site.

## 0.49.0

Each type of equipment has a standard set of design facts: how it was meant
to run. They are named the same at every site, so an analysis, a design
tool or a simulation that reads one Plenum can read another.

- **Design facts on each type**, under **Design** in an equipment's Facts.
  A chiller has its design cooling capacity, COP, kW per ton, chilled and
  condenser water flows and temperatures, and rated power input. A pump has
  its design flow, head, motor power, efficiency and speed. Boilers,
  cooling towers, fans, air handlers, terminal units, coils, heat
  exchangers, heat pumps, motors, drives, tanks, humidifiers and
  transformers have theirs. About fifty in all:
  [`docs/design-facts.md`](docs/design-facts.md).
- **Empty is fine.** Fill in what is known. Nothing is made up.
- **Each has a unit** (tons, cfm, gal/min, °F). A value can be recorded in
  another unit of the same kind, such as kW for tons or L/s for cfm, and
  the unit is kept with the value. A unit of another kind is refused.
  Plenum does not convert between units.
- **A design schedule loads as a table**, one row per equipment, a column
  per fact. A header can end with its unit in brackets:
  `Design airflow (L/s)`.
- **Published** in the data foundation's `attribute` table, with the unit.
- **Written to ASHRAE 223** as properties of the equipment, each with its
  value, unit, quantity kind, and whether it is a design value or a
  nameplate one.
- A site still adds facts of its own with **Add a fact…**. A site that had
  already defined one of the standard names keeps its label, unit and
  values.
- New units: feet of water and meters of water (pump head), kW per ton.
  `MBH` and `bhp` are now read as units, and a design fact reads `tons` as
  tons of refrigeration.
- Not in this release: connections to the tools themselves, and converting
  values to one unit system.

## 0.48.2

Diagnostics says whether VOLTTRON itself is keeping up on each node, and
whether it stays up. Until now Plenum saw only what follows when it does
not: a device gone quiet, a building behind.

- **New section, VOLTTRON nodes**, one group a node.
- **Polls on time:** the share of the node's polls on time over the last
  hour, with a chart over 24 hours and week by week. It counts the readings
  that did not come and the polls the node's driver skipped because it was
  running behind. Those skips were invisible before: the driver goes on
  sending a device's last values on time for three poll intervals.
- **Processes:** the VOLTTRON platform, its agents and the BACnet or Modbus
  proxy, how long each has run, and the restarts and stalls of the last 24
  hours. Restarts Plenum makes to store new settings are counted apart.
- **New warnings,** on the page, on Home and in alerts: more than 10% of a
  node's polls late or missed in an hour; a VOLTTRON process not running for
  five minutes; a node whose driver runs and reads nothing; more than two
  restarts or stalls in 24 hours. The 10% and the two are yours to move,
  under **Warning lines**.
- `plenum diagnostics` and the `diagnostics` tool for assistants show it too.
- **On each node** the new `plenum_node_credentials` package is needed for
  the skipped polls, processes, restarts and stalls. Without it the page
  counts readings only, and says so.

## 0.48.1

A building's devices are in the data foundation: which controllers, drives
and meters it has, where each is on the network, and what each one serves.

- **New table `device`:** one row per device Plenum reads, with its
  building, name, group, maker and model where known, and its address both
  whole and in parts (host, BACnet instance, network and address behind a
  router, Modbus unit). A device none of whose points are used yet is listed
  too, when the devices filed beside it say which building it is in.
- **New table `device_serves`:** what each device controls or measures, and
  the rooms and zones that serves, with every chain already walked. "Which
  devices serve this room", "which serve the third floor" and "what is
  touched if this one stops" are one filter each. A drive on a fan counts
  for the rooms of the air handler the fan is a part of.
- **Every point names its device:** `device_id` and `device_name` on `point`.
- **Published with a building's point data;** there is no new button. The
  buildings with devices show **streaming · changed** once after the
  upgrade: publish them to fill the tables.
- **Not in it: whether a device is online.** The tables say what is there.
  When a value last came from a device is in `point_data`.
- Ask and assistants connected over MCP are told of both tables.

## 0.48.0

A light way in for any assistant, and a sturdier MCP server: an assistant
is told truly which tools take something away, long lists come in pages,
and what it asks for is under its person's name.

- **A light address: `/mcp/lite`.** Plenum has 209 tools, and their list is
  about 230 KB. An assistant whose client has tool search loads what it
  needs; any other sends the whole list to its model in every conversation,
  and some take no more than 128 tools. The light address offers three
  tools, about 5 KB: `find_tool` finds a tool and says how it is called,
  `read_tool` calls one that only reads, `use_tool` calls any. They reach
  every tool, and each call is held to the same sign-in, role, dry run and
  switch for builds as on `/mcp`. Settings, Access tokens, shows both
  addresses; on the host it is `plenum serve --lite`.
  `docs/connect-an-assistant.md` says which to pick.
- **The whole list is a tenth smaller,** with nothing taken out of it: the
  title repeated for every argument is gone.
- **Tools that take something away say so.** The 24 tools that remove,
  clear, unbind, cancel, undo or replace something whole are now marked
  destructive, which is what an assistant's client goes by when it decides
  whether to ask you first. Until now every writing tool said it was not,
  and every one said it was safe to send twice; none says that now. A dry
  run is still the default, and the switch for builds over MCP is as it was.
- **Long lists come in pages.** `learned_points` and `sync_points` return
  200 rows at a time (`limit`, `offset`, `find`; `unbound` on
  `learned_points`), and `past_data` the ten newest requests without their
  month lists (`months=true` adds them). Each says `total` and
  `truncated`, so an assistant knows when it has only part. One call to
  any of these could fill an assistant's whole context before.
- **A request made by an assistant carries its person's name.** Bring in
  past data, Learn on a sync source and the other requests made over MCP
  were recorded as asked by "agent", so one person's request could be
  taken for another's. They are now recorded as the token's user, as model
  changes already were.
- **Diagnostics times MCP calls.** Pages lists a slow tool beside the slow
  routes, as `MCP <tool>`. A result over 100,000 bytes is written to the
  web app's log with the tool and the caller.
- **The analytics store is now called the data foundation** in the app,
  the docs, the help and what an assistant reads: it is the ClickHouse
  database Plenum publishes to, and what an install is there to build.
  Settings has it under **Data foundation**. Wording only; nothing to do
  on upgrade.

## 0.47.0

Alerts that anyone can set up, email through Microsoft 365, and a warning
when part of a building goes quiet.

- **Alerts are set up in three steps:** who gets them, how your
  organization sends email, and a test. Only the boxes of the way you pick
  are shown, each with a line saying what goes in it. **Save and send me a
  test** says whether it worked and, if not, why, in plain words.
- **Email through Microsoft 365**, beside a mail server and a webhook. It
  uses an app registration and HTTPS only, so it works from a host that is
  not let through to the mail server. `docs/alerts.md` says what to make.
  An install that sends alerts already goes on as it is.
- **A warning when a group of devices goes quiet.** Until now a building
  counted as fresh while anything in it still sent, so a whole protocol
  could stop unseen. Now half or more of the devices a node reads in one
  building over one protocol, at least three, going quiet is a warning.
- **A check after every change to a node.** Diagnostics, Freshness, says
  whether every device that was sending came back after its node took new
  settings, and warns about one that did not.
- **Fixed: BACnet could stop when a node took new settings.** The node
  service stopped the driver's BACnet proxy just after starting the
  driver, and the driver never starts a proxy twice. It now stops it while
  the driver is stopped. The runbook's own restart commands had the same
  order and are corrected.
- **Fixed: `plenum upgrade` stopped with a PermissionError** on a host
  where the node's venv belongs to another user and cannot be read. It now
  upgrades Plenum and gives the commands for that venv, with the wheels in
  a folder that user can read.

### Upgrading

No migration. **Two installs this time:** Plenum on its host, and
`plenum_node_credentials` on each node, for the BACnet fix; restart
`plenum-web` and `plenum-node-sync`. If `plenum upgrade` stops with a
PermissionError, install by hand once: the runbook's Upgrading table has
the commands.

## 0.46.1

The pages are sorted the way the work goes: checks of the model under
Model, checks of the integrated points under Point data.

- **New page: Point check**, under Point data, below Trends. It is the list
  that was **Needs attention** above the Points table on Data integration:
  a point that may be the wrong type, a setpoint not matched to its sensor,
  a number point with no unit, each with its fix, **Undo**, **Matched** and
  **Left as it is**. Pick a building at the top, or all buildings. Nothing
  about how it works changed. The Points tab is the table alone again.
- **Ontology check is now Model check**, after its section of the menu. It
  no longer shows the two point counts; those are on Point check.
- **Old links still work:** `/ontology-check` opens Model check, and a link
  to Needs attention on Data integration opens Point check.
- The help, the docs and the descriptions an AI assistant reads say the
  same. No new tools; the help topic for Point check is `pointcheck`.

### Upgrading

No migration. `plenum upgrade 0.46.1` shows what it will do; `plenum
upgrade 0.46.1 --commit` does it (install with the release's
`constraints.txt`, restart `plenum-web`). The node packages are unchanged
but for the version number.

## 0.46.0

Two things for someone trying Plenum, and for anyone who wants to see what
an AI agent does with a building's data: a page that answers questions
from the analytics store, and a Docker first look that has the store from
the start. And for whoever runs a Plenum host: upgrading is one command,
Brick no longer needs its original file to be worked out again, and two
fixes from real data.

### New: Ask

**Ask**, in the menu, answers questions in plain words from the analytics
store: "What does AHU-1 serve?", "Which zones ran warmest yesterday?",
"Show AHU-1's supply air temperature by hour over the last day." An agent
reads the list of the store's tables, writes a query, runs it and answers
in a few sentences. Under each answer is what it ran: the rows as a table
with **Download CSV**, a chart when the rows are numbers over time or by
name, and **Show query** with the SQL. A few sample questions start it.

- **It only reads.** It has two tools, one to list the store's tables and
  one to run a query, and nothing else. Every query is checked before it
  is sent (one statement that reads; Plenum's own tables only; nothing
  that reaches outside the store) and runs in the store's read-only mode,
  where it cannot change a setting either. Each query stops after 30
  seconds, returns at most 1,000 rows (and says when there were more) and
  may read at most 100 million rows. `docs/ask.md` has the details.
- **The tables come from the store itself,** with the descriptions Plenum
  writes on them, so a table added later is picked up by itself.
- **Everyone who can sign in can use it**, viewers included.
- **It needs a model.** It uses the same connection as the agent panel
  (Settings, Model connection): a model and its API key from any provider
  Plenum supports. Without one, or without a store, the page says so.
- **Nothing is saved.** A conversation is yours alone, kept while you use
  it, and dropped after an hour without a question or when Plenum
  restarts. Each question and each query is listed in Activity, under a
  new area **Ask**; what came back is not.
- **Outside assistants get the same:** the MCP tools `list_store_tables`
  and `query_store` (read-only, any role), and on the command line
  `plenum store-tables` and `plenum store-query "SQL"`. The agent panel
  sees the two tools too.

### Changed: `docker compose up` starts the analytics store

The plain `docker compose up` now starts ClickHouse beside Plenum, sets it
up, gives the sample building a week of made-up values and keeps them
going, which before took `--profile analytics`. Trends, Data quality and
Ask have something to show from the first minute. `--profile analytics`
still works and changes nothing. For a lighter start without the store:
`docker compose up postgres plenum`. The docs now say up front that the
agent and Ask need your own model API key, and where to paste it.

### Changed: the agent panel's conversations

They follow the same rules as Ask's: tied to the person who started them
(another person cannot continue one), dropped after an hour without use,
and no more than 200 kept. Before, they were kept until Plenum restarted,
and anyone with a conversation's id could continue it.

### New: `plenum upgrade`, one command for an upgrade

Upgrading was several steps by hand. From this release:

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum upgrade            # says what it would do; changes nothing
/opt/plenum/venv/bin/plenum upgrade --commit   # does it
```

It finds the latest release on GitHub (or the one named,
`plenum upgrade 0.46.1`), downloads the Plenum wheel and
`constraints.txt`, checks them (the file names, the version inside the
wheel, and the sha256 GitHub publishes for each file), installs the wheel
with the constraints file and the extras already installed, runs
`plenum migrate` with the new code, and restarts `plenum-web`. Where a node
package is installed on the same host, its new wheel is installed too and
`plenum-node-sync` is restarted. Each step is printed as it ends; it stops
at the first that fails and says what was done and what was not.

- **No internet on the host?** Copy the release's files into a folder and
  run `plenum upgrade --from FOLDER --commit`.
- **A restart it may not do** (no password-less sudo, no systemd) is
  printed as the command to run, and the command exits with 2.
- **It will not go back** to an older release unless told `--force`.
- **In Docker** it says to use `docker compose pull && docker compose up -d`.
- It does not do a release's other steps (publishing again, a node on
  another host): the runbook's row for each release still says those.

Since the command comes with 0.46.0, the upgrade *to* 0.46.0 is done by
hand once more (below).

### Changed: Brick is worked out again without the original file

0.45.4 asked for `plenum brick-load --file` with the same `Brick.ttl` as
before, so that each class's quantity is kept. Where that file is lost,
nothing more is needed now:

- `plenum brick-load` with no file works out again what Plenum takes from
  the Brick already loaded, from the copy Plenum kept in its database
  when the file was loaded (checked against the hash kept with it).
- `plenum migrate` (and so `plenum upgrade`) does that by itself, once,
  when a release works out more from Brick than the one before. The
  upgrade to 0.46.0 does it for 0.45.4's quantities.
- Where no copy was kept (the copy packaged with Plenum's `brick` extra
  was loaded, or a file before 0.11.7), the packaged copy is used if it is
  the same release with every class loaded; else Brick's own file of the
  same version is downloaded from Brick's releases on GitHub, checked and
  kept. Offline, it says which file to fetch elsewhere.
- `plenum brick-load --packaged` loads the packaged copy in place of the
  one in use. Before, `plenum brick-load` with no file did that, and
  quietly dropped the kept copy of a file that had been loaded.

### Fixed: a virtual point whose inputs' owner has two spaces in its name

`plenum virtual missing gap` skipped a usage total that reads a meter
whose name has two spaces in a row: inside `[..]` the spaces are folded
into one, and then the name no longer matched. Now changing only what a
point does when an input has no reading keeps its inputs as they are, and
names in `[..]` match whatever their spaces, in virtual points, in
templates and in the checks you write.

### Changed: checks that learn what is usual

- **"Unusual for this point" compares with the same time of day.** It
  compared an hour with every hour of the two weeks before, so a daily
  routine (rooms warming every morning from 7 to 10) was flagged every
  day. Now an hour is compared with the same hour, and the hour either
  side, over those two weeks (three hours either side where there are too
  few). Expect fewer findings from routines, and some new ones where a
  reading is normal for the day but not for that hour (a room at its
  daytime temperature at 3 am).
- **"Only when it differs from usual by at least N" counts from the edge
  of the usual range**, the range a finding shows, not from its middle. A
  reading just outside the range is no longer flagged when N is 2. The
  page now reads "and only when it is outside the usual range by at
  least". A check that has an N set finds less than before.

## 0.45.4

From the owner's look at Needs attention on real data: better placed, but
"Point class vs. name" and "Setpoints and their sensors" are new terms that
will confuse people, and a heating or cooling request, which has no unit,
was asked for one forever.

### Changed: Needs attention is one list of plain sentences

On Data integration's **Points** tab, the two titled sections are one list
for the building chosen, the way Data quality's Clean tab lists what it
found. Each line says what is wrong and asks the fix, with the suggestion
already chosen, and one click fixes it:

- *Valve Position Command on VAV-3 is a valve's point, but VAV-3 is not a
  valve. Put it on a Reheat Valve that is part of VAV-3?* **Change**,
  **Pick another**, **Leave it**.
- *Differential Pressure Setpoint 1A on AHU-1 is not matched to a sensor.
  Match it to Differential Pressure Sensor 1A?* **Match**, **Pick
  another**; tick several and **Match N ticked**, or **Match every
  suggested one**.
- *Fan Speed on AHU-1 has no unit. Set it to %?* The unit box holds the
  suggestion; **Set**, or **It has none**.

Buttons at the top narrow it, with counts: **All**, **Wrong type**,
**Setpoint not matched**, **No unit**. **Undo** takes back the last thing
done. **Matched** lists the matches made, with **Unmatch**; **Left as it
is** lists what was left or said to have no unit, with **Ask again**.
Alike lines (the same point on boxes of one kind, with the same
suggestion) are one line, "107 more like it", with **Match all 108 like
this** and **Show them**. The list is read in one request a building.

A unit is suggested only from units the model already carries: those of
the other points of the same type on the same kind of equipment, or else
of the same quantity, when nearly all of them agree. Otherwise nothing is
suggested. Setting a unit on a point whose data is flowing holds it until
the building's points are published again; the line says so.

The Ontology check's two lines read "N points may be the wrong type" and
"N setpoints are not matched to a sensor", and still link over.

### New: points that rightly have no unit

**It has none** says a point has no unit (a request count): it leaves the
list and the **No unit** count for good, and can be taken back under
**Left as it is**. It is not sent to the store and holds nothing. A type
that is a count by the Brick ontology (Occupancy Count Sensor, On Off
Cycle Count Sensor, Power Cycle Count Sensor) is never asked; neither is
a type an owner added saying it has none. Brick has no request types:
answer **It has none** on those points, or add the type saying so.

MCP: new `needs_attention`; `no_unit` on `set_point`, `set_points` and
`add_point_class`; `points(missing='unit')` and `no_unit` follow the same
rule, and each point says why it has none (`unitless`). CLI: `plenum
points attention`, `plenum points set ID… --has-no-unit` (and
`--ask-unit-again`). Migration 0090. Run `plenum brick-load` once more
(with the same file) so each type's quantity is kept for the suggestions.

## 0.45.3

From the owner's use of Data integration and what an install showed after
its checks had been stopped for a day: binding is done with buttons as
well as by dragging, the checks of what points are moved to where points
are worked on, and the data quality checks no longer hold up the send.

### New: Bind and Unbind buttons on Data integration

Binding was only by dragging, and the small **Remove** on a bound point
was not seen for what it does. Above the middle of the Bind tab there are
now two buttons:

- **Unbind** takes the bound point selected on the left off what it is on.
  It stays on its device.
- **Bind** binds the points picked on the right (not yet in the model) to
  the equipment, meter, loop or space selected on the left, through the
  same naming dialog as a drop.

Each can be pressed only when its selection is made; hovering one that
cannot says what to select. Dragging still works. **Remove** is now
**Unbind** on a point's line and at the foot of its panel, and the Points
table has **Unbind** on each row.

### Moved: Point class vs. name, and Setpoints and their sensors

Both are on Data integration's **Points** tab now, under **Needs
attention** above the table, for the building chosen there. The Ontology
check keeps one line for each, with its count over every building and a
link.

Setpoints and their sensors does more than before:

- each row has the sensors it could be for, the suggested one chosen, and
  **Link**;
- rows can be ticked and linked together (shown first, then **Commit**),
  and the button for every suggested one stays;
- **Linked** lists the links made, each with **Unlink**.

### Changed: a zone's temperature setpoint is never offered a supply air sensor

An occupied or unoccupied heating or cooling temperature setpoint was
offered a box's discharge air temperature sensor as often as its zone
temperature sensor: by the words of their classes they tied. It now goes
by Brick class: a zone's temperature setpoint is never offered a discharge
or supply air temperature sensor, and when its owner, or the spaces it
feeds (a zone and its rooms), has exactly one zone air temperature sensor,
that is the suggestion. A box whose only zone sensor is its own is no
longer asked about at all: that pair is clear. Links already made are not
changed.

MCP: new `setpoint_links`; `setpoints_to_link` and `link_setpoints`
answer in short form (counts, ids and names to act on, the first 20 pairs)
unless `detail=true`: their answers were about 100 KB for 218 pairs. CLI:
new `plenum setpoints links`. Route: `GET /api/points/setpoints/links`.

### Fixed: the data quality checks could hold up the send for half an hour

`plenum publish stream` sends, works out the virtual points, then runs the
checks, in one job every five minutes. After the checks had been stopped
for 22 hours, the first run took one building's 22 hours as one window and
held one transaction for over half an hour, writing its findings one at a
time; no send could start, and the store fell 35 minutes behind.

- A window's findings are written together, not one statement each.
- A building that is behind is checked six hours at a time, each piece
  kept as it is done, so a run that stops loses one piece at most, and the
  page shows how far it has got.
- The run's time is kept inside a building, not only between buildings.
  Once it is spent no other building is started; the buildings checked
  longest ago go first, so the one left out goes first next run.
- The virtual points and the checks get only what the send left of the
  run's whole time, `--total-seconds` (270 by default, under the timer's
  five minutes), at least ten seconds each.
- A run that ended on its time is recorded as one that worked, and
  Diagnostics shows *worked, more to do* instead of warning that the
  checks have not run.

What the checks find is unchanged.

## 0.45.2

From what a utility-meter install showed: totals of hourly meters counted
an hour twice, the data quality checks slowed with every building added,
and Diagnostics warned about synced buildings and listed data sources as
nodes.

### New: a virtual point can leave a step empty when an input has no reading

A virtual point used each input's latest reading for about three steps.
That is right for a level, a temperature or a power, and wrong for a
quantity used in an interval: when one hourly meter of a total had no
reading for an hour, its previous hour was counted again, and the total
held use nobody measured.

Each virtual point now says what it does: **When an input has no reading
for a step**, *use its last reading* (as before) or *leave the step empty*.
Left empty, a step has a value only when every point it reads has a
reading of its own inside that step. Readings that arrive late fill the
empty steps, and so does past data copied in, which is now worked out
again by the virtual points that read it.

- A new virtual point whose class is under Energy Sensor or Usage Sensor
  starts on *leave the step empty*; any other starts on *use its last
  reading*. You can choose either on the form.
- Every virtual point made before 0.45.2 keeps *use its last reading*. The
  upgrade changes no value and holds no point.
- Changing it holds the point until the building's points are published
  again, and its whole history is then worked out again, as a new formula
  does.
- With *leave the step empty*, the check warns when a point it reads has
  readings more or less often than the step.
- A template carries the setting to every point it makes.
- Not covered: a sync source that sends a new value for a time already
  sent. The store keeps the first value (the send takes only samples newer
  than what it has sent of a point), and so does a virtual point reading it.

MCP: `set_virtual_point`, `check_virtual_point` and `set_virtual_template`
take `missing` (`carry` or `gap`); `virtual_points` and `virtual_templates`
show it; new `set_virtual_missing` switches many points at once. CLI:
`--missing` on `plenum virtual set`, `check` and `template set`; new
`plenum virtual missing gap [BUILDING]`.

### Faster: the data quality checks on an install of many buildings

Each building read the whole model again before its checks, so a run cost
about the same for every building however small: 54 seconds for 66
streaming buildings on one install. The model is now read once a run. On a
test database of 60 small buildings beside 5,000 other points, a run with
nothing new went from 5.8 s to 0.3 s, and a run with new samples in every
building from 10.4 s to 4.8 s. What the checks find is unchanged.

### Fixed: one building's failed send stopped the checks for every building

`plenum publish stream` went on to the virtual points and the data quality
checks only when every building's send worked. One building whose send
failed kept the others from being checked, and Diagnostics then said the
checks had not run for hours. Now only a send that sent nothing (the store
not answering) stops them.

### Fixed: Diagnostics warned that the store was behind for synced buildings

A building whose points all come from a sync source (utility data that
arrives a day or two late) showed as days behind in the analytics store,
while Postgres was fresh and the send worked. The store's freshness figures
and its warning now count only the points Plenum reads itself: devices its
nodes poll and MQTT sources it listens to. A new **Sync sources** block
says how long it has been since the source longest out of touch was last
heard from, as Home judges them.

### Fixed: Diagnostics listed data sources as nodes

System and Machines listed every sync, Haystack and MQTT source, and
Plenum's own broker, as a node that had never reported, with advice to
upgrade packages it does not have; **Nodes** under Size of the model
counted them. Only the nodes that read devices are listed and counted now,
as on Data sources and in the `nodes` tool.

### Fixed: Home and Publish were slow while past data was being copied

Each month of past data copied into point data counted as a change to the
model, so Home and Publish worked the whole model out again on every load
for as long as a copy ran: 12 seconds for Home on one install of 83
buildings. Copying past data no longer counts as a change to the model
(migration 0089).

### Upgrading

1. Install the Plenum wheel (with the release's `constraints.txt`).
2. `plenum migrate` (migration 0088: the new setting, `carry` on every
   existing virtual point and template; 0089: past data copies no longer
   count as model changes).
3. Restart `plenum-web`; reconnect AI clients so they see the new tool and
   parameters.
4. Nothing needs publishing again for the upgrade itself.
5. To switch existing usage totals to *leave the step empty*:
   `plenum virtual missing gap` lists the virtual points under Energy
   Sensor or Usage Sensor that would change (a dry run; add a building to
   narrow it, `--all-classes` for every class), then
   `plenum virtual missing gap --commit`. Points a template made are listed
   apart: set it on their template (`plenum virtual template set --template
   NAME --missing gap --commit`). Each changed point is held until its
   building's points are published again: `plenum publish changed`, then
   `plenum publish changed --commit` (or Publish all on the Publish page).
   Its whole history is then worked out again by the next stream runs.

Node wheels unchanged but for the version.

## 0.45.1

### Fixed: one virtual point's formula stopped every virtual point

A virtual point's formula is kept written out with its points' full names
(`[Owner: Point]`, the owner by its name, meter ID or `Name (Building)`).
That text was never checked again after it was written, and the
calculation reads it on every run. A formula typed short (points chosen by
**Add a point**, or written by id or meter ID) could be kept longer than
the 500 characters a formula was allowed, and a sum of ten meters' points
with long names is. The calculation then refused it, and the first such
formula ended the whole run, every run: no virtual point was worked out
any more. Because the same timer runs the data quality checks after the
virtual points, the checks stopped too, while the send went on.

- **The limit for a virtual point is its points (12), not its length.**
  Long equipment and meter names are fine. There is only a bound of
  10,000 characters, and it is checked on the formula as it is kept, so a
  formula that can be saved can always be worked out. A data quality
  check's formula keeps its 500 characters, now also checked on the text
  Plenum writes back.
- **One point that cannot be worked out stops only itself.** It shows
  *stopped* with the reason (Data integration, `virtual_points`), the run
  goes on to the next point, and the run's line on Diagnostics gives the
  point and the reason. A virtual point that reads a stopped one, and has
  nothing of it yet, says so.
- **The checks run after the stream even when the virtual points fail.**
  `plenum publish stream` says the virtual points' error and goes on to
  the checks.

Formulas already kept that were too long are worked out after the upgrade
with nothing to do: they were saved correctly, only read wrongly.

No migration. The node packages are unchanged but for the version number.

## 0.45.0

From feedback from a second campus modelling: seven changes to how the
model reads across buildings, what it can hold about an equipment, and
equipment that no longer runs. Also a short form of the points list, a fix
to its "no unit" filter, and installs that take the library versions that
were tested.

### New: a building in front of a name where buildings mix

Every building has a CH-1, so a list across buildings read "CH-1, CH-1,
CH-1". Where a list mixes buildings, each name now has its building in
front: the building's code when it has one, else its name ("B12 CH-1",
"Plant 2 CH-1"). That is *All buildings* on Mechanical, a campus loop's
members and its diagram, and equipment of another building at the edge of
one building's view. Inside one building names are bare. The stored name
does not change. `find_equipment`, `mechanical` and `mech loops` give
`display_name` and `building_code` beside `name`.

### New: design facts of the site's own

On Mechanical, an equipment's facts have **Add a fact…**: a name, a kind
(number, whole number, text, yes/no), a unit, and whether it is for every
equipment of that type or every equipment. The site's own facts are listed
with **Remove…**; removing one keeps the values already given, shown with
the other facts. MCP `site_facts`, `remove_attribute_def`; CLI `plenum edit
facts`, `plenum edit undefine KEY`. Plenum ships no list of design facts:
each site defines its own. Help says how the asset tag is kept (made by the
site's maintenance or asset system, recorded here so the two join).

### New: a fact that is a web address is a link

A fact whose value starts with `https://` or `http://` (a submittal, a
manual) opens in a new tab, wherever facts are shown.

### New: the nearest classes when a type is not in Brick

`plenum mech classes`, `brick_classes` and the type picker said nothing
when no class matched. They now say there is no such class and name the
nearest ("glycol chiller" → Chiller; "chillr" → Chiller).

### New: what supplies a loop is drawn on its source side

A loop's diagram puts its producers (a chiller, a boiler) and the joints
it takes its water from on the side its water comes from, so it reads
from source to load.

### New: say which way the water goes between two loops

Between two joined loops, which supplies which was always worked out. It
can now be stated: supplied by, supplies, or both ways (two plants that
back each other up), on Mechanical's Campus water list, when connecting,
MCP `set_loop_direction` and `connect_loops(direction=…)`, CLI `plenum mech
loop-direction`. Stored only when stated, and cleared with *worked out*. A
stated direction wins everywhere: Mechanical, its diagrams, the building's
edge and the published `loop` table, which gains `supply_stated` and
`supply_both_ways` (both ways: a row each way). The Brick and 223 exports
do not carry it.

### New: equipment out of service

An equipment decommissioned or shut down for works stays in the model. On
Mechanical, **Service**, **Take out of service…** with the day (MCP
`set_service`, CLI `plenum mech service`); its parts follow, and the dry
run lists every equipment and its points. From that day its points are not
read (node configs, Haystack, virtual points; the device is not switched
off), what a pushed source sends is kept in Plenum but not sent to the
analytics store, data quality and Home leave them out, and Mechanical hides
it behind **Show out of service**, greyed with the day. The published
`equipment` and `meter` tables gain `in_service` and `service_changed_at`,
`point` gains `equipment_in_service` and `equipment_service_changed_at`.
Every change is in Activity. History already stored stays and Trends reads
it. Exports still include it; the status is not expressed there.

### New: a short form of the points list

`points` (MCP), `GET /api/points` and `plenum points list` take
`compact=true` (`--compact`): each point is its id, name, class and unit,
and nothing else. A list of hundreds of points to give units to is then
short to read; `set_points` takes the ids.

### Fixed: "no unit" listed points that never have one

`points(missing='unit')`, `plenum points list --no-unit` and **No unit** on
Data integration listed every point with no unit, an on/off or a state
too. On a building with many of those the list hardly narrowed, and its
length did not match the count beside it. They list the number points
with no unit now, the ones counted.

### Changed: installs take the library versions that were tested

- `constraints.txt` at the top of the repository holds the version of
  every library Plenum and its extras install, as tested for this release.
  The runbook's install and upgrade lines, the README, the image and CI
  install with it (`pip install -c constraints.txt …`), and a release
  attaches it beside the wheels. A new install no longer takes whatever
  version of a library is newest that day.
- `pyproject.toml` caps the libraries whose next release could break
  Plenum: `anthropic` below 3 (2.22 tested), `brickschema` below 0.10 (0.9.0
  tested) and `pyshifty` below 0.8 (0.7.0 tested).
- `compose.yaml` runs fixed releases: Postgres 17.12 and ClickHouse
  26.8.69.10 (a long-term support release), not `17` and `latest`. A first
  look whose store was made by a newer ClickHouse may need the store's
  volume removed (`docs/docker.md`).

### Upgrading

1. Install the Plenum wheel with the release's `constraints.txt`:
   `pip install -c constraints.txt plenum-0.45.0-py3-none-any.whl`
2. Run `plenum migrate` (0086 adds the stated loop directions, 0087 the
   equipment status).
3. Restart `plenum-web`.
4. Run `plenum publish changed`. It is a dry run and lists the mechanical
   and utilities areas whose published tables gain the new columns. Then
   run `plenum publish changed --commit` to publish them. Point data needs
   no publishing again.
5. Reconnect an AI client so it reads the new tools.

The node packages are unchanged but for the version number.

## 0.44.2

### Changed: Home shows synced points apart from sampled ones

Home judged every bound point by the age of its newest sample. That is
right for a device Plenum reads itself, and wrong for a point another
system sends: a sync or Haystack source sends samples with its own times,
which can run hours or days behind (utility interval data does). A building
fed by a sync source showed **stopped** in red while its source was sending
as it should.

- **A Synced column beside Sampling.** It counts the building's points that
  a sync or Haystack source sends and says *synced* when the source has
  been in touch lately, *out of touch* when it has not, with when it last
  was. **Devices** and **Sampling** now cover only the devices Plenum reads
  itself (through a node or an MQTT broker). A sync source's sites are no
  longer counted as devices; the totals at the top count sync sources on
  their own.
- **Needs attention:** a sync or Haystack source that is out of touch is a
  line of its own ("sync source *name*: out of touch"), counted in its bound
  points, and no longer one of the failing devices. One that has never been
  in touch while points are bound to it is a line too, not blocking.
- `overview` (MCP and the agent) gives each building `synced`,
  `sync_sources`, `synced_at` and `syncing`, and the totals `sync_sources`.

Data quality already left synced points out of **Missing** (a point with no
fixed interval has nothing due), and the point panel already said *synced*.
Nothing changes there.

No migration. The node packages are unchanged but for the version number.

## 0.44.1

### Fixed: "Setpoints and their sensors" asked about pairs that are plain

On a real building the new check listed 623 setpoints, almost all of them a
VAV box's zone temperature setpoints. The box also has a discharge air
temperature sensor, and the check counted any sensor of the same quantity
(temperature) as a candidate.

- A sensor is now a candidate only if it fits the setpoint best: the same
  quantity, and as many words of its class in common, leaving out words
  that say when a setpoint applies (Effective, Cooling, Heating, Occupied,
  Max, Min ...). An Effective Cooling Zone Air Temperature Setpoint fits the
  Zone Air Temperature Sensor; two remote Chilled Water Differential
  Pressure Sensors still fit their setpoints equally well and are listed.
- Links already made are unchanged.

No migration. The node packages are unchanged but for the version number.

## 0.44.0

### New: which sensor a setpoint is for

A loop's pumps often hold a differential pressure at two or three remote
sensors, each with its own setpoint, and all of them are points of the
loop. Brick puts them there and stops: nothing said that setpoint 1A is the
target for sensor 1A, so a fault rule that compares what is measured with
what was asked for had to guess from the names. Running fault rules on a
real building is what showed it.

- **A link between two points: this sensor, held to that setpoint.** It is
  ASHRAE 223's `hasSetpoint`. A setpoint is for one sensor; a sensor can
  have several (a zone's heating and cooling setpoints). Both must measure
  the same kind of quantity.
- **Ontology check, new section "Setpoints and their sensors".** It lists
  each setpoint whose owner has more than one sensor of its quantity and no
  link that says which. When the names pair them (the same qualifier after
  the class, "1A" and "1A"), one button links them all, after a dry run. A
  setpoint whose owner has one such sensor is not listed: that pair is
  clear.
- **In the analytics store.** The `point` table has two new columns,
  `setpoint_for_id` and `setpoint_for_name`, on a setpoint's row. They
  reach the store at the building's next publish of point data.
- **In the ASHRAE 223 export:** `s223:hasSetpoint`.
- **For an assistant and the command line:** `setpoints_to_link`,
  `link_setpoints` and `unlink_setpoint` on the MCP server, and
  `plenum setpoints list | link | unlink`.
- Not yet: a 223 file read in does not bring its `hasSetpoint` links with
  it.

### Tidied: the Ontology check page

- The page reads the same way top to bottom. It has five sections (with
  **Setpoints and their sensors**, above), and
  each one has a heading, one line saying what it checks, its release box
  (Brick and ASHRAE 223), its button and its results:
  - **Brick**: is every class one Brick has, and is every link one Brick
    allows?
  - **Point class vs. name** (was "Classes too general for their names"):
    points whose class says less than their name does.
  - **ASHRAE 223**: the same model, checked against Standard 223's rules,
    one building at a time.
  - **Read in a 223 file** (was "223 files read in"): bring in a building
    handed over as a 223 model.
- The long explanations moved to the page's Help.
- Every check button says **Check**, then **Check again**. The two release
  boxes have the same **Check a newer release** button and the same
  version line. Table headers are in sentence case throughout.
- The 223 columns are **Fails the standard** and **Missing info** (were
  "Against the standard" and "Not recorded yet"), with a tip on each.
  `plenum s223 check` uses the same words.
- 223 findings read as plain sentences: the standard's backticks are gone,
  and a rule about the thing listed under it says "It" where the standard
  says "X".

### Fixed: a tree root name that several things share

- Asked for a location by a name that more than one thing has (every
  building has a "Level 02"), the tree tool, `plenum tree` and the API
  gave back the matches without saying which building each was in, so a
  reader could take one building's rooms for another's. Now the name is
  refused, and each match is listed with its building. Ask again as
  "Level 02 (North Tower)", or by id.

No migration. The node packages are unchanged but for the version number.
0.43.2 was never released on its own: it ships inside 0.44.0.

## 0.43.1

### Fixed: a building's point data stuck behind a point with no samples

- When one point of a streaming building had never had a sample (for
  example a utility meter that reports nothing), the send started that
  building from the oldest sample in Postgres on every run and walked the
  empty days a window at a time. With many buildings streaming, each run
  ran out of its share of time before it reached the waiting samples, so
  the building's other points stopped reaching the analytics store, and
  Diagnostics warned that its newest sample there was days old.
- Each run now goes straight to the earliest sample still waiting. A
  building that was stuck catches up within a few runs of the upgrade;
  nothing needs doing by hand. Samples that reach Postgres late are still
  sent as before.

### Labelled: building codes and entity classes

- A building's code is shown as "code 1234" (with a tip saying what it
  is) on Home, Publish and Wiki, not as a bare number beside the name.
- The detail panels say what their first line is: "class ..." for a
  location, point, equipment, zone, meter and custom item, "in ..." for
  where it is, and "its id there" for a point's id on its device.

### Upgrading

No migration. Install the Plenum wheel and restart `plenum-web`; the node
wheels are unchanged but for the version.

## 0.43.0

### Campus loops: plants that serve several buildings

A campus (district) chilled water loop runs from central plants to many
buildings. Brick already models it: the campus loop and each building's
loop are loops, and they are joined by equipment that is on both (the
building's heat exchanger, or, where the campus water runs straight
through, its entry pumps or valve). Plenum now builds and shows it that
way, with no made-up "connection" or "piping" equipment.

- **Connect to a supplying loop…** on a selected loop (Mechanical, Systems
  and loops) joins a building's loop to the campus loop across the
  equipment both share; that equipment is put on both loops. MCP
  `connect_loops`, `plenum mech connect-loops LOOP SUPPLIED_BY VIA...`.
- **Which loop supplies which is worked out**, not stored: the side with
  the chillers or the plant on it supplies the other, else the loop reaching
  more buildings. A loop's details show "Supplied from Campus CHW across
  HX-1"; the campus loop lists what it supplies.
- **The building filter stops at the building's edge.** With one building
  showing, equipment in another building that this building's links reach
  is listed greyed, "(in Plant 2)", and nothing beyond it is followed, so
  one building on a campus loop no longer shows the whole campus. The
  plants on the loop that supplies the building are shown the same way.
- **A loop placed on the site** (the campus loop) shows in each of the
  site's buildings, ready to join to.
- **Published once, on the site.** The `loop` table has one row for a
  campus loop, with no building, whichever buildings are published, and it
  is no longer counted as "in no building". Each loop row names the loop
  that supplies it and the equipment it is joined across
  (`supplied_by_loop_id`, `supplied_by_loop_name`, `via_equipment_id`,
  `via_equipment_name`). `loop.building_id` and `loop_member.building_id`
  may be null; `loop` is ordered by `loop_id`.

Help (Mechanical, "Campus loops") walks through it with an example. Not in
this release: the ASHRAE 223 export does not yet give a heat exchanger its
two water sides; it lists the exchanger as a member of both loops.

### Upgrading

No migration. Install the Plenum wheel and restart `plenum-web`; the node
wheels changed only in their version number. Publish the mechanical area of
the buildings on a campus loop again so the `loop` table takes its new
columns. Reconnect an AI client to see the new tool.

## 0.42.1

### Start streaming all

Publish had **Publish all** for every building that needs publishing, but
point data had to be started one building at a time. **Start streaming all
(n)…** on the Publish page starts every building with bound points whose
point data is not streaming, in one confirm. It lists them with their point
counts first, and names the buildings left out because an area their points
are on is not published yet. Hidden buildings are left out. A building that
fails does not stop the others. Command line: `plenum publish start --all`
(a dry run without `--commit`).

### Fixes from a second campus building its model over MCP

- **Mechanical refuses a meter.** Linking a meter to a loop or a feeds link
  on Mechanical (`relate`, `plenum mech link`) said "written", but
  Mechanical never shows meters, so the link was never seen. It is now
  refused and points to Utilities (`meter_link`).
- **Making zones keeps the medium.** `add_zone` and `add_zones` replaced
  box-to-room links that had a medium (air) with zone links that had none.
  The box's link with the zone now takes it; a box whose room links
  disagreed is named in the result. Removing a zone puts the medium back on
  the room links.
- **"ft²" is a Brick unit.** The Brick export read only "ft2" and "sqft",
  so an area in "ft²" left the unit off and the Ontology check failed the
  demo building. "ft²", "m²", "sq ft", "sf" and "sqm" are read now, and the
  demo writes "ft2".
- **A room with a blank name is named by its number.** A room load whose
  name column is blank for some rooms named them by the load's key
  (building, level and room joined). The mapping builder now falls back to
  the room number (and a building to its code): mappings take a
  `name_fallback`.
- **The ASHRAE 170 space type is asked only of healthcare rooms**: a
  healthcare room class, a building classed Hospital or whose primary
  function names health care, or a building where some room already has
  one. Academic and office buildings no longer show it on every room.
- **An equipment import onto a system says so.** Equipment put on a system
  and no loop is on no diagram; the import result now says to add a loop
  under the system.
- **`plenum mech loops` names the building** of each equipment on a loop
  that spans buildings ("CH1 (Plant A), CH1 (Plant B)").
- **Systems fold.** On Mechanical, Systems and loops, a system has an arrow
  to fold its loops.
- **Classes too general:** a heat meter's "heat flow" point classed as
  thermal power is no longer flagged.

### Upgrading

No migration. Install the Plenum wheel and restart `plenum-web`; the node
wheels changed only in their version number. Reconnect an AI client to see
the updated tool descriptions.

## 0.42.0

### A point says what it is, not only its name

A reheat valve's command bound to its VAV box as a plain Valve Position
Command is valid Brick, so the ontology check passed it. But it says
nothing about which valve it opens, and a fault rule that has to tell a
heating valve from a cooling valve cannot use it. Brick's answer is to put
what a valve controls on the valve: a Reheat Valve, Chilled Water Valve or
Hot Water Valve that is part of the box or air handler owns the command.

- **Classes too general for their names.** A new panel on the Ontology
  check page (and the `too_general` tool, `plenum too-general`) lists
  points whose class or owner says less than their names do: a valve
  point on its equipment instead of on a valve, and a point whose device
  name says one kind of quantity while its class says another (an airflow
  command classed as a valve command). Where the words name the valve, the
  fix is named. It reads only.
- **Move points.** A point can now be handed to another owner, or to a
  part of its own equipment that is made on the way (`move_points`,
  `plenum edit move-point`, and one button on the panel above for every
  valve the words name). The point keeps its id, its binding and its
  history; only whose point it is changes. Publish the building afterwards.

### Virtual points: meters that share a name are told apart

- **Pickers show each meter's building and meter ID**, and a formula that
  names an owner several meters share is refused with the choices listed
  instead of guessed. An owner can be written by meter ID or as
  `Name (Building)`.
- **A meter's virtual point shows the meter tree.** The form shows the
  meter above, the meters under it with their points, and a button that
  adds the submeters' usage points.
- **Points from a sync source:** the default step now follows their
  sample spacing, and the form lists what a formula can use.
- A new read-only tool, `virtual_meter`, gives an assistant the same view.

## 0.41.1

### A point's state names reach the store

A multi-state point's samples are numbers: 1, 3, 6. What each number means
was known only on the controller, so a reader of the store, a person or an
assistant, could say that a zone was in mode 6 and not that it was
unoccupied.

- **`point.states` in the store.** The published `point` table has a new
  column, `states`: the names of the point's states as the device gave them
  when it was learned, in JSON. For a multi-state point it is the number in
  `val_num` to its name, `{"1": "Occupied", "2": "Unoccupied"}`; for an
  on/off point, `{"false": "Off", "true": "On"}`. It is null when Plenum
  does not know the names. The column says so in its own comment, so an
  assistant that reads the store's descriptions finds it.
- **Controllers read over REST give their state names at Learn.** Learn now
  asks such a controller for each multi-state object's state text and each
  binary object's active and inactive text, as Learn of a BACnet device
  already did. The question is asked apart from the rest of Learn: a
  controller that does not answer it is learned as before, with no names.
- **To get the names for points learned before this release:** Learn the
  device again, then publish the building's point data. Nothing else about
  the points changes, and no sample is rewritten.

- **Fixed: on a host not kept in UTC, copied history ran past a point's own
  samples.** History is copied up to a point's first sample of its own. That
  time was handed to the store with no time zone, and the store's client
  reads such a time as the host's local time, so on a host eight hours
  behind UTC the copy stopped eight hours late and left copied samples among
  the point's own. Every time Plenum writes to the store now says it is UTC.
  Hosts kept in UTC were never affected.
- **A copy takes the overlap out.** Copying a month now removes any copied
  sample that lies at or after its point's first sample of its own; a dry
  run counts them (`overlap`). On an affected host, after upgrading, copy
  again the month in which each building began streaming:
  `plenum history copy BUILDING --month YYYY-MM --again` (a dry run first,
  then `--commit`). The point's own samples are not touched.
- **The UI's build tool is updated** past an advisory on its development
  server (GHSA-p4f5-76q4-ffq7). The development server is not part of an
  installed Plenum; the built pages are unchanged in what they do.

No migration. The node packages carry the same version; the controller
package changed (it holds the code Learn uses), the credentials package did
not.

## 0.41.0

### Bring in past data: ask a sync source for its history, in Plenum

A sync source sends what is new. The years it holds from before Plenum
reached Plenum only when somebody ran the sender by hand on the source's
side for a span of dates, and somebody then asked Plenum to copy what had
landed. Now a person asks once, on the source, and the two systems do the
rest.

- **Past data, on a sync source.** On Data sources, Sync sources, **Past
  data** on a source's row: pick a site (or every site with points) and how
  far back, and click **Bring in past data**. Plenum holds the request. The
  source's sender picks it up at its next call, sends a month at a time,
  newest first, to the landing table in the store, and Plenum copies each
  month to the points as it comes in. The panel shows each month: waiting,
  being sent, being copied, in. An admin's.
- **A point knows where its past data comes from.** Only points that claim
  one of the source's ids by their historian id are asked for, and binding
  a source's point fills that in. A point read from a device that carries
  the source's id counts the same. Points nothing claims are not read at
  the source.
- **A second ask is small.** Plenum keeps how far back each point has been
  sent. Asking again sends only points bound since, or months further back.
- **It stops and says why.** A month that cannot be sent or copied stops
  the request with the reason; **Try again** takes it up. **Cancel** stops
  it and keeps what was copied.
- **Any sender can do it.** Two calls are added to the three a sender makes
  (`GET` and `POST /api/sync/past`), and `/api/sync/wanted` says when a
  month waits. The reference sender in `examples/sync-sender/` does it, and
  so does the sender in `contrib/skyspark-pod/` (its pod is rebuilt: install
  the new one). A sender needs its own settings for the store.
- **Everywhere.** `plenum sync past`, and the tools `past_data`,
  `bring_in_past_data`, `cancel_past_data` and `retry_past_data`.

### Fixed

- **A dry run of a history copy says what it would add.** With `again`, a
  dry run reported nothing to add when the real copy went on to add rows.
  A dry run now counts, in the store, the samples the copy would add
  (`would_add`, for the run and for each month), which is less than the
  landing rows when the points already have some of them.

## 0.40.3

### Correcting stored samples and working out virtual points open the store

Two parts of Plenum failed the first time they opened the analytics store
themselves. Both looked for the store connection in a module that does not
have it, and stopped with `module 'plenum.ops.core' has no attribute
'open_store'`.

- **Correcting samples after an adjustment.** After a point's Adjust or
  Convert is changed and published, **Correct them…** on the point (also
  `plenum points correct`, `plenum points undo-correction` and the
  assistant's tools for them) rewrites what is already in the store. It
  failed for every point, on the count before anything is written, so no
  sample was changed by a failed try.
- **Working out virtual points.** The run that follows each stream of
  samples, and `plenum virtual run`, stopped with the same error as soon as
  one virtual point was ready to be worked out. Drawing a formula before
  saving it failed the same way.
- The tests handed a store in, so they never took the path a person takes.
  There is now a test of each with no store handed in, and one that reads
  every module of the service layer and checks that each name it takes from
  an imported module is there.

No migration. Nothing in the store or the model needs putting right: a
correction that failed can simply be run again.

## 0.40.2

### History in a unit spelled another way is copied

A copy of history leaves a point out when its history is in a unit that
cannot be converted to the point's. Two cases were left out that are the
same measure under two spellings.

- **Air changes per hour.** "ACH", "AC/h" and "air changes per hour" now
  mean the unit Plenum keeps as `/h`. A point whose source writes the unit
  that way also stops showing it as unmapped.
- **Percent and percent relative humidity.** History in `%RH` is copied
  onto a point in `%`, and the other way, with the numbers as they are.
  **Convert** on a point's Adjust accepts the pair too.
- Points that were left out for either reason are filled by copying the
  same months again: a copy only adds what is missing.

## 0.40.1

### A sync source keeps its own arrangement inside a site

A sync source opened as its sites, then every equipment of a site in one
long list. A source that arranges its equipment by floor and room lost
that on the way in.

- **Floors, rooms and parts inside a site.** A point in a source's list may
  say where its equipment is inside its group (`equip_path`). On Data
  integration the site then opens the way the source arranges it: a floor,
  its rooms, their equipment, and an equipment that others are part of
  opening to its own points and its parts.
- **Nothing bound moves.** A site is still one group, with the same name,
  so points already bound stay bound. A source that says nothing is shown
  as before.
- **Two equipment of one name in two rooms** are two entries, each with
  its own points. The find box also finds a floor or a room by name.
- **The pod for SkySpark sends it** (`contrib/skyspark-pod`, 0.40.1): the
  spaces an equip is in, then the equips it is part of. Install the new
  pod and send the point list again to see it.
- **The side menu's group titles read as headings.** Model and Point data
  are darker and heavier, with a line above, and their pages sit in from
  them.
- No migration.

## 0.40.0

### The sample building has values: Trends and Data quality on a first look

The sample building had thirty points and no values, so the two pages
that show what Plenum does with point data were empty on a first look.

- **`plenum demo values --commit`** writes made-up values for the sample
  building's points: a week back the first time, one a minute, and up to
  now each time it is run again. They come from a small model of an air
  handler and its boxes on a working-day schedule. No device is read.
- **Faults planted on purpose** for Data quality to find and for you to
  clean: missing data, a stuck value, a spike, a reading out of range and
  a device that stopped.
- **Said to be simulated on every page.** The web app shows **Simulated
  values** at the top, the building's wiki page lists the planted faults,
  and `plenum status` and the `status` tool say so, so an assistant
  reports them as simulated.
- **With Docker it is one option.**
  `docker compose --profile analytics up` now also writes the values,
  publishes the sample building and keeps its samples going to the store.
  `PLENUM_TRY_VALUES=no` leaves them out.
- **The sample building's points say what they are.** `plenum demo` now
  classes each point (a supply air temperature sensor, a damper command),
  which is what lets Data quality check a temperature as a temperature.
  A sample built before this gets the same the first time values are
  written.

Only the sample building can get made-up values: anywhere else the
command refuses. No migration, and nothing changes for an install with
real buildings. The node packages are unchanged but for the version
number. The design is in `docs/demo.md`.

## 0.39.0

### Read a project's ASHRAE 223 model in

Plenum could say its model in ASHRAE Standard 223. It can now take a
complete 223 model in: the file a project hands over, with how everything
is physically connected.

- **Read a 223 file into a building.** On **Ontology check**, under
  **223 files read in**: choose the building, pick the file. It is read
  first and nothing is kept until you say so.
- **It matches before it makes.** Equipment and spaces are matched to what
  the building has by name, and points by their BACnet device and object,
  so points you already have keep their bindings and history. The rest is
  made new.
- **Inlets, outlets and connections are held.** Each equipment's
  connection points, the ducts, pipes and wires between them, the
  junctions, the sensors and where they observe, and the part of each room
  a system serves. Mechanical shows an equipment's **Inlets and outlets**.
- **What feeds what follows from the connections.** An outlet joined to an
  inlet is a feeds link, with what flows along it. Return ducts and pipes
  are held as connections and make no link, so "what serves this room"
  still reads one way. Publish the building again and the store's `serves`
  rows have them. No published table changes shape.
- **Nothing in the file is dropped.** What Plenum has no place for is kept
  as said and written back. `plenum s223 export --as-read` writes the file
  back with the names it came with. Tried on the 22 published example
  models of the 223 project: no named statement lost.
- **An import can be taken out again**, as one piece. What it only matched
  stays as it was.
- **A sample to try.** The air system of the sample building ships as a
  223 model. **Try the sample file**, or
  `plenum s223 import "Demo Building" --sample`.
- **For an assistant:** `s223_import`, `s223_imports`,
  `s223_import_remove`, `s223_connections`; `export_223` takes `as_read`.
  Command line: `plenum s223 import`, `imports`, `remove-import`,
  `connections`.

Not in this release: drawing or changing connections by hand. They come
from a file. Not yet tried on a real project's handover file, only on the
published examples and the sample.

### Fixed

- **The `s223` extra is back.** Installing with `[s223]` brings the
  validator the 223 check needs. The line was lost from the 0.37.0, 0.38.0
  and 0.38.1 packages: pip warned and installed without it, and the
  container image had no validator. A host that got the validator with
  0.36.0 kept it and was not affected.
- `plenum s223` says what is wrong in one line where it printed a
  traceback (a building it cannot find).

Migration 0083 adds tables and changes nothing stored.

## 0.38.1

### Data quality: see every building at once

The Data quality page showed nothing until you chose a building, so with
several buildings you could not tell which one had a problem without
opening each.

- **All buildings.** With **Building** set to **All buildings**, the Clean
  tab lists every building whose samples are checked, each with how much
  is waiting for you in it. The worst are first: buildings with something
  on a critical point, marked with how many, then by how much is waiting.
  A line also says how many are still going on and how many are outages.
  Click a building to open its list.
- **The same number in the building list.** Each building in the
  **Building** list has its count after its name.
- **The number is the one the building opens on.** It is counted the way
  the building's own list is: the last 7 days, what nobody has dealt with
  and what is waiting on a repair and still going on, an outage once.
- **It says when it does not know.** A building that is not checked yet,
  is not streaming, or whose last run of the checks failed says so on its
  line.
- **For an assistant and the shell too.** The MCP tool
  `data_quality_buildings` and `plenum quality buildings` give the same
  list, so an assistant asked "where are the data problems?" no longer has
  to read each building in turn.

No migration. The node packages changed in version number only.

## 0.38.0

### The agent works with other AI providers

The agent in the web app could reach a model two ways. It now has seven,
and the list is open-ended.

- **Providers by name.** Settings, **Model connection**, **Provider** now
  lists Anthropic, AWS Bedrock, Google Gemini, Mistral, OpenAI and xAI
  Grok. Choose one, name the model, paste your key. Plenum knows each
  one's address.
- **Other or local.** The last choice is any other server that answers the
  chat-completions API: another provider, a gateway of your own, or a
  program that runs an open model on your own machine. You give its
  address; a key only when it asks for one.
- **Nothing is chosen for you.** On a Plenum with no model yet the list
  starts at **Choose a provider**. An install that already has a model
  keeps it, unchanged.
- **More tools than a provider accepts.** Plenum has more than 180 tools
  and the best-known limit is 128 in one request. Over these providers the
  agent is sent the tools that read, the most used first, and reaches the
  ones that change something through two general tools: one finds a tool
  and reads how it is called, one calls it. Nothing is out of reach, and a
  change still waits for your **go**. **Tools sent at once** lowers the
  number for a small model.
- **Test connection says what is wrong.** A refused key, a model the
  provider does not have, a model that cannot use tools, a wrong address:
  each is said in plain words, with what the provider answered.

What to know before you rely on it:

- The agent needs a model that can use tools. How well it works depends
  on the model: a small one may choose badly among this many tools.
- This release was tested against a stand-in for these providers, built
  from their published API, and not yet against each provider's own
  service. If yours answers differently, **Test connection** and the
  panel show what it said; please open an issue with that text.
- The first two providers work exactly as before.

### Rules that learn are quiet on steady points

Tried on a real building, the new "Learn what is usual" rule flagged
rooms that a controller holds within a fifth of a degree for reading half
a degree higher: 185 times on 72 of 217 room sensors. Nobody wants to see
that.

- Plenum now ignores moves that small by itself. A room is flagged when
  it is far from usual in a way a person would notice, not only far
  counted in its own tiny spread.
- The form has one more box: "and only when it differs from usual by at
  least", in the point's own unit. Type 2 to hear only about two degrees
  or more. Left empty, Plenum decides.
- By asking or from the shell: `least` on `set_data_quality_check` and
  `look_for_data_quality`, `--least` on `plenum quality custom` and
  `look`.

A rule saved in 0.37.0 keeps working and becomes quieter. Findings it
already made stay listed.

### Upgrading

Install the wheel, run `plenum migrate` (migration 0082 adds one column
to `quality_check`; nothing stored changes) and restart `plenum-web`. Nothing new is
downloaded: the one library this uses was already part of Plenum. An
existing model connection is not touched. The node packages are unchanged
but for the version number. With Docker, `docker compose pull` and
`docker compose up`. Read the Help button on Settings.

## 0.37.0

### Rules that learn what is usual

Every rule so far needs you to say what is wrong: a limit, a length of
time, a formula. A room sensor that reads 80 is inside every limit, and
is still wrong for a room that sits at 71.

**Learn what is usual**, on the Rules tab of Data quality beside Write a
formula, makes a rule that takes what is usual from each point's own
history. Choose a kind of point and one of three things to flag:

- **Readings far from what the point has read lately**: an hour far
  outside the two weeks before.
- **Readings that are wrong for the time of the week**: an hour far from
  what the point reads at that time of the week. A fan running at night.
- **A point that moved to a new level and stayed**: two days running
  that are both higher, or both lower, than the two weeks before. A
  sensor that drifted, or a setpoint somebody changed.

Choose how easily it flags, press **Try it on the last 31 days** to see
what it would have flagged, each with what it read and what was usual,
and save it. What it finds is listed on Clean like anything else.

Things to know:

- None of these is on until you add one.
- They only add to the list. Plenum cleans nothing because of them.
- A point is left alone until it has enough history (three days to two
  weeks, by the rule), so a new building is quiet at first.
- They look once an hour is over (a day, for a point that moved), so a
  finding appears up to an hour, or a day, after the readings.
- Weather moves some points to a new level for days. Try a rule before
  saving it.

By asking, or from the shell: `set_data_quality_check` and
`look_for_data_quality` take `method` and `level` in place of a
condition; `plenum quality custom` and `plenum quality look` take
`--learn` and `--level`.

### ASHRAE 223 export: links from a part inside a unit

Found on the first real building. A feeds link from a part inside a unit
(a fan in an air handler) to equipment outside it is now written on the
unit, as 223 requires, so the 223 check no longer reports those links as
against the standard. The Brick side of a combined file is unchanged. A
finding that names several things now letters them X, Y and Z instead of
"a thing". Run the 223 check again after upgrading.

### Upgrading

Install the wheel, run `plenum migrate` (migration 0081 adds two columns
to `quality_check`; nothing stored changes), restart `plenum-web`.
Reconnect an AI client to see the new parameters. The node packages are
unchanged but for the version number.
## 0.36.0

### ASHRAE Standard 223, beside Brick

ASHRAE published Standard 223 as 223-2026. Plenum now holds it beside
Brick: the same model is written and checked in both standards. Brick stays
the ontology you build in, and nothing you have built changes.

- **The standard ships with Plenum.** Its ontology is loaded from the
  standard's own file, and a copy is inside the install, so there is
  nothing to download. Every class and medium Plenum knows of 223 comes
  from that file.
- **Each thing has a 223 class.** An air handler is also an
  `s223:AirHandlingUnit`, a room an `s223:PhysicalSpace`, a point a 223
  property. Plenum ships the table that says which; an owner can answer
  differently for a class.
- **Say what flows along a link.** On Mechanical, every link under Feeds
  and Fed by now has a list: air, chilled water, hot water, steam, natural
  gas and the rest of 223's mediums. Pick it where you know it. Plenum
  never guesses one.
- **Export in 223, or in both.** `plenum s223 export` writes the model in
  223. `plenum export-brick --s223` writes one file with Brick and 223 on
  the same things.
- **Check a building against 223's rules**, on the Ontology check page.
  The result keeps two things apart: what the model says that 223 does not
  accept, and what 223 asks for that is not recorded yet.
- **The published tables say it too.** A feeds link carries its medium, a
  chain carries it when every link of it has the same one, and each type
  names its 223 class. No table was added and none changed shape, so what
  reads the store today reads it tomorrow.
- **A later release of the standard is a file.** An admin checks it on the
  Ontology check page, sees what it would change, and loads it.

**What it does not do yet.** 223 also describes each equipment's inlets and
outlets and the ducts and pipes between them. Plenum does not record those
yet and never makes them up, so the 223 check lists them as "not recorded
yet" for every equipment. Reading a complete 223 file in, with all of that,
is the next 223 release. [`docs/ashrae-223.md`](docs/ashrae-223.md) says
exactly what is covered.

For an assistant: new tools `s223_release`, `s223_load`, `s223_crosswalk`,
`set_s223_class`, `s223_mediums`, `set_medium`, `s223_check` and
`export_223`; `relate` takes a `medium` and `export_brick` takes `s223`.

Upgrading: install the wheel, `plenum migrate`, restart `plenum-web`.
Migration 0080 adds the 223 tables and one column to `relationship`;
`migrate` also loads the packaged 223 release. To run the 223 check, install
the wheel with the `s223` extra. Publish a building again to fill the new
columns. The node packages are unchanged but for the version number.

## 0.35.0

### Added after the release: a first look with `docker compose up`

One command starts Plenum, its database and the sample building on your
own computer, for someone who wants to see Plenum before installing
anything ([`docs/docker.md`](docs/docker.md)). It needs Docker and nothing
else.

- **A sign-in made up on your computer.** The first start makes one
  admin and prints its password once. No password ships with Plenum.
- **The assistant works in it.** Give the agent in the web app your own
  model key on Settings, or in a `.env` file before starting. Your own
  AI assistant connects over MCP, at `http://localhost:8420/mcp` with a
  token or by starting `docker exec -i plenum plenum serve`.
- **The analytics store when you ask for it.**
  `docker compose --profile analytics up` adds a ClickHouse and points
  Plenum at it, so Publish works on the sample building.
- **A published image.** `ghcr.io/plenum-project/plenum`, for Intel and
  ARM, built with each release from now on. A clone builds its own if
  the image cannot be downloaded.

It is a first look and not an install: plain http, this computer only.
Plenum itself is unchanged: the wheels are the ones released as 0.35.0,
and an install has nothing to upgrade.

### More ways to clean, and rules you write yourself

Until now Plenum could fill a gap four ways: a straight line, the last
value held, a meter's total spread evenly, or a value you type. That is
right for a few minutes. For a gap of hours it had no suggestion.

**Three more ways to clean**, on the Data quality page under "Pick a way
to clean it". Each is drawn on the graph before anything is written, and
each is undone like any other fix.

- **Typical day.** What the point usually reads at that time on that day
  of the week: the middle of the last four weeks, moved to meet the good
  readings either side. For a long gap Plenum now starts on this one and
  marks it "Try this first". It needs two weeks of history.
- **From a similar point.** Worked out from another point of the same
  equipment that moves with this one. Plenum shows how closely each
  candidate follows it and starts with the closest.
- **From a file.** Readings you have from somewhere else, such as a
  utility's interval data: a file with a time and a value on each line.

Plenum only uses these when you pick them. What it cleans on its own,
and the one-press fill of a whole outage, still use the first four.

**Write a formula**, on the Rules tab beside Add a rule, for a rule the
sentence form cannot say. Until now such a rule could only be made by
asking the agent.

- Type it, or build it from the words under the box. **Insert a point**
  lists the other points on the same equipment.
- It is checked as you type, and a mistake is said in a sentence.
- **Try it on the last 31 days** shows what it would have flagged before
  you save it.
- A formula can now say the time of day and the day of the week
  (`value > 78 and hour >= 8 and hour < 18 and weekday <= friday`) and
  an average over time (`average(60) > 85`).
- **Change** on a check of yours opens it in the same form.

For an assistant: `preview_data_quality_fill` and `fill_data_quality`
take the new ways (`similar`, `other`, `series`, `time_zone`, `source`),
and `look_for_data_quality` and `set_data_quality_check` take
`time_zone`. In a shell: `plenum quality preview` and `fill` take
`--similar`, `--other`, `--file` and `--tz`; `look` and `custom` take
`--tz`. Reconnect an AI client to see the new parameters.

Migration 0079. The node packages are unchanged but for the version
number.

## 0.34.2

### A Haystack source keeps the server's structure

0.34.0 grouped a server's points by one tag, the site. A server that
also says which building and floor a point is on opened as one long list
of equipment under its site.

- **Found automatically.** With nothing set, Learn reads where each
  point is: the site, building and floor it is tagged with, as far as the
  server says. A controller that tags nothing is still placed by the
  folders it keeps its devices in.
- **Opens folder by folder.** On Data integration a source opens as
  folders one inside the other: site, building, floor, equipment, points.
  Each folder shows how many of its points are bound. A controller's
  folders open the same way.
- **Group by is now an override**, for a server that names its places
  with other tags: several tags, outermost first, separated by commas.
- **For any sync source.** A sender may say where a group is with
  `group_path` on a listed point, and its tree opens the same way.

After installing, press **Learn** once on each Haystack source. A source
whose points carry building or floor tags gets new groups then: a point
bound from it under 0.34.0 is listed as missing and is bound again from
its new place. A source grouped by folders is not affected.

### Data quality: the outage button says what it does

The button added in 0.34.1 read "Fill every point with Plenum's
suggestion". It now reads **Estimate the missing data for all N points**
on an outage or a line of gaps, and **Clean them the way Plenum suggests
for all N points** on a line of anything else. A sentence under it,
always there, says how each point is estimated, that the count comes
first and nothing is written until you confirm, that critical points are
left for you, and that one Undo reverses all of it. The count, the
confirm button and the notice use the same words. Wording only.

### Data quality: include critical points when you fill an outage

An outage of plant equipment and meters can be almost all critical
points, and the fill added in 0.34.1 always left those out. The count
now has a tick, **Include the critical points**, off each time; tick it
and the count is worked out again with them in. Plenum on its own still
never cleans a critical point. Also `--include-critical` on
`plenum quality fill-all` and `include_critical` on the
`fill_data_quality_suggested` tool (reconnect an AI client to see the
new argument).

No migration. The design is in `docs/data-integration.md` (Haystack
sources, Learn) and `docs/data-quality.md` (The page).

## 0.34.1

### Data quality: fill a whole outage in one go

An outage is often thousands of points that each lost the same few
minutes. Until now each had to be opened and filled by itself.

- **Fill every point with Plenum's suggestion.** Open an outage, or a
  line with several points, on the Data quality page and press it. Each
  point is filled the way Plenum would suggest for it alone: a straight
  line for a sensor, the last value held for a setpoint, the total spread
  for a counter.
- **The count first.** Plenum says how many points it would fill, by
  which ways and with how many samples, before anything is written. A
  second press does it.
- **What is left for you**, with the reason: critical points (always),
  points Plenum has no suggestion for, anything still going on.
- **One undo for all of it.** A notice above the list has **Undo the
  whole outage**, and History lists everything filled together as one
  line with **Undo all**. One point can still be undone alone.
- **Fast on a large building.** A few hundred points are read and
  written at a time, so an outage of a few thousand points takes seconds.
  Undoing several fills from the list is done the same way.
- **The count under "What Plenum cleans without asking" speaks in outages
  and events first, points second**, as the list does. What read as
  "13,074 problems" reads as "4 outages", with the points after.
- **Everywhere the same.** `plenum quality fill-all BUILDING --since
  --until` and `plenum quality undo ID --batch` in a shell; for an AI
  client the new tool `fill_data_quality_suggested`, and `batch` on
  `undo_data_quality_correction`.

Migration 0078 adds one column. The node packages are unchanged but for
the version number.

## 0.34.0

### Haystack sources: Plenum reads a server's stored history

A fourth kind of data source, beside devices, sync sources and MQTT. A
server that already keeps history and answers the open Haystack protocol,
such as a building controller with a Haystack service installed (nHaystack
is the open one), is read by Plenum. Nothing is installed or changed on
the server.

- **Stored history, not live values.** Plenum reads what the server has
  already stored, from where it last read. Each sample keeps the time the
  server gave it, so an outage on either side loses nothing. Plenum does
  not subscribe to live values and has no code that writes to a server.
- **Add one on Data sources**, under the new **Haystack** kind: the
  address of the server's Haystack service and a login from the
  credential store. **Test** signs in, reads a little and writes nothing.
- **Three ways to sign in**, found by asking the server: the protocol's
  own sign-in, a controller station's web sign-in, and HTTP Basic. A
  server with a private certificate is given its CA file.
- **Learn lists the points** with one read, when a person asks. A filter
  says which (every point that keeps history unless changed), and a tag
  says how they are grouped. A server that tags neither site nor
  equipment is grouped by where it keeps each point.
- **Bind on Data integration**, where the source opens as a tree. Only a
  bound point is read.
- **Gentle on the server.** One request at a time, one point and at most
  one day of history a request, and a pause between requests that grows
  by itself when the server answers slowly. A round over the bound points
  every 15 minutes unless changed. The row shows whether Plenum is signed
  in, the last round, the points still behind and the pause in use.
- **Everywhere the same.** `plenum haystack list|add|set|check|learn|run`
  in a shell, and four tools for an AI client: `haystack_sources`,
  `add_haystack_source`, `set_haystack_source`, `check_haystack_source`.
  `sync_sources` lists one with `via = "haystack"`, and
  `learn_sync_source` asks one for its points.

Not in this release: a backfill of history older than what Postgres
keeps, proposing the rebind when a point moved on the server, and live
values of points the server keeps no history for. The sign-in of a
controller station was tried against a real one; the protocol's own
sign-in was tried against a stand-in only.

Migration 0077. No new dependency. The design is in
`docs/data-integration.md` (Haystack sources), the setup in
`docs/runbook.md` (8.14), and Help has a section for it.

## 0.33.1

### Automatic cleaning counts on a large building

On a building with a few thousand points, the Rules tab could not say
what automatic cleaning would clean ("What it would clean was not
counted", with an error from the analytics store), and the cleaning
itself would have stopped the same way. Plenum asked the store about
every point of the building in one question, which the store refuses
above a certain length. It now asks a few hundred points at a time.

Upgrading: install, restart `plenum-web`. No migration. The node
packages are unchanged but for the version number.

## 0.33.0

### Automatic cleaning, and critical points

Most of what gets cleaned is the same small thing: a few minutes of
missing data, Plenum's suggestion, Commit. Plenum can now make that
press itself. It is **off until you turn it on**.

- **Critical points.** The Rules tab of Data quality has a new section
  that says which points you cannot afford to have wrong, by the kind of
  point and what it is on ("Supply Air Temperature Sensor on any AHU").
  Plenum comes with a list: every point on a meter, water temperature
  and flow sensors, power on chillers, boilers, cooling towers and
  pumps, and an air handler's supply air temperature and static
  pressure. Add to it, remove from it, or mark one point from its graph.
  What is found on a critical point is listed first, and Plenum never
  cleans it on its own.
- **What Plenum cleans without asking.** A switch, a tick for each kind
  of problem (missing data, spikes, out of range, counter faults) and
  one sentence of limits. Plenum applies the fix it already suggests,
  and only to a problem that is over and short, on a point that is not
  critical, has a class, and has had steady data for a while: 30 days
  before it touches a point, problems up to 15 minutes then, up to an
  hour after 90 days, and no more than 3 fixes on one point in a day.
  Every number is yours to change. A stuck value is never cleaned.
- **It tells you first.** Before you save, Plenum counts what the next
  check would clean with your settings and what it would leave for you,
  and why.
- **Nothing is hidden.** What Plenum cleaned is listed under **Cleaned
  by Plenum**, shown in History and in Activity as done by "Plenum, by
  rule", and has the same Undo as a fix of your own. If you undo one,
  Plenum does not clean it again. A point starts over when its unit,
  adjustment or binding changes.
- **Shell and agent.** `plenum quality critical` and `plenum quality
  auto`; four new tools for an AI client (`data_quality_critical`,
  `set_data_quality_critical`, `data_quality_auto`,
  `set_data_quality_auto`).

Upgrading: install, run `plenum migrate` (migration 0076), restart
`plenum-web`. Reconnect an AI client to see the new tools. The node
packages are unchanged but for the version number.

## 0.32.2

### The Data quality page is laid out for cleaning

The page used to follow Plenum's own bookkeeping. It now follows what a
person does: see the problem, try a fix, look at the result, keep it.

- **Clean.** What was found is a list of plain sentences, the ones that
  need attention first. Pick one and the page shows the measured trend
  with the flagged stretch marked, the ways to clean it with Plenum's
  suggestion already chosen, and under them the same trend as it would
  be after cleaning. Try another way and the lower trend redraws. One
  button, **Commit this fix**, keeps it, and **Undo** takes it back.
- **Not something to clean.** **Needs repair** and **This reading is
  real** sit beside the cleaning choices, with a tick box to stop
  flagging the same thing on that point.
- **Rules.** What counts as a problem is on its own tab of the page, no
  longer in Settings. A rule is added or changed by filling in a
  sentence, and the page says how many points it covers before it is
  saved. The rules Plenum comes with are listed too. Custom checks are
  listed here; writing one is still done by asking or on the command
  line.
- **History.** Every correction, who made it and when, each with its
  Undo.
- **One more filter.** `cleaned` lists what was filled or left blank, on
  the page, the command line (`--outcome cleaned`) and the tools an AI
  client uses.

Nothing stored changes, and findings decided before this release read
the same. Settings keeps a pointer to the new Rules tab. The page is
described in `docs/data-quality.md` (The page) and in Help.

## 0.32.1

### An MQTT source reads a list of records

Building systems that publish many points over MQTT usually send a list,
one record a point: `[{"id": "sat", "value": 12.5}, ...]`. Until now
Plenum skipped such a list. It now reads it.

- **Nothing to set.** A source with a JSON layout reads a list of records
  wherever one is in the message: as the whole message, where the layout
  says the values are, or beside other values. A record's `id` or `name`
  names the value and its `value` is the reading.
- **Each record may carry its own time.** A `time` or `ts` in a record is
  when that reading was measured. One message can hold many readings of
  one value, so a source can send what it missed while it was cut off.
- **A record with no `value`** is read as a thing with values of its own:
  `{"name": "ahu1", "sat": 12.5}` gives `ahu1.sat`.
- **A source you already have** may list values it did not before, if its
  messages held such lists. They are listed and not bound, and change
  nothing until you bind them.

The names read are in `docs/data-integration.md` (A list of records).

**Upgrading:** no migration. Install the wheel and restart `plenum-web`.
The node packages are unchanged but for the version number.

## 0.32.0

### Plenum's own MQTT broker

0.31.0 made Plenum a listener on a site's broker. A site with no broker
now gets one from Plenum.

- **A standard Mosquitto, run by Plenum.** On **Data sources**, under
  **MQTT**, the new **Broker** tool has a switch. Switched on, Plenum
  starts the broker, writes its settings, and stops it when Plenum stops.
  No file is edited by hand. The Mosquitto package is installed on the
  Plenum host once.
  On a host whose AppArmor profile keeps Mosquitto to its own folders
  (Ubuntu from 26.04), one rule lets it into Plenum's folder; the Broker
  screen names the rule when it is missing (runbook 8.12).
- **A login for each device.** An admin adds a login for a device, a
  gateway or a system, with the topics it may publish to. Plenum makes
  the password and shows it once; only its hash is kept. A login may
  publish to its own topics and read nothing. It can be given a new
  password, switched off or removed, and the broker closes its
  connections when it is.
- **Who is connected.** Each login shows whether it is connected, from
  where, and when it was last seen.
- **Listened to like any broker.** **Listen to it…** adds the MQTT source
  for Plenum's broker with the address and Plenum's own login filled in.
  Values list themselves and are bound on Data integration as before.
- **Encrypted when wanted.** Give a certificate file and its key file and
  devices connect over TLS. Plenum itself reads the broker on a second
  port that only the host reaches.
- The same from a shell (`plenum broker show`, `on`, `off`, `set`,
  `add-login`, `set-login`, `remove-login`, `listen`) and for an
  assistant (`mqtt_broker` and five tools that write).

Migration 0075. A site that has its own broker needs none of this: add
that broker under Sources.

## 0.31.1

### Plenum listens to its MQTT sources by itself

0.31.0 asked for two things on the Plenum host before an MQTT source
worked: an extra to install and a service to create. Both are gone.

- **The web app runs the listener.** It starts with Plenum. Add a source
  on Data sources and it is connected to within seconds.
- **The MQTT library is part of the install.** The `mqtt` extra is kept as
  a name so an install line written for 0.31.0 still works.
- **One listener at a time.** `plenum mqtt run` still exists, for a site
  that wants listening to go on while the web app restarts. Whichever
  started first listens; the other waits and takes over if it stops. A
  `plenum-mqtt` service made for 0.31.0 is removed or restarted at the
  upgrade: left running on the 0.31.0 code it does not take turns.
  `PLENUM_MQTT=off` keeps the web app from listening.
- **A clearer reason when a broker hangs up.** A broker's host that turns
  Plenum's address away (an access list, a firewall) closed the connection
  with no answer, and the source said *disconnected: Unspecified error*.
  It now says the broker closed the connection before answering, and what
  usually causes it.

### Point data for a building with only meters

- **Start streaming waits for the areas a building's points are on**:
  Mechanical for points on equipment, Utilities for points on meters. It
  asked for Mechanical always, so a building with meters and no equipment
  could not be started: there was nothing to publish there.
- **Trends says why a point shows nothing**, on the page: most often that
  its building's point data has not been started on Publish. It was a
  hover on the point's name.

No migration. Restart Plenum after installing.

## 0.31.0

### MQTT sources: Plenum listens to a broker

A third way samples arrive. A device is read by a node. A sync source sends
through a sender written for it. An **MQTT source** is a broker that devices
and systems already publish to: Plenum subscribes, and nothing is installed
on their side. Plenum never publishes.

- **Add a source** on **Data sources**, under the new **MQTT** kind, or with
  `plenum mqtt add`: the broker's address and port, encrypted (TLS, the
  default) or not, a login from the credential store, the topics to listen
  to, and how its messages are read. An admin's.
- **How messages are read is a layout**, picked once for a source. Three
  come with Plenum: *LoRaWAN uplink* (a network server's decoded uplinks:
  one message a report, several values in it, with the device's name, its
  application and the time), *JSON, several values in a message*, and *One
  value per topic*. A layout's fields can be set by hand for anything else.
- **Devices and values list themselves.** The first time the listener hears
  a device's value it is listed. On **Data integration** the source opens
  as a tree (its groups, their devices, each device's values) and a value
  is bound as any point is. Only a bound value keeps its samples.
- **The message's own time is used** where it carries one; otherwise the
  sample is stamped when the message arrives.
- **A listener service.** `plenum mqtt run` (the `plenum-mqtt` service)
  keeps one connection a source, takes up a change within seconds, and
  holds samples while Postgres is away. The source's row says whether it
  is connected, how many messages it heard, and how many its layout could
  not read, with the last reason.
- **Try before binding.** `plenum mqtt check CODE` connects under a name of
  its own, listens for 20 seconds, shows the devices and values it read,
  and writes nothing.
- **Plenum connects under its own client name.** A broker keeps one
  connection a name, so Plenum makes a name for each source and refuses
  one that another of its sources uses. Give Plenum its own read-only
  login on the broker.
- Also on the tools (`mqtt_sources`, `add_mqtt_source`, `set_mqtt_source`)
  and the web API (`/api/mqtt-sources`).
- Not in this release: a broker that Plenum installs and manages, Sparkplug
  B, decoding a device's raw payload, and publishing to a broker.
- Migration 0074. The listener needs the `mqtt` extra and a service of its
  own: see the Upgrading table in [`docs/runbook.md`](docs/runbook.md) and
  its section 8.11.

## 0.30.9

### The placeholder source kind is removed

Data sources listed a fourth kind of polled source that never had a driver:
a device of it could be named but not read.

- **Gone from Data sources.** The kind no longer appears on the Data
  sources page, in the Bind tree's labels, in Credentials, or as a choice
  of `plenum conn add` and `plenum conn tuning`.
- **What replaces it, later.** A system that collects its own points will
  publish to an MQTT broker that Plenum subscribes to. That source is
  planned and not built ([`docs/plan.md`](docs/plan.md)).
- Migration 0073. Run `plenum migrate`. It stops with a message if a
  device of the removed kind was ever typed in; remove it and run it again.

## 0.30.8

### A point's panel shows its Historian ID and where its data comes from

0.30.7 said a point's Historian ID could be read and changed on its panel.
The panel had no such line. It has one now.

- **Historian ID on the point.** A point's panel shows its Historian ID
  under Read from, with the same edit control an equipment has. A point
  bound from a sync source shows the id binding gave it.
- **Data source by name.** Read from starts with the data source the point
  comes through: the node that reads its device, or the sync source that
  sends it. For a sync source's point the lines below read Site, Name at
  the source and Unit at the source, since there is no device.
- **A sync source's point is no longer called "not sampling".** Plenum does
  not poll it, so judging it by a poll interval was wrong. It reads
  *synced*, with how long ago its newest sample came. Whether the source
  itself is sending is on Data sources, as before.
- No migration.

## 0.30.7

### A point bound to a sync source's point takes that point's past data

A sync source sends its new data to the points you bind. Its past data,
the years before, goes to the landing table and is copied by History import
to the point whose Historian ID is the source's id for it. That id had to be
typed on each point.

- **Binding fills it in.** When you bind a sync source's point (Data
  integration, Bind), the new point's Historian ID is the id the source
  keeps that point under. Its past data then finds it with nothing typed.
  This is for any sync source, whatever system is behind it.
- **Yours is never replaced.** If something already carries that id, the
  new point is left without one, and you can set or change a point's
  Historian ID on its panel as before.
- **Points bound before this release** are given theirs by the migration,
  where they have none.
- A device's points are not changed: a device holds no history.
- Migration 0072. Run `plenum migrate`.

## 0.30.6

### Historian ID no longer names a product

The Help for Historian ID on Mechanical and Utilities, and the tip on the
field itself, gave one product as the example of "the system that holds its
history today". They now say only that. Nothing else changed.

- No migration. Install and restart `plenum-web`.
- The node packages are unchanged but for the version number.

## 0.30.5

### Steam meters come with Plenum

Brick has no steam meter, so Add meter on Utilities had none, and each owner
with district or plant steam added one by hand under a name of their own.

- **Steam Meter** and **Building Steam Meter** are now in the list of meter
  types in every install, marked as additions to Brick like the seven water
  meters by use. Steam is a utility of its own beside electricity, gas and
  water; a Building Steam Meter is the meter a building's steam total is
  read from, as Brick's other Building meters are for theirs.
- A Steam Meter you added yourself earlier is the same type and is kept,
  with its meters. Nothing to redo.
- In an export each is a subclass of its Brick parent (Meter; Steam Meter
  and Building Meter), as every addition is.
- Migration 0071. Run `plenum migrate`.

## 0.30.4

### Bind: points open under what they are on, and the middle says what it is

On Data integration, Bind, selecting something on the left listed its points
in the middle, and nothing said what the thing was. To bind a meter's data
you need to see the meter: its ID, its utility account, what it measures.

- **Its points open under its row.** Click an equipment, a meter, a loop or
  a space on the left and its bound points are listed beneath it, each with
  where it is read from and **Remove**. Click the row again to close it.
  Click a point to open the point's own panel, as before.
- **The middle shows what is selected.** A meter: its type and utility,
  building, meter ID, utility account and the other meters on it, Historian
  ID, the meter it is under and its submeters, what it measures, whether it
  is the building meter or virtual, its other names. An equipment: its
  type, where it is, what it is part of, what feeds it and what it feeds,
  its loops and its facts. A loop or system: its type, its loops and the
  equipment on it. A space: its type and what it is in. A name there that
  is also on the left is a link that selects it.
- It is to read. **Open on Utilities** on a meter opens that meter on
  Utilities, where its ID, account and links are changed.
- Points are dragged onto a row as before, or onto the middle panel.
- Web only. No migration, nothing for a node or a sender.

## 0.30.3

### Meters on Bind, and one kind at a time

On Data integration, Bind, the left side listed equipment, loops and
systems, and spaces. Meters were not there, so a point could not be put on
a meter from the screen: utility interval data from a sync source, or a
meter's own points on a device, had nowhere to be dropped.

- **Meters** are now listed on Bind's left side, every meter of the
  building, with how many points each has. Select one to see its points;
  drag points onto it as onto an equipment.
- **All, Equipment, Meters, Loops and systems, Spaces** above the list,
  each with its count, show one kind or all of them: the same choice the
  Virtual points picker gives. The find box narrows whatever is shown and
  now finds meters too.
- Web only. No migration, nothing for a node or a sender.

## 0.30.2

### A sync source is for one project, and you ask for its point list from Plenum

Two things about a sync source could only be done on the source system's
side. Both are now on the source's row in Plenum (Data sources, Sync
sources).

- **Project.** A source system may hold several projects, and a sender
  installed there can run in each. **Set…** says which one project the
  sync source is for, by its name there. A sender tells Plenum which
  project it runs in on every call; with the project set, a point list or
  samples from any other are refused, and the row shows what was refused
  and why. Left empty, the source takes any, as before.
- **Learn.** Asks the source for its point list again, for when it has new
  points. Plenum does not reach into a source: the sender sees the ask at
  its next call and sends the list, usually within minutes. The row reads
  *asked, waiting for the sender* until then.
- **When it was last learned.** The row shows the day and time the last
  whole point list arrived, and how many points it had.
- `plenum sync set CODE --project NAME` and `plenum sync learn CODE`, the
  same on the web API, and `set_sync_source` and `learn_sync_source` for a
  connected assistant. For a sender: the `X-Plenum-Sync-Scope` header, and
  `scope` and `send_points` in the answer of `/api/sync/wanted`.
- The SkySpark sender (`contrib/skyspark-pod`) does both: it names its
  project, and its scheduled task answers a Learn. `plenumHistoryPing()`
  says which project the source is for.

### Upgrading

One migration (0070). Install the wheel, run `plenum migrate`, restart
`plenum-web`. If you use the SkySpark sender, install its new pod and
restart SkySpark. A sender that does not name its project keeps working
until you set a project on its source. The node packages are unchanged but
for the version number.

## 0.30.1

### A sync source is one data source, and opens as a tree

0.30.0 showed a sync source as one row for each of its sites, each with a
flat list of points. A source that covers a hundred sites was a hundred
rows, and nothing said they were one system. Now it is shown the way a
person thinks of it.

- **Data sources: one row a source.** Sync sources opens on **Sources**.
  **Points** on a source's row lists only its points that are in the
  model: the name each has there, what it is on, where the source keeps
  it, and the time of its newest sample.
- **Data integration, Bind: the source opens as its own tree.** One entry
  under Devices; click it for its sites, a site for its equipment, an
  equipment for its points, each marked Bound or Unbound, with bound of
  listed beside every level. Each level is read when it is opened, so a
  source with a great many points opens at once.
- **Find and narrow.** A find box inside the source keeps the points and
  equipment that match; **unbound** leaves out what is already in the
  model.
- **Bind as before, and by the equipment.** Drag a point, or pick several
  and drag them; drag an opened equipment to take all of its unbound
  points.
- **Sites** (was Groups) keeps one row a site, to switch one off or change
  its pace.
- `plenum sync points CODE` on the host, `/api/sync-sources/{code}/tree`
  and `/points` on the web API, and `sync_tree` and `sync_points` for a
  connected assistant.

A sender says which equipment a point is on with `attributes.equip` in its
point list. A point without one is under **No equipment**.

### Fixed

- A sync source that only asked what was wanted, or only sent samples, was
  not marked as heard. It read **quiet**, and its sites **fail**, between
  its point lists. No sample was lost.

### A sender for SkySpark, in `contrib/`

`contrib/skyspark-pod/` is `plenumHistory`, a sender that runs inside
SkySpark 3.1: the project's point list (with each point's site and
equipment), new data of the bound points, and past data into the history
import landing table. Its source and the built pod are both there; the
README has the install. It is optional: nothing in Plenum knows about
SkySpark. It sends only points whose history is stored (not ones computed
when read), and it can be told to trust a Plenum that uses its own
certificate authority (`plenumCertFile`).

### Upgrading

No migration. Install the wheel and restart `plenum-web`. The node
packages are unchanged but for the version number.

## 0.30.0

### Sync sources: a system that already holds samples sends them to Plenum

Until now every sample was read from a device by a node and stamped by
Plenum. Some points are not on a device Plenum can read: they are held by
another system that already has their samples, each with its own time. An
existing historian, utility interval data, a vendor's feed. This release
adds that as a second kind of data source.

- **A sync source is not read. It sends.** A small program on its side,
  the sender, calls Plenum with a token. Nothing in Plenum knows which
  system it is.
- **Add one on Data sources**, under the new **Sync sources** kind, or
  with `plenum sync add`. An admin's. The token is shown once.
- **Its points arrive as a list** and show in the groups the source keeps
  them in. They are bound on Data integration exactly as a device's
  learned points are.
- **A bound point takes the source's new samples**, with the source's own
  times. They can arrive hours late and still land at the right time.
  Trends, Data quality, virtual points, alerts and the stream to the store
  read them like any other point's.
- **Plenum holds the marks.** The sender asks which points are bound and
  how far each has been received, and sends what is newer. It keeps no
  state, so it can be reinstalled without losing or repeating anything.
- **The rules are in what is taken.** Only a bound point takes samples;
  none older than Postgres keeps (those go by History import); none from
  a clock that runs ahead; a repeat is kept once. What was not taken is
  counted by reason and shown.
- **The store says which points are synced**: `point.origin = sync`,
  `point_data.source = sync`, and no sample interval is promised for them.
- **A reference sender** is in `examples/sync-sender/`: about a hundred
  lines of Python that read two CSV files and make the three calls.
- `plenum sync list`, `add` and `token`, the same on the web API, and
  tools for a connected assistant.

Not in this release: a sender for a particular historian (the next step),
a sync source's past data matched by its binding, and data quality rules
that know a source runs behind.

### Upgrading

One migration (0069). Install the wheel, run `plenum migrate`, restart
`plenum-web`. A proxy in front of Plenum must allow a request body of 8 MB
on `/api/sync/`. The node packages are unchanged but for the version
number.

## 0.29.0

### History import: a building's past samples, copied into point data

A building that starts streaming has its samples from that day on. The
years before are in whatever held them. This release brings them in, so
that a point is one series from before Plenum to after it.

- **A landing table in the analytics store.** Past samples are sent to
  `history_landing`, which Plenum makes: a row is an id in the system it
  came from, a time and a value. Nothing there is in point data yet.
- **A file is the first sender.** **Send a file…** on the Publish page, or
  `plenum history load`, sends a CSV (`source_id`, `ts`, `value`, and
  `unit` where it is not the point's). Anything else that can insert into
  the table is a sender too: the runbook has the columns and the account
  to give it. History never passes through Postgres or the web service.
- **Copy into point data**, a month at a time, inside the store. Each row
  goes under the published point that carries its source id as its
  historian id, marked `source = historian`. A month that fails is run
  again alone.
- **The rules.** A point's history stops at its first sample from Plenum,
  so the two never overlap. A number in another unit is converted, or the
  point is left out and named. Copying twice adds nothing. Only published
  points take history, under the id that was published.
- **What was missed is listed.** Source ids that no published point
  claims, and points with a historian id and no rows. The first is also a
  check on the historian ids.
- **A wrong match can be taken back.** `plenum history remove <point>`
  takes a point's imported samples out again; `plenum history start
  <point> <date>` takes a point's history only from a date on, where its
  id meant something else before.
- **Clear landing rows** deletes a building's landing rows once it looks
  right in Trends, so the store does not hold the history twice.
- **A model point can be given a historian id after it is bound**
  (`set_historian_id`, which took equipment only). Before, a point's could
  only be set in the table it was bound from.
- Every step is on the Publish page (**Import history…**, in the Point
  data column), in `plenum history`, and a tool for a connected assistant.
  Each is listed on Activity.

Not in this release: data quality checks are not yet run over imported
history, and virtual points are not worked out again over it. A sender
that reads an existing historian in bulk is the next step. Copying has
been tested on a real ClickHouse at a few rows, not yet at a large
building's volume.

### Upgrading

One migration (0068). Install the wheel, run `plenum migrate`, restart
`plenum-web`. History import needs the analytics store. The node packages
are unchanged but for the version number.

## 0.28.3

### 0.28.2's speed-up now holds on a running install

0.28.2 kept what Home and Publish work out until the model changes. On
the first real install it was thrown away within minutes, every time:
Home took 4 seconds instead of well under one, and Publish was no faster.

- **The cause.** The count that says "the model changed" also went up
  when a node or an assistant used its token (the time it was last used
  is saved), when someone signed in, every five minutes when the send to
  the store recorded its run, and when the virtual points job recorded
  how far it had worked. None of that is the model. The test install that
  0.28.2 was measured on had no node, no assistant and no send running.
- **Those writes no longer count** (migration 0067). Checked this time
  against a running web service with a node checking in, an assistant's
  token in use, a sign-in and page loads: the count stayed where it was.
- **Diagnostics says when the model last changed, and which table the
  change was to** (System, **Model last changed**). On an install nobody
  is editing it should be hours old. If it is always a few minutes, a
  table is being written all the time, and the page now names it.
- **Settings, Nodes opens at once.** Its count of a day's samples took
  almost four seconds on an install taking four million samples a day.
  The block is shown first and the count is filled in when it arrives.
  Data sources, which reads the node list and never showed the count, no
  longer waits for it. `GET /api/nodes?count=false` leaves it out; the
  `nodes` tool and the command line are unchanged.

### Upgrading

One migration (0067). Install the wheel, run `plenum migrate`, restart
`plenum-web`. The node packages are unchanged but for the version number.

## 0.28.2

### Home opens in well under a second, and so does Publish

0.28.1 took the largest part out of Home's wait on the first real install
(17 seconds to about 8). This takes out the rest. Measured on a test
model the size of that install (512 buildings, 13,000 floors and rooms,
2,500 points): Home 2.4 seconds to about 0.3, Publish 1.3 seconds to
0.1, the node list 0.5 seconds to under 0.1.

- **What is published is worked out once, not on every load.** To say
  whether a building has changed since it was published, Plenum rebuilds
  each published area and compares. It now keeps that answer until the
  model changes. A count in the database goes up with every saved change
  to the model, whoever made it (a page, an assistant, the command line),
  and Home and Publish work the answer out again only when the count has
  moved. The first load after a change takes as long as before; the ones
  after it do not. How the send of each building's samples stands is
  still read fresh on every load.
- **Postgres no longer compiles Plenum's lists before running them.**
  Postgres can turn a statement into machine code when it expects the
  statement to be costly. It expected that of the node list, the device
  list and Home's count of points, which then ran in a few milliseconds:
  the compiling took half a second each, more on a slower machine.
  Plenum's connections now turn it off (`jit = off`, for Plenum's own
  connections only; the server's setting is untouched).
- **Home no longer counts a day of samples to learn whether a node is
  sampling.** It reads that from the node's newest sample. The count is
  still shown on Settings, **Nodes**, and by `plenum acquisition`.
  In `overview` (the assistant's Home), each node's `samples_24h` is
  replaced by `sampling`, true or false.

Not changed: the count of a day's samples on the node list. The earlier
note here said it was the next thing to move; measuring showed the wait
was the compiling, not the count.

Also: [`docs/demo.md`](docs/demo.md) now says how to publish the sample
building (it needs an analytics store first).

### Upgrading

One migration (0066): a small table and a trigger on each table of the
model. Install the wheel, run `plenum migrate`, restart `plenum-web`. The
node packages are unchanged but for the version number.

## 0.28.1

### Home, Data sources and the node list no longer slow down as samples pile up

On an install holding a few days of samples, Home took many seconds to
open, and the device list and the node list several each. Diagnostics'
own Pages table showed it.

- The cause: to show when a device last sent a sample, Plenum read every
  stored sample of every point of that device, on each load. The time grew
  with the samples held in Postgres, not with the size of the model.
- Now it reads one index entry a point. On a test database with 6.5
  million samples, the device list went from 4.9 seconds to 5
  milliseconds and the node list from 5.4 seconds to 0.15. The values
  shown are the same.
- Home reads both lists, so it gains both.

Still to do: the Publish page (and the part of Home that asks what is
published) works out every building's state on each load, which takes a
few seconds with many buildings. That is its own change (done in 0.28.2).

### Upgrading

One migration (0065): it replaces a view, and takes a moment. Install the
wheel, run `plenum migrate`, restart `plenum-web`. The node packages are
unchanged but for the version number.

## 0.28.0

### A sample building for a first look

A new install is empty, and an empty Plenum shows nothing. `plenum demo`
builds one made-up building so there is something on every page of the
model before you have an export, a node or a store.

- `plenum demo` says what it would build; `plenum demo --commit` builds
  it, in a few seconds: a campus, a building, two levels and nine rooms;
  an air handler feeding four VAV boxes on one air loop, each with its
  zone; an electric meter; a node with five devices and thirty points
  bound to the equipment; a Wiki page.
- **It goes only into an empty Plenum.** Where a model already is, the
  command is refused and nothing changes, so a sample is never mixed with
  real buildings.
- It is built through the same operations the pages and tools use, and it
  is plainly made up: the names say Demo, the addresses are from the range
  reserved for documentation, and no device is contacted.
- **There are no values.** Nothing is polled, so Trends, Data quality and
  point data stay empty until a real node and an analytics store are set
  up.
- The README's quick start now begins with it: four commands to a
  building you can click through.

To take it out, start again with an empty database
([`docs/demo.md`](docs/demo.md)).

### Upgrading

No migration. Install the wheel and restart `plenum-web`. Nothing changes
for a running install. The node packages are unchanged but for the version
number.

## 0.27.0

### Backup and restore

Everything built in Plenum is in its Postgres database. Until now the
documents said to back it up with `pg_dump` and left the rest to you.

- **`plenum backup --to FOLDER`** writes the whole database to one file,
  reads the file back to check it, and only then gives it a backup's
  name. A run that fails leaves no file. `--keep N` deletes the folder's
  older backups beyond the newest N.
- **`plenum restore FILE`** puts a backup back. It is a dry run until
  `--commit`, it replaces a database that already holds Plenum only with
  `--replace`, it refuses while anything else is connected, and if it
  cannot finish it leaves the database as it was.
- A backup from an older Plenum restores into a newer one (`plenum
  migrate` afterwards), which is the way back from an upgrade that went
  wrong.
- **Diagnostics** shows **Backup** under Jobs: when the last one ran, how
  long it took, the file and its size. A backup that fails, or stops
  coming once it was on a schedule, is a warning there and on Home, and is
  sent to you if Alerts is set up.
- The file is a plain `pg_dump` archive: `pg_restore` reads it with no
  Plenum installed.
- The runbook has a new section 11 with the nightly timer and the restore
  steps, on the same host and on a new one.

Not in the file, on purpose: the credential store's master key,
`plenum.env` and the secrets file. Keep copies of them somewhere else. The
point data in the analytics store is not in it either; back the store up
with its own tools. The design and its limits are in
[`docs/backup.md`](docs/backup.md).

### Upgrading

No migration. Install the wheel and restart `plenum-web`. `plenum backup`
and `plenum restore` use `pg_dump`, `pg_restore` and `psql`, which are on
the host when Postgres is. **Then set up
the nightly backup** (runbook, section 11): nothing is backed up until
you do. The node packages are unchanged but for the version number.

## 0.26.0

### Activity: who changed what

Several people and their AI assistants edit one model. Until now there was
no one place that said who changed something, and for devices, bindings,
settings and most equipment changes there was no record at all.

- **Activity**, a new page above Settings in the menu, lists every change
  to the model and the setup, newest first: the time, who made it, how
  (the web app, the agent in Plenum, an AI assistant, the command line),
  and for each kind of thing how many were added, changed or removed, with
  the names of up to five.
- A load of a thousand rows is one entry. What an assistant does is listed
  under the person whose access token it used.
- Narrow it by **Who**, by **What** (Equipment, Points, Devices ...) or by
  part of a name.
- Everyone who signs in can read it. Changes to users, access tokens,
  credentials, node tokens and settings are shown to admins only, and so
  are sign-ins (choose **Sign-in** under What).
- `plenum activity` prints the same list in a shell, and an assistant has
  a new `activity` tool: "who changed AHU-3?", "what did I change today?".
- The database keeps it itself, so no screen, tool or command can change
  the model and forget to say so, and a table added in a later release
  cannot be left out. Plenum's own scheduled work is not listed.

What it does not do: it says that something changed, not the value before
and after; it begins at this upgrade, with nothing earlier; it is kept for
400 days. The design and its limits are in
[`docs/activity.md`](docs/activity.md).

### Fixed

- `plenum load-attributes` said "refused — nothing was changed" when some
  rows of the file matched nothing, although the rows that matched had
  been written. It now says what it loaded and names the rows that matched
  nothing.

### Upgrading

One migration (0064). Install the wheel, run `plenum migrate`, restart
`plenum-web`. Reconnect an AI client to see the `activity` tool. The node
packages are unchanged but for the version number.
## 0.25.1

### Virtual points: what it belongs to and the points it reads are found, not scrolled

Making a virtual point meant scrolling one long list to say what it
belongs to, and another to add a point to its formula. Both are now a box
you type in.

- **Belongs to**: type a few letters of a name or a kind ("ahu 3",
  "chiller", "main elec"). Narrow the list to **Equipment**, **Meters**,
  **Loops and systems** or **Spaces** with the buttons above it.
- **Every meter is in the list.** Before, a meter could be chosen only when
  it was marked virtual on Utilities and Plenum had a total to suggest.
- **Add a point** (under the formula): opens on the points of what you
  chose in Belongs to, since those are most often the ones meant. **Whole
  building** widens it. Type a name, an owner, what the point is or its
  unit ("supply air temp", "kW", "AHU-3"). Each row shows its owner, its
  unit and whether it is going to the store. The list stays open, so
  several points can be added one after another; each goes into the formula
  where the cursor was.
- **Templates** have the same box: it lists what the equipment of the
  chosen kind have, by Brick class and by name, with how many of them have
  it ("on 12 of 14"), so a formula is written from what is there.

Formulas, saved virtual points and templates are unchanged. The web app
only: no migration, and the node packages are unchanged apart from their
version.

## 0.25.0

### Alerts: a Diagnostics warning is sent to you

Until now a warning waited on the Diagnostics page and on Home for someone
to look. Plenum can now send it.

- A warning that has stood for five minutes is sent, and sent once more
  when it has been gone for five minutes. Nothing is repeated in between,
  and a warning that comes and goes within five minutes is not sent.
- It goes to a **webhook** (Plenum posts JSON to an address: a chat
  channel, a paging service, your own program), by **email** through your
  mail server, or both.
- An admin sets where on the Diagnostics page, under **Alerts** at the
  foot. **Send a test** tries each place and says what happened.
- **The last alerts**, on the same page, lists what stood and what was
  sent. A send that fails is tried again each minute, five times, and the
  reason is shown.
- The webhook's address and the mail password are kept on the Plenum
  host, outside the database, and are never shown again.
- `plenum diagnostics alerts` lists the same in a shell;
  `plenum diagnostics alerts --test` sends a test.

What is sent is the Diagnostics warnings: a disk, memory or the processor
past its line, a node or the analytics store that stopped answering, data
that stopped arriving, a job that failed or stopped. Data quality findings
are not sent. Plenum cannot tell you that Plenum itself is down. The
design and its limits are in [`docs/alerts.md`](docs/alerts.md).

### Upgrading

One migration (0063).

    pip install plenum-0.25.0-py3-none-any.whl
    plenum migrate
    sudo systemctl restart plenum-web

Nothing is sent until an admin sets where: open Diagnostics, scroll to
**Alerts**, fill in a webhook or email, **Save**, then **Send a test**.
The Plenum host must be able to reach the webhook's address or the mail
server.

The node packages are unchanged but for the version number.

## 0.24.2

### The documents, followed on a clean machine

The README and the runbook (sections 1 to 6) were followed exactly as
written on a machine that had never had Plenum. What failed or was behind
is fixed.

- **The install now brings Brick with it.** The runbook installed the
  wheel without the `brick` extra, and `plenum brick-load` two steps later
  ended in a Python error. The install line names the extras, and a table
  says what each is for (runbook, section 2).
- **A command whose extra is missing says so**, with the line to install
  it, instead of a Python error.
- **Do not `pip install plenum`.** That name on PyPI belongs to an
  unrelated project. The README and the runbook now say so and point to
  the wheel on the releases page.
- **The README is current**: what Plenum does today, every page
  (Data integration, Data quality and Ontology check were missing), the
  list of pages down the left side, and a quick start that runs as
  written with the files in `examples/`.
- **`AGENTS.md`**, new: for an AI assistant reading the repository. It
  says which document to read for which task and the facts that are easy
  to get wrong.
- Two Help pages still sent you to "the menu at the top".

### Upgrading

No migration.

    pip install plenum-0.24.2-py3-none-any.whl
    sudo systemctl restart plenum-web

Nothing changes for an install that is already running. The node packages
are unchanged but for the version number.

## 0.24.1

### Diagnostics

- When the analytics store will not show Plenum's account its system
  tables, the page now gives the store's own answer and the grant that
  settles it, instead of "not known" alone. The same is in
  `plenum diagnostics` and the AI tool.
- A chart with too little history to draw says that it is collecting, and
  since when.
- The runbook (section 10) gives the grant and the command to run it.

### Upgrading

No migration.

    pip install plenum-0.24.1-py3-none-any.whl
    sudo systemctl restart plenum-web

If the store sections of Diagnostics are empty after upgrading to 0.24.0 or
later, run this on the store as an account that may grant (`plenum` is
Plenum's store account):

    GRANT SELECT ON system.asynchronous_metrics, SELECT ON system.disks, SELECT ON system.parts TO plenum

The node packages are unchanged but for the version number.

## 0.24.0

### Diagnostics

A new Diagnostics page shows how the install is keeping up as buildings are
added. It is for admins only and sits in the Settings group of the sidebar.

- The running Plenum version, and each node's package version with a
  mismatch marked.
- A section per machine: the Plenum host, each node, and the analytics
  store's host (processor, memory, disk).
- Stores, size of the model, freshness, job times and page times.
- Every chart switches between recent hours and weekly long term, with its
  warning line drawn.
- Warning lines have defaults and can be edited on the page. When one is
  crossed, admins see a line on Home and a count beside Diagnostics in the
  sidebar. No emails.
- Also `plenum diagnostics` on the command line and an AI tool, with a
  Help page.

Nothing new to install or run: the web service measures once a minute, jobs
time themselves, and nodes send their figures with their existing check-in.
`PLENUM_DIAGNOSTICS=off` turns it off.

### Upgrading

This release has a migration (five new tables, nothing existing changed).

    pip install plenum-0.24.0-py3-none-any.whl
    plenum migrate
    sudo systemctl restart plenum-web

Node figures appear once each node has the 0.24.0
`plenum_node_credentials` wheel and `plenum-node-sync` is restarted. Older
nodes keep working until then.
