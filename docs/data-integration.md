# Data integration and virtual points

Designed 2026-12-05 for 0.21.0. **Not built.** The owner answered the ten
questions at the end the same day; `decisions.md` gets its entry with the
release. Scaling and unit conversion (below) were added at the owner's
asking and agreed the same day.

Two things, shipped as one release (the owner's call, 2026-12-05):

- a **Data integration page**, where points are joined to the model, so
  that Mechanical is only for building the model;
- **virtual points**: a point whose value Plenum works out from other
  points by a written formula.

`data-quality.md` calls virtual points "generated points" and says what was
settled about them on 2026-12-04: their own feature, formulas before
anything else, the same formula language as saved custom checks, a value
worked out from an `estimated` input is itself `estimated`, and the virtual
meter totals of 0.18.5 become virtual points.

## What it waits for

0.20.6 builds the formula language for custom checks. Virtual points use
that language and add nothing beside it. No code for 0.21.0 is written
until 0.20.6 is merged. What virtual points need of the language:

1. an expression that gives a number at each step of time, not only a
   condition that is true or false;
2. several points in one formula, held by point id whatever name is shown;
3. inputs lined up on one grid of times;
4. a formula turned into a query the store runs;
5. the list of points a formula reads, for the checks on dependency below;
6. each input's `quality` at each step.

What 0.20.6 is expected to give, from its author on 2026-12-05 (it is in
progress and may shift), and what 0.21.0 then adds on top of its parser,
not beside it:

| Need | 0.20.6 | 0.21.0 adds |
|---|---|---|
| 1. A number | Yes: a formula can be parsed as a number or as a condition. | Nothing. |
| 2. Several points | Other points are written `[Name or class]`, at most three, and the caller finds the point each means. | A higher limit. Each name is fixed to a point id when the formula is saved, so renaming an input does not change what is read. |
| 3. A grid of times | An input is its last sample at or before the checked point's own sample. No grid, no limit on age. | The grid and the limit (Lining the inputs up). |
| 4. A store query | The expression only; the select around it is shaped for a check. | Its own select, which reads and writes `point_data`. |
| 5. The points read | Yes. | Nothing. |
| 6. Input quality | No: inputs are read where `quality` is empty. | Each input's `quality` at each step. |

A check's formula has a "this point" (`value`, `previous`, `change`). A
virtual point has none, so its formulas are parsed in a mode where those
names are refused.

## The Data integration page

In the page menu between Data sources and Data quality: where the data
comes from, how it is joined to the model, how good it is, what is
published.

The line between the three pages that touch a point:

| Page | What is done there |
|---|---|
| Data sources | Devices and connections: adding them, learning what points a device has, Modbus registers. |
| **Data integration** | Joining a device's points to the model: binding, naming, class, unit, where it is; and making virtual points. |
| Mechanical | The model: equipment, what feeds what, loops, zones. Points are shown under their equipment and are not changed there. |

Three tabs, with the building picker in the heading as on Data quality.

### Bind

What Mechanical does today with the Devices panel, moved whole.

- Left: the building's devices and the points each was found to have,
  with the ones not yet bound first.
- Right: the model as a tree (spaces, equipment), read only. Points are
  dragged onto an equipment or a space, as now.
- The panel of a point (name, class, unit, located in, read from, Historian
  ID) opens here.
- Suggested names, binding by table and the bind table template are
  reached from here.

Nothing about binding changes in 0.21.0 except where it is done. The
operations and the agent's tools (`bind_point`, `bind_points`,
`bind_table`, `set_point`, `suggest_point_names` and the rest) keep their
names and behaviour, so an assistant or a script that binds points today
is not broken.

**Meters and kinds (0.30.3).** A meter is Utilities' and was left out of
this list, so nothing on the screen could put a point on one. It is now a
fourth group (the meters of the building, from `utilities`), and the list
can be narrowed to one kind (All, Equipment, Meters, Loops and systems,
Spaces), as the Virtual points picker does. Binding itself did not change:
a meter is an equipment to `bind_points`, and a point on one is published
with the meter as its owner.

**What is selected (0.30.4).** The owner, binding the first meters: a
selected row should open to its points where it is, and the middle should
say what the thing is, because a meter cannot be bound with confidence
without its ID, account and what it measures in view. So the left list is
a tree one level deep (a row, its bound points, Remove on each), and the
middle is the selected thing's details from what the page already reads
(`utilities`, `mechanical`, the space tree): no new operation. The details
are read only; a meter's link opens it on Utilities (`?meter=&building=`).

**Bind and Unbind buttons (0.45.3).** The owner found no way to unbind
a point: the small **Remove** on a bound point's line was not seen for
what it does, and binding was only by dragging. Above the middle there are
now two buttons, **Bind** and **Unbind**, each usable only when its
selection is made:

- **Unbind**: a bound point is selected on the left (opened under its
  owner's row). Bind cannot be pressed then.
- **Bind**: an equipment, a meter, a loop or a space is selected on the
  left, and one or more unbound points are picked on the right. It opens
  the same naming dialog as a drop. Unbind cannot be pressed then.

A button that cannot be pressed says, on hover, what to select. Dragging
still works. **Remove** is called **Unbind** everywhere it took a point
off (its line under the row, the foot of its panel), and the Points table
has **Unbind** on each row. The tab keeps the name Bind. No operation
changed: both buttons call what the drop and Remove called
(`bind_points`, and `bind_edit` with `unbind`).

On Mechanical, a point under an equipment stays listed. Choosing it shows
what it has, to read, with a link that opens the same point on Data
integration, where it is changed. The Devices view on Mechanical's right
side is removed (the owner, 2026-12-05): devices are seen on Data sources
and bound here.

### Points

Every point of the building in one table: name, class, unit, the equipment
or space it belongs to, where it is read from (a device, or "virtual"), and
whether it is published. Filters by device, equipment class, point class,
and "no unit", "no class". Several rows can be chosen and given a class or a
unit together.

This is new. Today a point can only be reached through its equipment, and
there is nowhere to see that forty points have no unit.

**Needs attention (0.45.3; the Point check page since 0.46.1).** Two checks of what points are moved here
from the Ontology check page, at the owner's asking: everything on a point
should be in one place, and these are work on points, not on the ontology.
No new page and no new tab: they sit above the Points table as two sections
that open in place, each read when opened, for the building chosen at the
top (or every building).

- **Point class vs. name** (0.42.0, `too_general`) is as it was.
- **Setpoints and their sensors** (0.44.0) gains what it lacked: each row
  has a picker of the sensors it could be for, the suggested one chosen,
  and **Link**; rows can be ticked and linked together (a dry run, then
  Commit); the bulk button for the suggested ones stays; and the links made
  are listed with **Unlink**. Reading the links made is a new operation,
  `setpoint_links` (route `/api/points/setpoints/links`, MCP
  `setpoint_links`, `plenum setpoints links`).
- The rule for a zone's temperature setpoints changed with the move (see
  `decisions.md`, 0.45.3): they are never offered a discharge or supply air
  temperature sensor, and the one zone air temperature sensor of the owner,
  or of the spaces it feeds, is the suggestion. By Brick class, not by name.
- The Ontology check keeps one line for each with its count over every
  building and a link, `/integration?tab=points&attention=class` or
  `attention=setpoints`, with `building=` empty so the counts match.
- An assistant's answers are short by default (`setpoints_to_link`: counts
  and, per finding, ids, names and the suggested sensor's id;
  `link_setpoints`: how many and the first 20 pairs); `detail=true` gives
  the whole rows. The web page reads the whole rows, as before.

**Needs attention, one list (0.45.4).** The owner's word on 0.45.3 with
real data: better placed, but "Point class vs. name" and "Setpoints and
their sensors" are new terms that will confuse people; make it easier. The
two titled sections are replaced by one list of plain sentences for the
building chosen, after Data quality's Clean tab: each line says what is
wrong and asks the fix, the suggestion already chosen; one click fixes it;
**Undo** takes back the last thing done.

- Three kinds, with chips and counts: **Wrong type** (`too_general`),
  **Setpoint not matched** (`setpoints_to_link`; the page says match and
  unmatch, the ops, routes, CLI and MCP keep link) and **No unit**
  (`model_points`' `no_unit` rule, new on this list). **Matched** and
  **Left as it is** list what was answered, with **Unmatch** and **Ask
  again**.
- One request a building: `needs_attention` (route
  `/api/points/attention`, MCP `needs_attention`, `plenum points
  attention`) reads the points once and gives them to `too_general`,
  `setpoints_to_link` and `setpoint_links`.
- Alike lines are one line: the same point name and type on owners of the
  same class with the same suggestion ("108 setpoints like this one", with
  **Match all 108 like this** and **Show them**).
- **Leave it** on a Wrong type line keeps the answer (`point_check_left`,
  migration 0090; `leave_as_is`); `too_general` leaves such points out and
  counts them as `left`.
- A unit is suggested only from what the model already carries: the
  commonest unit of the other points of the same class on owners of the
  same class (at least two, three quarters agreeing), else of the same
  Brick quantity (`brick_class.quantity`, read by `brick-load`; at least
  three, three quarters agreeing; Brick's plain Dimensionless quantities
  are no evidence). No suggestion otherwise.
- Points that rightly have no unit: `point.no_unit` (a person's answer,
  **It has none**, `set_point(s)(no_unit=True)`, `plenum points set
  --has-no-unit`), and `brick_class.no_unit` (a count by the ontology, or an
  owner's class added with `no_unit`). Neither is published nor changes the
  setup hash, so neither holds the point. `model_points` gives each point
  `unitless` ("point", "class" or null) and leaves both out of `no_unit` and
  `missing="unit"`.
- Every fix is undone with an existing operation: a class set back (and
  the name), a point moved back and the part it made removed, a match
  unmade (`unlink_setpoints`, several at once), the device's unit given
  back, "has none" or "leave it" taken back.
- The Ontology check's two lines read "N points may be the wrong type" and
  "N setpoints are not matched to a sensor" and link to
  `attention=type|setpoint` (`class` and `setpoints` still work). Gone in
  0.46.1 (below).

**Point check, a page of its own (0.46.1).** The owner's call: the list
leaves the Points tab for its own page, **Point check**, in the Point data
section of the menu, below Trends. His reason for Point data and not the
Model section: modelling alone never meets these; they come up once points
are integrated. (Claude had suggested Model; he kept Point data. This
reverses 0.45.3's "no new page".) In the same release the **Ontology
check** is named **Model check**, after its section of the menu.

- The page is the building picker and the same list (`NeedsAttention`),
  filling the page. No description line under the heading, at the owner's
  word: add one only if people mix it up with Data quality.
- The Model check no longer keeps the two count lines; nothing about points
  is on it.
- Nothing else changes: the same request (`/api/points/attention`), the
  same MCP tools and CLI commands, no migration.
- Old addresses still work: `/ontology-check` (and the older
  `/brick-check`, `/completeness`) opens `/model-check`;
  `/integration?tab=points&attention=…&building=…` opens
  `/point-check?attention=…&building=…`. The help topic of the Model check
  is still `ontology`; the new one is `pointcheck`.

### Virtual points

- A list of the building's virtual points: name, formula, what it belongs
  to, the state of its calculation (up to date, calculating, held, or the
  error).
- **New virtual point**: choose what it belongs to (equipment, space or
  meter), its name, class and unit, and write the formula. Points are put
  into the formula by choosing them from the model, not by typing ids.
- **The graph** (the one Data quality uses) draws the result over a chosen
  range before anything is saved, with the inputs beneath it. A formula
  that does not parse, reads a point that does not exist, or reads itself
  says so in words and cannot be saved.
- **Save** asks to confirm, as Publish does.

Everything on the page is also an MCP tool and a shell command, as
everywhere in Plenum.

## Virtual points

### What one is

A virtual point is a point. It has a name, a class, a unit, a kind and an
owner like any other, is exported to Brick like any other, and its samples
are in `point_data` under its `point_id`. What differs is where its samples
come from: a formula, not a device.

- In Postgres it is a `point` row with no device point behind it, and a
  row in a new table that holds its formula, the points the formula reads,
  its step, who wrote it and when. Every earlier formula of the point is
  kept with the dates it applied.
- In 0.21.0 a virtual point is a **number**. True/false and state results
  wait until something needs them.
- A virtual point may read another virtual point. A formula that would
  read itself, directly or through others, is refused when saved. The
  chain is at most five deep.

### When it is calculated

- **After each run of the stream**, for the times its inputs have gained
  since the last calculation. The stream runs every five minutes, so a
  virtual point is at most one run behind its inputs.
- **Once over history when it is made**, from the first time all of its
  inputs have samples. A long history is done in pieces and the page shows
  how far it has got.
- **Again over a range when an input changes there**: a fill, an
  exclusion, an undo, or samples that arrive late. The rows of that range
  are replaced the way a correction replaces rows (`data-quality.md`, As
  built in 0.20.5), so a reader never sees two rows for one time.

The calculation is done by the store, on the store's samples: the formula
is turned into one query that reads `point_data` and writes `point_data`.
Samples are not brought back to Plenum to be worked on. Postgres keeps
only a window of raw samples, so it could not be done there for history at
all.

### Lining the inputs up

Inputs do not report at the same moments, and some report only on change.

- A virtual point has a **step**: by default the longest interval among
  its inputs' sampling rules, and five minutes when none has one. A person
  can set it.
- At each step every input gives its **latest value at or before that
  time**, if that value is no older than a limit (by default three steps,
  or the input's heartbeat when it is sent on change).
- An input with nothing inside the limit has no value at that step.
- Unless the point is set to **leave the step empty** (0.45.2, below):
  then the limit is the step itself.

### When an input has no reading (0.45.2)

What "its latest value" means is right for a **level**: a temperature, a
power, a pressure. Its value a few minutes ago is still a fair value now.
It is wrong for a **quantity used in an interval**: the energy, water or
gas of one hour. When one hourly meter of a sum has no reading for an
hour, its reading of the hour before is counted again, and the total holds
use that nobody measured.

So each virtual point says which it is, in **When an input has no reading
for a step** (`missing`):

| Setting | At a step |
|---|---|
| **use its last reading** (`carry`) | each input gives its latest value at or before the step, inside its limit, as above |
| **leave the step empty** (`gap`) | the step has a value only when **every** input has a reading of its own inside that step: after the step before, at or before this one (`step time - step < reading time <= step time`). Nothing is carried from an earlier step |

- **A new point** takes `gap` when its class is at or under Brick's
  **Energy Sensor** or **Usage Sensor**, and `carry` otherwise. That is the
  whole rule: a class, not a unit or a name. A person can choose either
  for any point; the form shows the choice, already set.
- **A point made before 0.45.2** keeps `carry`. An upgrade changes no
  one's values. Its setup hash is unchanged too (`carry` is left out of
  it), so the upgrade holds no point.
- **Changing it** works like changing the formula or the step: the point
  is held until the building's points are published again, and its whole
  history is then worked out again.
- **Estimated and excluded** inputs count as before (What it carries from
  its inputs).
- **Readings on another spacing.** "One reading a step" holds only when
  each input is read once a step. With `gap`, the check (and the form)
  says so for an input read more often than the step (only its last
  reading in each step counts: the readings are not summed) and for one
  read less often (the steps between its readings are left empty). It is
  a note, not a refusal. A sum of daily meters and billing-period meters
  is not something one step can express: work each out at its own step.
- **A reading stamped at the start or at the end of its interval** both
  work, as long as every input of the point is stamped the same way: a
  reading exactly on a step time belongs to that step.
- **Late readings fill the gap.** A reading that reaches the store after
  the point passed its time is worked out again as for any virtual point
  (Late samples): the steps it left empty get their value.
- **Past data copied in** (`history.copy_history`, and the past-data
  requests that use it) marks every virtual point reading the copied
  points to work each copied month out again, since 0.45.2.
- **Not covered: a revised reading.** A sync source that sends a new
  value for a time already sent replaces it in Postgres, but the stream
  sends only samples newer than what it has sent of the point
  (`publish.md`, Point data), so the store keeps the first value and so
  does the virtual point. The same holds for a reading that arrives late
  but older than its own point's newest in the store. And a history copy
  never replaces a sample a point already has.

Switching many existing points at once:

```bash
plenum virtual missing gap "Building A"            # dry run: the usage and energy totals that would change
plenum virtual missing gap "Building A" --commit   # then publish the building's points again
plenum virtual missing gap --all-classes           # every virtual point, whatever its class
```

One point at a time: `plenum virtual set --point <id> --missing gap
--commit`, or over MCP `set_virtual_point` with `point` and `missing`
alone, or `set_virtual_missing` for many. A point a template made is
left out and named: set it on its template, which carries it to every
point it made.

Counters are summed as counters: a total of three energy counters is a
counter. A virtual energy or usage point is undecided until someone says, so
tick **Totalized** on such a total (0.49.1). Turning a counter into a rate
is a function of the language, if
0.20.6 has one, and otherwise comes later.

### What it carries from its inputs

| Inputs at a step | The virtual point's row |
|---|---|
| All measured | a value, `quality` empty |
| Any `estimated`, none missing | a value, `quality` = `estimated` |
| Any `excluded`, or any with no value (with `gap`: any with no reading of its own in the step) | no row |

`source` is `calculated` on every row, so a reader can tell a virtual
point's sample from a filled one (`generated`).

**No row, not a guess.** When an input is missing the virtual point has a
gap at that time. The finding is on the input, where it can be fixed, and
when the input is filled the gap in the virtual point closes by itself.

The data quality checks do not run on a virtual point's samples in 0.21.0.
Every fault in one is a fault in an input or in the formula, and a finding
on both would be the same problem twice. Device health does not count
them: no device delivered them.

### Publishing

A virtual point reaches the store only when a person publishes the
building's points, as for any point. Its formula is part of what was
published (`publish_points.setup_hash`): if the formula, step or unit is
changed afterwards the point is **held**, as a rebound point is, until the
points are published again.

In the store, `point` gains two columns: whether the point is virtual, and
its formula as written with point names, so a reader can see what a number
is made of without asking Plenum. The store's design goes up one version.

### Changing and removing

- **Changing a formula** recalculates the point's whole history, after
  the new result is seen on the graph. The earlier formula stays in the
  point's history with its dates.
- **Removing a virtual point** removes it from the model. Its samples stay
  in the store, as a removed point's do.
- **Removing or unbinding an input** is refused while a formula reads it,
  and says which virtual points do.

### Units

The person says what unit the result is in. Plenum does not convert
inside a formula in 0.21.0. It warns, and does not refuse, when inputs
that are added or subtracted have different units.

### Building totals

0.18.5 lets a meter be marked virtual: a sum of the meters under it. Until
now that is a mark and nothing is calculated. In 0.21.0, for each virtual
meter Plenum **proposes** a virtual point for each measure the meters under
it share (energy, power, flow), with the sum as its formula. A person
confirms it, and may change it first. A meter added under the virtual
meter later raises a new proposal; the formula is not changed without a
person.

### Who

Whoever may bind a point may make a virtual point. Publishing stays its
own permission.

## Scaling and unit conversion

Asked by the owner, 2026-12-05: a value that has to be divided by ten to
read right, or a point reported in one unit and wanted in another.
Agreed by the owner the same day, with putting right what is already in
the store.

This is **not a virtual point**. A second point beside the wrong one would
leave the wrong one in the store for a reader to pick. It is a setting of
the bound point itself, in its panel on Data integration:

- **Adjust**: multiply or divide by a number, then add or subtract one.
  "Divide by 10" is this. Today only a Modbus register has a scale; this
  gives every point one, whatever its device.
- **Convert**: the unit the device reports and the unit to keep. Plenum
  converts between units of the same measure that it knows (°F and °C, W
  and kW, and so on) and refuses a pair that is not the same measure.
- The panel shows the latest raw value and the finished one side by side,
  so the effect is seen before it is saved.

It is applied where a sample is already made into its finished value, as
it is sent to the store (`ops.stream`). What the device sent stays as it
was in Postgres for the window. The adjustment is part of what was
published, so changing it holds the point until the building's points are
published again, as changing its unit does now.

**Samples already in the store** were sent under the old setting. Once the
changed point is published, its panel says that earlier samples do not
read as it does now and offers to correct them, from a date the person
chooses or from the first sample. The rewritten rows are not marked
`estimated`: they are the measured value, read correctly.

As built (`ops/adjust_history.py`, migration 0059):

- Every publish of a building's points records, per point, from which
  sample on a new adjustment holds (`point_value_setting`). So Plenum knows
  which setting each stretch of a point's samples was sent under, and a
  correction rewrites only the stretches that differ from the present one.
- Every adjustment is a straight line (a x value + b), so one line takes a
  stretch from its old setting to the present one and the store does the
  arithmetic: the rows as they are go to `point_data_measured` unless the
  sample already has a row there, the rewritten rows are added with one
  `sent_at`, the rows they replace are deleted. Each step is safe to do
  again.
- The record (`point_history_correction`) is written to Postgres before
  the store is touched. A correction that stopped part way is finished the
  next time the point is corrected, with nothing scaled twice.
- Undo works back along the same line, newest correction first, and leaves
  the record marked undone.

Limits, said in the help too:

- A stretch holding samples that were filled or excluded is refused until
  those are undone: their measured copies are in the old setting.
- A value taken back by undo went through the arithmetic twice, so it can
  differ from what was sent in its last digit. What was first sent is in
  `point_data_measured`, exactly.
- Findings are not judged again after a correction.
- 5,000,000 samples a correction.
- `point_data_measured` now also holds rows a correction of this kind
  replaced; its description in the store still speaks only of fills.

## Python

`plan.md` (road to version 1, step 6) has: formulas for computed values,
and scripts as files on the Plenum host, reviewed like code, listed and run
from a page by an admin. No Python typed into a web page, because that is
letting anyone with a login run code on the server.

This design keeps to that. 0.21.0 has formulas only. Where a formula is
not enough (a lookup table, a model of a chiller), the later answer is a
script on the host that reads named points and returns a series, which an
admin approves and a virtual point is then pointed at. It is not designed
here.

## Not in 0.21.0

- One formula used on many equipment of a kind (the same virtual point on
  two hundred terminal units). It needs formulas that name a point by its
  place ("this unit's supply temperature") and belongs with templates.
  Proposed as 0.21.1; designed below as 0.22.1 (Templates).
- True/false and state results.
- Unit conversion inside a formula (a bound point's own unit is converted:
  Scaling and unit conversion).
- Python scripts.
- Data quality checks on a virtual point's own samples.

## The order it is built in

One release, 0.21.0, in this order, each step tested before the next:

1. The page and the Bind tab: binding moved off Mechanical. No migration.
2. The Points tab.
3. Virtual points: the table and migration, the calculation in the store,
   the recalculation when an input changes, publishing, the tab with its
   graph, the shell and the agent's tools.
4. Building totals proposed from virtual meters.
5. Help, runbook, release notes.

Steps 1 and 2 need nothing from 0.20.6. Step 3 starts when 0.20.6 is
merged.

## The owner's questions

Asked and answered 2026-12-05: yes to each as written, with the additions
marked.

1. **The name.** "Virtual points" in the product, not "generated points".
2. **Mechanical** shows points under their equipment, read only, with a
   link to Data integration; everything that changes a point moves.
   *The owner added: the Devices view on Mechanical is removed.*
3. **"Coding"**, in "binding, virtual point creation, coding", is read as
   giving points their class and name, and writing formulas.
4. **Python**: formulas in the page for 0.21.0; Python later, as approved
   scripts on the host, never typed into the page. *"Yes for now": to be
   looked at again.*
5. **A missing or excluded input** leaves a gap in the virtual point, and
   the finding stays on the input.
6. **Changing a formula** recalculates the whole history; the old formula
   is kept on record.
7. **Building totals** are proposed by Plenum and confirmed by a person.
8. **One formula on many units** waits for 0.21.1.
9. **Who**: anyone who may bind points; publishing is still its own step.
10. **The page** has three tabs: Bind, Points, Virtual points.

## As built in 0.21.0

`ops/virtual.py` (the model), `ops/virtual_calc.py` (the calculation),
`ops/adjust.py` and `ops/adjust_history.py` (scaling and conversion),
`ops/point_list.py` (the Points tab); migrations 0059 and 0060. Where
this differs from the design above, this is what was built.

- **Names in a formula.** `[Point name]` is a point of the virtual point's
  own owner; `[Owner: Point name]` is another owner's, the building's own
  first when the name is in several; a point id in the brackets is taken
  too. The ids are fixed when the formula is saved and the formula is
  written out again from the points' present names. At most 12 points.
  How long the formula is does not matter: written out with its owners'
  names, a sum of 12 meters' points is often over 1,000 characters. There
  is only a bound of 10,000, checked on the formula as it is kept, so a
  formula that is saved can always be worked out (0.45.1; until then the
  500 characters of a check's formula were checked on what was typed, the
  formula was kept longer, and the calculation refused it).
- **The language** is 0.20.6's parser with two options added
  (`formula.parse(..., max_refs=, this_point=False)`, and `max_length=`
  since 0.45.1): nothing beside it.
- **The step** defaults to the longest published interval among the
  inputs, else five minutes. **The limit** on an input's age is the
  largest of three steps, twice the input's own interval, and its
  heartbeat (and a little) when it is kept on change.
- **How far it is worked out**: to what the stream has sent of each
  input's building, not to each input's own newest sample, so one dead
  input makes gaps and does not stop the point.
- **One point that cannot be worked out** stops itself, not the run
  (0.45.1): why is kept on the point (its state is *stopped*, with the
  reason), the run goes on to the next, and the run's line on Diagnostics
  gives the first such reason. A virtual point reading one that stopped
  before it had any value says so as its own reason. Until 0.45.1 one
  formula the calculation could not read ended the whole run, every run.
- **Late samples** of an input, arriving after the virtual point passed
  that time, were not picked up in 0.21.0; they are since 0.22.2 (Late
  samples, below). A fill, an exclusion, an adjustment correction, and
  the undo of each, always were.
- **Replacing rows**: each piece is added under one `sent_at`, then what
  the point had in that stretch before is deleted. A reader sees the old
  values until the new are there, never a gap, for the moment between.
- **`source` is `calculated`**, `point.origin` is `generated` (the word
  the store already had), and the store's `point` gains `formula` only.
  Design version 10; no area's version moves, so nothing reads as changed.
- **A virtual point's name** is free, defaulting to its class's name.
- **Building totals** are proposed where every meter under a virtual
  meter has exactly one number point of a class, in one unit, and the
  virtual meter has none of that class.
- **Not built**: the graph of Data quality is not reused (the tab draws
  its own, with the inputs beneath); the page shows where a calculation
  stands but not a percentage; a virtual point is not offered on a
  point's own panel; Brick export carries the point, not its formula.

## Not settled

- Whether Brick has a way to say a point is calculated. It has one for
  meters (`isVirtualMeter`). To be checked against the Brick release
  Plenum loads before the export is written; until then the formula is
  carried in the store and in Plenum, not in the Brick export.
- How long a full recalculation takes on a real building's history. To be
  measured on the first one before a default for the piece size is chosen.
- What a reader should see while a history is being recalculated. As
  built it is replaced piece by piece, oldest first, so a reader sees new
  values up to a time and old ones after it for the minutes it takes.

## Late samples (0.22.2)

A virtual point is worked out to what the stream has sent of the
building, so it does not stop for an input that has gone quiet. When that
input's samples then arrive (its node was down and delivers what it kept,
the point was held and is published again, or a sample was slow on its
way) the virtual point had already passed those times: it had gaps there,
or a value made from the input's last sample before them.

Since 0.22.2 the stream tells it. In the transaction that records a batch
as sent, every virtual point that reads a point of the batch, and is
worked out past the oldest sample just sent of it, is marked to be worked
out again from that sample to where it stands
(`virtual_calc.mark_late`). The run of the calculation that follows the
stream replaces that stretch, as it does after a fill. A virtual point
that reads it follows on the next run.

- **Exact, not a look back.** Nothing is worked out again unless a sample
  really came late, and there is no limit on how late: a week delivered
  after an outage is a week worked out again, in pieces, a run carrying
  on where the last stopped.
- **The ordinary case costs one statement in Postgres a batch** and marks
  nothing: a new sample is newer than what the virtual point has reached.
- **One stretch a point.** Two late stretches far apart are worked out
  again as one, with what is between them.
- `plenum store stream` says for how many virtual points samples came
  late; the JSON has it as `late` on each building.
- **Not covered**: a sample older than its own point's newest in the
  store. The stream does not send it at all (`publish.md`, Point data),
  so no reader has it, virtual point or not. And the mark trusts that the
  stream and the calculation do not run at once, which the one timer
  service sees to; `plenum virtual run` by hand during a late batch could
  pass those samples by until the next late one.

## Templates

Designed 2026-12-06 for 0.22.1 (planned as 0.21.1; Trends took 0.22.0
first). The owner said yes to the six questions at the end on 2026-12-07,
and it was built that day: As built in 0.22.1, below.

A template is a virtual point written once for a kind of equipment and
made on every equipment of that kind: the temperature difference across
every air handler, the load of every chiller. Without it the same formula
is typed two hundred times, and a correction to it two hundred times
again.

### What one is

A template holds:

- a **name**, to find it by;
- what it is **for**: a Brick equipment class, which takes in the classes
  under it (Air Handling Unit takes in every kind of air handler). Meters
  are equipment, so a template can be for a meter class;
- the point it makes: **class**, **name** (the class's name unless given),
  **unit**, **step**;
- the **formula**, in the same language, naming points by what they are:

      [Return Air Temperature Sensor] - [Supply Air Temperature Sensor]

In a template a `[name]` is read on each equipment in turn: first as a
point of that equipment with that name, then as the one point of that
equipment of that Brick class, or of a class under it. A template's
formula names only points of the equipment itself.

### What it makes

Each point a template makes is an ordinary virtual point: its own row,
its inputs fixed to point ids, worked out, published, held and removed by
everything 0.21.0 built. It also records which template made it. Nothing
in the calculation or the store changes, and a reader of the store cannot
tell a templated point from a hand-written one, nor needs to.

### Applying one

Plenum never makes a point without a person (as with building totals).

- **Apply** shows every equipment the template is for, in one building or
  in all, in three groups: **will get the point**; **has it already**;
  **cannot**, with why in words (no Supply Air Temperature Sensor; two
  points are a Return Air Temperature Sensor, name one; it already has a
  point of that name).
- The person may untick any, then confirms. The points are made together.
- An equipment added later, or one that gains the missing point, is not
  given the point by itself. The template's row says "3 more equipment
  can have this" and Apply is run again.
- A unit the template skips is never an error: it is listed, so the gap
  in the model is seen and fixed at its source (bind the point, give it
  its class), not worked around.

### Changing and removing

- **Changing a template's** formula, step, unit or class changes every
  point it made, after the result is drawn for one of them and the count
  is confirmed. Each is then held until its building's points are
  published, and its history worked out again, as for any changed virtual
  point. An equipment the new formula cannot be read on keeps its point
  as it was, and is listed.
- **A point made by a template is not changed by hand.** Its panel says
  which template it is from. **Detach** makes it an ordinary virtual
  point, which the template no longer touches.
- **Removing a template** leaves its points as ordinary virtual points,
  unless the person ticks to remove them too.

### Where

On Data integration, the Virtual points tab gains a **Templates** list
above the points: name, what it is for, formula, how many points it has
made and how many more it could. Templates are not of a building: one
serves every building. Also `plenum virtual template list|set|apply|
detach|remove` and the agent's tools of the same names.

### Not in 0.22.1

- **Sums over what is under an equipment** (a building total over however
  many meters there are). 0.21.0 already proposes those for virtual
  meters; a template's formula has a fixed number of names.
- **Points of other equipment** ("the air handler that feeds this box").
  It needs the formula to follow `feeds`, and a rule for when there are
  two. Wanted, and next after this.
- **A shipped library** of templates. A template depends on which classes
  a site binds and in what unit; one written here would be a guess about
  someone else's building. The help gives three worked examples to copy.

### The owner's questions

Asked 2026-12-06, answered 2026-12-07: yes to each as written.

1. **Matching by Brick class**, with classes under it taken in, and by
   name first when a point of that name is there.
2. **Apply is confirmed by a person**, and new equipment is offered, not
   filled in by itself.
3. **A change to a template changes all its points**; a single point is
   changed only after Detach.
4. **Sums over submeters and points of the feeding equipment** wait.
5. **No shipped library**, examples in the help.
6. **The version** is 0.22.1.

### As built in 0.22.1

`ops/virtual_template.py`, migration 0061 (`virtual_template`, and
`virtual_point.template_id`). Where this differs from the design above,
this is what was built.

- **A class in a formula** is written by its curie, its Brick name or its
  name in words (`[Supply Air Temperature Sensor]`). A name that is no
  point's name and no class is "it has no ...", on every equipment.
- **A point id in a template's formula is refused**: an id is one
  equipment's point.
- **Equipment is refused as what a template is for**: it is everything.
- **The step** may be left to each point, which then takes the longest
  interval among its own inputs, as a hand-written one does.
- **Apply** takes one building or all, and a list of equipment to keep it
  to. The page starts with the building chosen in the heading.
- **Draw** is for one equipment: the first that can have the point, in
  the chosen building when there is one.
- **Changing a template** is tried first without saving, and the page
  says how many points change and how many cannot follow before it asks.
  A point whose equipment is no longer of the template's class keeps its
  point as it was.
- **Remove** asks whether the points go too, and with them is refused
  while another formula reads one.
- **Not built**: a template edit is not in the edit log (a template is no
  entity; its row holds who made and last changed it); the class and
  unit pickers of a templated point's panel are not greyed, the save is
  refused instead; a template cannot be for a space, a loop or a system.

## Sync sources (0.30.0)

Plenum has two kinds of data source, and the difference is who stamps the
time.

| Kind | Who stamps the time | How the samples arrive |
|---|---|---|
| A device (BACnet, Modbus, a controller's REST API) | Plenum, when it reads the value | A node polls it |
| A **sync source** | The source, which already holds the sample with its time | The source sends them |

A sync source is another system that holds samples: an existing historian, a
utility's interval data loaded into one, a feed. Plenum does not read it. A
small program on the source's side, the **sender**, calls Plenum with a
token. Nothing in Plenum knows which system it is; a sender is written for
its system, and `examples/sync-sender/` has a reference one that reads CSV
files and shows the whole protocol.

A point has one live source. It is read from a device or bound to a sync
source, never both.

### What a person does

1. **Add the source** (Data sources, Sync sources, Sources; or `plenum sync
   add`). An admin's. Plenum shows a token once and keeps only its hash.
2. **Give the sender the token and Plenum's address.**
3. **The sender sends its point list.** Nothing is in the model yet.
4. **Bind the points that are wanted**, on Data integration. The source is
   one entry under Devices and opens as its own tree: its sites (the
   `group` of each point), each site's equipment (`attributes.equip`, where
   the sender gives one), then the points, each Bound or Unbound. A point
   is dragged onto what it belongs to as a device's learned point is. A
   bound point is published and streamed like any other.
5. From then on the sender sends each bound point's new samples.

### How a source is shown (0.30.1)

A sync source is one data source to a person, as one BACnet network is,
however many sites it covers. So:

- **Data sources** lists one row a source. Its **Points** are only the
  points that are in the model: a source may list a hundred thousand
  points of which a few hundred are wanted, and a flat list of all of them
  helps nobody. The source's sites are a second tool (**Sites**), for
  switching one off or changing its pace.
- **Data integration, Bind** is where all of what the source lists is
  seen, as a tree read one level at a time: `sync_tree(source)` gives the
  sites with their counts, `sync_tree(source, site)` a site's equipment,
  `sync_tree(source, site, equip)` the points (at most 2,000 an
  equipment; `find` and `unbound` narrow every level). `sync_points(source)`
  is the bound list. Both are on the web API
  (`/api/sync-sources/{code}/tree`, `/points`), the shell (`plenum sync
  points`) and the tools.

Storage did not change: a site is still a `connection`, which is what
gives it a pace and a switch. Only what is shown did.

### The three calls

(Two more, for past data a person asks for, are under Bring in past data.)

All three carry `Authorization: Bearer <token>`: no session, no user. A
sender that runs inside one of several projects (databases, tenants) of
its system also sends `X-Plenum-Sync-Scope: <that project's name>`. A sync
source can be said to be for one project (`set_sync_source`, **Set…** on
the screen); every call from a sender that names another, or none, is
then answered 409 with the reason, and the refusal is kept on the source.

| Call | What it is |
|---|---|
| `POST /api/sync/points` | The source's point list: `id`, `name`, `group`, `kind` (number, bool, enum, string), `unit`, `description`, `attributes`. A point may also say where its group is at the source, outermost first (`group_path`, up to 6 names, such as `["Campus", "East Wing", "Floor 1"]`): the source's tree then opens level by level (0.34.2). It may say as well where its equipment is inside the group (`equip_path`, up to 6 names, such as `["Floor 1", "Room 101"]` or `["Floor 1", "AHU-1"]` for a part of AHU-1): the group then opens to floors, rooms and equipment as the source arranges them, and a group is never split or renamed for it (0.40.1). Up to 5,000 points a call; a longer list goes in parts under one `run`, the last part saying `"last": true`. A point that was in no part is then marked missing, never deleted |
| `GET /api/sync/wanted` | The points a person bound, each with `received_through`: the time of its newest sample Plenum has. Also `interval_s` (how long to wait before asking again), `keep_from` (the oldest time taken), `max_samples`, `scope` (the project the source is for, or null) and `send_points`: true when a person has asked for the point list (**Learn**, `learn_sync_source`) and no whole list has ended since. A sender that sees it sends its list |
| `POST /api/sync/samples` | Samples of bound points: `{"points": [{"group", "id", "samples": [[time, value], ...]}]}`. A time is text with its zone (`2026-12-09T14:00:00Z`) or milliseconds since 1970. Up to 50,000 samples a call |

**Plenum holds the marks.** The sender asks what is wanted and sends what
is newer. It keeps no state, so it can be stopped, moved or reinstalled
without losing or repeating a sample.

**Plenum sets the pace.** How often a source is asked to send is the tuning
of its groups (How often: 15 minutes unless changed), given to the sender as
`interval_s`.

### What is taken, and what is not

- **Only a bound point takes samples.** A sample of a point nobody bound is
  counted and dropped. Nothing unapproved lands.
- **Nothing older than Postgres keeps** (Settings, "Keep samples in Plenum").
  Years of history do not go through the web service: they go to the
  landing table in the data foundation (`publish.md`, History import). The
  sender is told `keep_from` and sends the rest there, when a person asks
  for it (Bring in past data, below).
- **Nothing from the future.** A sample more than five minutes ahead of
  Plenum's clock is a wrong clock.
- **A time with no zone is not guessed at.**
- **A sample sent twice is kept once.** The same point and time again
  replaces the value, so a correction that has not yet gone to the store
  takes effect.
- **A group switched off takes nothing**, and its points are not asked for.

The answer to each call counts what was not taken, by reason, and Data
sources shows the totals and the last reason for each source.

### Where the samples go

Into the tables a node's historian writes (`volttron.topics`, `volttron.data`),
under a path that starts with the source's code. So `sample`, the stream to
the store, Trends, Data quality, virtual points and alerts read a synced
point like any other, and nothing downstream was changed for it. Three
things do differ:

- **The store says so.** A synced point's row in `point` has `origin =
  sync`, and its rows in `point_data` have `source = sync`.
- **No interval is promised.** `point.sample_interval_s` is null: the
  samples come at the source's own spacing, which Plenum does not know.
- **No status flags.** A source does not report alarm, fault, override or
  out of service for each sample, so those are unknown, not clear.

A group's status on Data sources is not judged by its newest sample, which
carries the source's time and may run hours behind (utility data arrives a
day late). It is **ok** while the sender keeps asking Plenum what to send,
and **fail** when the sender has been quiet for three of its intervals.

### Who

Reading the sources is any signed-in user's. Binding is an operator's, as
for a device. Adding a source and making a new token are an admin's: the
token is what lets a system outside Plenum write samples. A token of a
node that reads devices is refused on these calls, and a sync source's
token gets nothing from a node's.

### Not in 0.30.0

- **A sender for a particular historian.** The reference sender reads files.
  The first real one is the next release.
- **A source's past data for its own points.** History import (0.29.0)
  matches landing rows by historian id, so in 0.30.0 a synced point's
  history before `keep_from` needed its historian id set like any other
  point's. From 0.30.7 binding sets it: the point's historian id is the id
  the source lists the point under (`acquisition._claim_history`), unless
  something already carries that id. The copy itself did not change.
- **Data quality rules that know a source runs behind.** A synced point
  that trails by a day can be found "stopped" by the checks as they are.
- **Removing a source.** Its groups can be removed like devices and its
  token revoked; the source itself stays listed.

## Bring in past data (0.41.0)

A sync source sends what is new. What it holds from before Plenum is the
other half. Since 0.29.0 that went by History import (`publish.md`): a
sender wrote the years to the landing table in the store, and Plenum copied
them to the points. It worked, and it took a person at each end: somebody
ran the sender on the source's side for a span of dates, and somebody then
asked Plenum to copy what had landed.

From 0.41.0 a person asks once, in Plenum, and the two systems do the rest.

```
a person            Plenum                     the sender              the store
asks: a site,  ->   holds the request,    <-   asks what is wanted
back to a           a month at a time,         (`past` in the answer)
month               newest first          ->   is handed a month and
                                               the ids to send      -> history_landing
                    copies that month     <-   says the month is in
                    to the points                                   -> point_data
```

### What a person does

On Data sources, Sync sources, Sources, **Past data** on a source's row
opens a panel. Pick a site (or every site that has points), pick how far
back, and click **Bring in past data**. The panel then shows each request
and its months: waiting, being sent, sent and being copied, in. An admin's,
like Learn: it sets the source system reading for a long time.

Also `plenum sync past CODE --ask [--site NAME] [--since 2024-01]
--commit`, `plenum sync past CODE` for where it stands, and the tools
`past_data`, `bring_in_past_data`, `cancel_past_data`, `retry_past_data`.

### Which points

The ones that **know where their past data comes from**. Nothing new was
invented for this: a published point claims rows of the landing table by
its historian id, as in History import, and binding a sync source's point
fills that id in (0.30.7). So:

- a point bound from the source takes its past data with nothing more to do;
- a point that is read from a device, and carries the source's id for it as
  its historian id, takes it the same way: that is how a building that
  Plenum now polls gets the years its old historian holds;
- a point the source lists that no published point claims is not asked for.
  Nothing is read at the source that no point would take.

The building has to be published and its point data started (Publish):
history lands under published points.

### What is kept, so that a second ask is small

How far back each of the source's points has been sent (`history_sent`).
A later ask sends only what is new: for a point bound since, every month;
for the rest, only months further back than before. A month in which every
point was already sent is passed over without a call to the source. **Send
again what was sent before** (`again`) sends everything once more, for
after a historian id was put right; the copy still adds only what a point
does not have.

### The two calls a sender adds

Both with the source's token, like the other three.

| Call | What it is |
|---|---|
| `GET /api/sync/wanted` | Its answer has `past`: null, or `{"request", "group", "month"}` when a month of past data waits. A sender that does not look for it never picks a request up, and the request reads *waiting for the sender* |
| `GET /api/sync/past` | The next month to send: `{"request", "group", "month": "2026-10", "from", "until", "ids": [...], "table": "history_landing"}`. The sender writes each of those ids' samples with `from` <= time < `until` to the landing table (`publish.md`, History import: a source id, a time, a value), with its own account in the store. `{"request": null}` when nothing waits. The same month is handed out again until it is reported, so a sender that was stopped part way sends it again; of two rows for one id and time the store keeps one |
| `POST /api/sync/past` | The month is in: `{"request", "month", "rows": 1234567}`. May add `errors` (points it could not read; the month still counts) and `earliest` (the time of the oldest sample the source holds for these points: Plenum then passes over the months before it). `{"request", "month", "error": "..."}` instead says the month could not be sent at all: the request stops, shows the reason, and waits for **Try again** |

**Months, newest first.** The recent past is what people look at first, and
a request that is cancelled part way leaves no hole between then and now.

**The sender writes to the store itself.** Years of samples do not pass
through Plenum's web service (a large building is hundreds of millions of
rows a year). So a sender needs the store's address and an account that may
insert into `history_landing`. Plenum does not hand those out.

**Plenum copies each month as it is reported.** The web app looks every 20
seconds for a month that is in and runs History import's own copy for it,
for every building that has a point claiming one of the month's ids. All
of that copy's rules hold: a point's history stops at its first sample of
its own, a unit is converted or the point left out (the month then says how
many were), and a repeat adds nothing. `PLENUM_PAST_DATA=off` stops the web
app from copying; `plenum sync past CODE --work` then does it.

**One request a site.** A source's sites are asked one after another, in
the order they were asked for. A site with a request open cannot be asked
again until it ends or is cancelled.

### Not in 0.41.0

- **Clearing the landing table.** The rows stay until a person clears them
  (Import history, Clear), after a look at the building in Trends.
- **A request for part of a site**, or for one point. A site is asked whole.
- **An MQTT or Haystack source.** Plenum reads those itself; this is for a
  source with a sender.
- **Data quality and virtual points over the imported range**, as for any
  history import.

## MQTT sources (0.31.0)

A third way samples arrive, and the first where nothing is written or
installed for the source.

| Kind | Who stamps the time | How the samples arrive |
|---|---|---|
| A device | Plenum, when it reads the value | A node polls it |
| A sync source | The source | A sender on the source's side calls Plenum |
| An **MQTT source** | The message, where it carries a time; otherwise Plenum, when it arrives | The source publishes to a broker, and Plenum subscribes |

An MQTT source is a **broker**: a server that devices and systems publish
messages to, under topics, and that passes each message to whoever
subscribed. Plenum is one more subscriber. The publisher calls out to the
broker, nothing connects into it, and the same source serves anything that
can publish. Plenum only subscribes. It never publishes.

The broker is not Plenum's in this release: it is one a site already runs.
A broker that Plenum installs and manages where a site has none is the
next step, and connects to this same source.

### It is held as a sync source

An MQTT source is stored exactly as a sync source is: an `acquisition_node`
of kind `sync`, its groups as `connection` rows, its values as learned
points. What sends is Plenum's own listener, which calls the intake a
sender calls (`sync.take_points`, `sync.take_samples`) in the same process,
with no token because it is not outside Plenum. So the tree on Data
integration, binding, the Historian ID, publishing, the stream and the
rules about what is taken are the ones above, unchanged, and are not
written twice. `sync_sources` lists it with `via = "mqtt"`. What a sender
has and an MQTT source does not (a token, a project, Learn) is refused for
it with the reason.

What is its own is two tables (migration 0074): `mqtt_source`, what a
person says about the broker and its messages, and `mqtt_status`, what the
listener last saw.

### Layouts: how a message is read

Plain MQTT says nothing about what a message holds. There is no point
list, no unit and no fixed shape. So a person says how a source's messages
are read, once, as a **layout**:

| Field | What it says |
|---|---|
| `kind` | `json`: the message is a JSON object holding one or more values. `value`: the message is one value and its topic names it |
| `device_part` | Which part of the topic names the device, counted from 1 (`a/b/c`: `b` is 2). Empty: the whole topic |
| `values_at` | Where the values are in the message, as names joined by dots (`object`). Empty: the top level |
| `time_at` | Where the message's own time is (`time`). Empty: a sample is stamped when its message arrives |
| `name_at` | Where a name for the device is, shown in place of the topic part |
| `group_at` | Where the name of what the device belongs to is (an application, a site) |

Three layouts come with Plenum (`mqtt.PRESETS`):

- **LoRaWAN uplink** (`lorawan-uplink`). What a LoRaWAN network server
  publishes for an uplink it has decoded: topic
  `application/+/device/+/event/up`, the values under `object`, the time
  at `time`, the device's name and its application under `deviceInfo`.
  This is ChirpStack's event format. An uplink that no decoder turned into
  values has no `object` and is counted as not readable.
- **JSON, several values in a message** (`json`). The general case.
- **One value per topic** (`value`). The message is `21.4`, `true` or a
  short text; the last part of the topic names the value and the rest
  names the device.

In a JSON message a value inside a value is read to four levels and named
by its path (`fan.speed`); a short list of plain values is read as
`name.0`, `name.1`. A number, true or false and a text of up to 200
characters are values. At most 200 different values are read from one
message and a message over 1 MB is not read.

### A list of records (0.32.1)

A system that publishes many points, or one point's readings over time,
usually sends a list, one record a reading. A `json` layout reads it
wherever it finds one: where `values_at` points, as the whole message, or
under a name beside other values. Nothing is set for it.

| A record | Is read as |
|---|---|
| `{"id": "sat", "value": 12.5}` | The value `sat`. The name is the first of `id`, `name`, `point`, `tag`, `key` the record has; the reading is the first of `value`, `val`, `v` |
| `{"ts": "...", "value": 12.5}` in a list named `sat` | The value `sat`: a record that names nothing is a reading of the list it is in. In a message that is nothing but such a list, the value is named `value` and the topic is its device |
| `{"name": "ahu1", "sat": 12.5, "fan": {"speed": 40}}` | A thing with values of its own: `ahu1.sat`, `ahu1.fan.speed`. With no name, its place in the list (`0.sat`), for the first sixteen |

A list found under a name puts that name first (`sensors.sat`); point
`values_at` at the list (`sensors`) and the values are named as the
records name them.

**A record's own time.** The first of `time`, `ts`, `timestamp`, `t` in a
record that Plenum can read as a time is when that reading was measured.
It comes before the message's time (`time_at`), which comes before the
arrival. So one message may carry many readings of one value, each with
its time: what a source sends to catch up after it was cut off, or to
hand over an interval's readings at once. Up to 5,000 records are read
from one message. A `unit` or anything else in a record that has a
`value` is not read.

The names are fixed. A source that calls them something else is not read
yet; that waits for one to be met.

### How it maps to the tree

| In the message | In Plenum |
|---|---|
| The group (`group_at`) | A site of the source: one `connection`, one row under **Groups** on Data sources. A message that names none is in a group named for the source |
| The device (`device_part`, shown by `name_at`) | An equipment level in the Bind tree (`attributes.equip`) |
| A value's name | A learned point, `external_id` = `<device>/<name>` |

**Devices and values list themselves.** The first time the listener hears
a value it adds it to the list (up to 50,000 a source). There is no Learn
to click and no window to wait for; **list new devices and values** on the
source can be switched off once everything wanted is bound. A value that
stops arriving is never marked missing: plain MQTT has no way to say a
device is gone.

A unit is not read from a message, since messages do not carry one in any
standard place. It is set on the point, with Adjust and Convert, as for
any learned point. A counter (a pulse count that only goes up) is bound as
it is and turned into a rate or a usage by a virtual point.

### The time of a sample

The message's own time is used where the layout names one and the message
has it: a sensor that reports every fifteen minutes through a gateway is
stamped when it measured, not when the message got through. A time is
text with its zone or a number of seconds or milliseconds since 1970.
Where there is none, or it cannot be read, the sample is stamped when the
message arrived at the listener. The rules of a sync source then apply:
nothing older than Postgres keeps, nothing more than five minutes ahead
of Plenum's clock, and the same device, value and time again replaces the
value (a broker may deliver a message twice).

### The listener

The listener is in `plenum/mqtt_listener.py`. Since 0.31.1 the web app
starts it by itself, in a thread of its own, so a source works with
nothing installed or started; `plenum mqtt run` is the same listener as a
process of its own, for a site that wants it apart from the web app
(runbook 8.11). **One listens at a time for a database**: the one that
holds a Postgres advisory lock. Any other (a second web worker, the
service beside the web app) asks again every 30 seconds and takes over
when the first is gone. `PLENUM_MQTT=off` keeps the web app from
listening. For each
source that is on it keeps one connection to the source's broker. Every
five seconds it reads the sources again, so a change a person makes is
taken up without a restart; writes what arrived; and records how each
connection stands. `ops/mqtt.py` holds everything that decides what a
message means (`read_message`, `Collector`, `store`); the listener is the
connection and the loop.

- **MQTT 3.1.1, QoS 1, a session that is kept.** The broker holds messages
  for Plenum while Plenum is restarted, as far as the broker is
  configured to.
- **Its own client name.** A broker keeps one connection a client name
  and disconnects the earlier holder of it. Plenum makes a name for each
  source (`plenum-<code>-<random>`), shows it, and refuses a name another
  of its sources has. It cannot know the names other systems use: do not
  give it one of theirs.
- **Topics taken away are unsubscribed.** A broker remembers a client's
  subscriptions, so the listener keeps what it last subscribed to
  (`mqtt_status.subscribed`) and lets go of the rest.
- **While Postgres is away** samples are held in memory (up to 200,000)
  and written when it is back.
- **Status.** `connected`; `not connected`, with the broker's reason;
  `no listener`, when no listener has reported for two minutes; `off`.
  A broker that closes the connection before it answers (an access list
  on its host, a firewall) is said as that, not as a bare disconnect.
  Counted for each source: messages heard, messages its layout could not
  read with the last reason, and values nobody bound.

A group of an MQTT source has failed when Plenum is not listening, or when
it has bound values and no sample has come for as long as the group is
**expected to be heard from**: one hour unless changed (Data sources,
MQTT, Expected every). That is the sync kind's tuning profile read the
other way round: nothing is asked of an MQTT device, so the interval is
what is expected, not what is requested.

`plenum mqtt check CODE` tries a source before anything is bound: it
connects under a name of its own with no kept session, listens for 20
seconds, prints the devices and values the layout read, and writes
nothing.

### Security

- **Encrypted by default.** TLS with the host's certificate authorities,
  or a CA file for a broker with a private certificate. A plain
  connection is a choice, shown on the source's row as *not encrypted*:
  the login and every message then cross the network in the clear.
- **The login is in the credential store**, encrypted as a controller's
  is, under the source kind `mqtt`, and is never returned by the API, the
  tools or the shell. Only the listener, on the host, decrypts it.
- **Read only.** Plenum subscribes and never publishes. Give it a login
  of its own on the broker that may only read the topics it needs.
- **An admin's.** Adding or changing a source says where Plenum connects
  out to and with which login. Reading the sources is any signed-in
  user's; binding is an operator's.

### Not in 0.31.0

- **A broker of Plenum's own.** Built in 0.32.0: the next section.
- **Sparkplug B.** It adds a point list, units and a birth and death of
  each device to MQTT, which is what plain MQTT lacks.
- **Decoding a raw device payload.** A message has to arrive as values. A
  LoRaWAN network server does that with its device decoders.
- **A client certificate as the login**, and MQTT 5.
- **Publishing**: writing a setpoint to a broker.
- **Removing a source.** As with a sync source: it can be switched off.
- **Past data.** MQTT is live. What a system held before it started
  publishing comes by history import.

## Plenum's broker (0.32.0)

An MQTT source needs a broker. Many sites have one. A site that does not,
and whose devices or gateways can publish over MQTT, gets one from Plenum.

**It is a standard Mosquitto, and Plenum runs it.** Plenum does not
contain a broker of its own writing: a broker is the part devices on the
network talk to, and a mature one exists. What Plenum adds is that nobody
sets it up. The Mosquitto package is installed on the Plenum host once;
after that an admin switches the broker on in Plenum, and Plenum writes its
settings, its password file and its topic rules, starts it, tells it when a
login changed, and stops it.

### What a person sets

On Data sources, MQTT, **Broker** (`ops/broker.py`; the same from
`plenum broker ...` and the tools `mqtt_broker`, `set_mqtt_broker`,
`add_broker_login`, `set_broker_login`, `remove_broker_login`,
`add_broker_source`):

- **On or off, and where devices connect**: a port (1883), and a
  certificate file and its key file when devices are to connect encrypted.
- **A login for each device, gateway or system** that publishes, with the
  topics it may publish to. Plenum makes the password, shows it once, and
  keeps only the hash the broker checks (`mqtt_broker_login`). A new
  password can be made; the old one stops working.
- **The MQTT source that listens to it** (`add_broker_source`): an
  ordinary MQTT source with the broker's address and Plenum's own login
  filled in. From there on nothing is special about it: values list
  themselves, are bound, and keep samples as for any broker.

### Who may do what on the broker

- **Nobody connects without a login.**
- **A device login publishes to its topics and reads nothing.** One
  device cannot see or imitate another outside its topics.
- **Plenum's own login reads everything and publishes nothing.** It is made
  the first time the broker is switched on and kept in the credential
  store as `plenum-broker`, so the source names it like any broker login.
  The broker's password file is written from it each time, so the two
  cannot drift apart.
- **Plenum reads over the host's loopback**, on a second listener (port
  1884) that only the host itself reaches. Devices use the other. So an
  encrypted device port needs no certificate that also names `127.0.0.1`.

### Running it

`plenum/mqtt_broker.py`, a thread of the web app (or `plenum broker run`).
Every five seconds it reads what was set (`ops.broker.run_config`) and
brings the broker to it:

- **Files** in `~/.plenum/broker` of the user running Plenum
  (`PLENUM_BROKER_DIR`): `mosquitto.conf`, `passwd`, `acl`, and the
  broker's own `data/`. Readable by that user only. Written again
  whenever they differ from what was set.
- **A changed login** is taken up without a restart: the broker is told to
  read its files again, and it closes the connections of a login that was
  removed or switched off.
- **A changed port or certificate** starts the broker anew.
- **A broker that ends by itself** (a port in use, a certificate it cannot
  read) is reported with the broker's own last words and started again at
  the next turn.
- **Who is connected** is read from the broker's log: each login, from
  where, and when it last came or went (`mqtt_broker_status`).
- **One part of Plenum runs it for a database**, the holder of a Postgres
  advisory lock, as with the listener. If Postgres goes away the broker
  runs on: devices need not notice.
- **Stopping Plenum stops the broker.** A broker left behind by a Plenum
  that was killed is ended before a new one is started.
- **Messages for Plenum are kept across a restart** of the broker
  (its persistence is on), as far as they were sent with QoS 1.
- `PLENUM_MQTT=off` keeps the web app from running the broker, as it does
  the listener. `PLENUM_MOSQUITTO` names the binary when it is not where
  packages put it.

### Not in 0.32.0

- **Installing Mosquitto.** One package on the host, by whoever installs
  Plenum. A web app does not install system software.
- **Many logins at once**: enrolment from a list, or a device that asks
  to be enrolled. Logins are added one at a time, to a limit of 500.
- **Running a LoRaWAN network server.** LoRaWAN sensors reach MQTT through
  one. It is its own system with its own setup; it can publish to Plenum's
  broker with one login, and the *LoRaWAN uplink* layout reads it.
- **Bridging** to another broker, client certificates as logins, and
  topics a device may read (commands to devices).

## Haystack sources (0.34.0)

A fourth way samples arrive: a server that already keeps history and
answers the open Haystack protocol, read by Plenum. A building controller
or supervisor with a Haystack service installed (nHaystack is the open
one) is the case it was built for, and any Haystack server reads the same
way. Nothing is installed or changed on the server.

| Kind | Who stamps the time | How the samples arrive |
|---|---|---|
| A device | Plenum, when it reads the value | A node polls it |
| A sync source | The source | A sender on the source's side calls Plenum |
| An MQTT source | The message, or Plenum when it arrives | The source publishes to a broker, and Plenum subscribes |
| A **Haystack source** | The server, when it stored the sample | Plenum signs in and reads the stored history |

### Stored history, not live values

Plenum reads what the server has **already stored** (`hisRead`), from
where it last read to now. It does not open watches and does not poll
current values. Three reasons:

- The server stamped each sample when it measured it, so nothing is lost
  while Plenum or the network is down: the next read picks up where the
  last one ended.
- A subscription to thousands of live values is what makes these services
  heavy on a controller. A small read of stored rows is the lightest
  thing that can be asked of one.
- One path. What arrives is the same whether it is five minutes old or
  five days old.

The cost: **a point the server keeps no history for has nothing to
read.** Live sampling of such points is not built, and would be added
only if a site cannot do without it.

Plenum sends only `about`, `read` and `hisRead`. There is no code that
writes to a server.

### It is held as a sync source

Exactly as an MQTT source is: an `acquisition_node` of kind `sync`, its
groups as `connection` rows, its points as `connection_point` rows, its
samples through `sync.take_samples`. So Learn's list, the tree on Data
integration, binding, the Historian ID, late samples and
`plenum.point_data` are the code that was already there. `sync_sources`
lists it with `via = "haystack"`. A token and a project are refused for
one (nothing calls Plenum); **Learn is not**: asking for the point list
is the same call as for a sender (`ask_points`), and the reader answers
it.

Its own are three tables (migration 0077): `haystack_source`, what a
person says about the server; `haystack_status`, what the reader last
saw; `haystack_cursor`, how far each bound point has been asked.

### Signing in

The login is a credential of kind `haystack` in the credential store,
sealed as every credential is and never returned by the API, the tools or
the logs. `sign_in` says how the server signs a caller in:

| `sign_in` | What it is |
|---|---|
| `auto` (default) | Ask the server: a Haystack challenge is answered the Haystack way, a redirect to a login page with the station sign-in, a Basic challenge with Basic |
| `haystack` | The protocol's own sign-in (HELLO, SCRAM, a bearer token) |
| `station` | The web sign-in of a controller station: its login steps with SCRAM-SHA-256, then a session cookie |
| `basic` | HTTP Basic, over TLS |

The client is `plenum/haystack_client.py`, standard library only. TLS is
verified; a server with a private certificate is given its CA file
(`ca_file`). Give Plenum **a user of its own that may only read**, and
only what it should see.

The station sign-in was proven against a real station (SCRAM-SHA-256,
then `about`, `read` and `hisRead`). The protocol's own sign-in is tested
against a stand-in only in this release.

### Learn: one read, when a person asks

Nothing is listed until a person presses **Learn** (or
`plenum haystack learn CODE --commit`, or `learn_sync_source`). The reader
then sends one `read` with the source's filter (`learn_filter`, default
`point and his`: every point that keeps history) and takes the answer
through `sync.take_points` as one complete listing, so a point the server
no longer has is marked missing. The protocol has no paging: a server
with a very large number of points is narrowed with the filter, for
example to one site. More than 200,000 records in one answer is refused.

Each record becomes a point (`ops/haystack.to_point`):

- **Its id** is the record's id, as the server gives it. On a controller
  station that is the point's path, so **a point that is renamed or moved
  there is a new point to Plenum**. Proposing the rebind is not in this
  release.
- **Where it is** is found from the record, with nothing set (0.34.2).
  A server that tags places is read by its place tags, outermost first:
  `siteRef`, `buildingRef`, `floorRef`, each used where the record
  carries it. Its **equipment** is the value of `equipRef`. A server
  that tags neither is placed by where it keeps the point: the equipment
  is the component above the point's folder, the levels the folders
  above that. `group_tag` is for a server that names its places with
  other tags: one of the three place tags starts the levels there,
  another tag is one level, and several separated by commas are exactly
  those levels.
- **The levels are kept**, outermost first, beside the group's name
  (`group_path` on the point as listed, `connection.driver_config.sync_path`
  as stored, `path` on a site of `sync_tree`). On Data integration the
  source opens folder by folder: site, building, floor, equipment,
  points. The group itself is still one row on Data sources, named with
  all its levels (`Campus / East Wing / Floor 1`). 0.34.0 kept the first
  level only, so a server with buildings and floors opened as one long
  list of equipment.
- **Its name, unit and kind** are the record's (`navName` or `dis`,
  `unit`, `kind`).

### Reading history, at a pace the server can carry

Only **bound** points are read. The reader (`plenum/haystack_reader.py`)
is one thread a source in the web app, with the same single-reader lock
across processes as the MQTT listener (`plenum haystack run` is the same
reader as a command; `PLENUM_HAYSTACK=off` keeps the web app from
reading).

- **One request at a time** to a server, never two.
- **One point and at most one day** a request. A point that is behind
  catches up a day a request, round after round, until it is current.
- **A pause between requests** (`pause_ms`, default 250). An answer that
  takes more than three seconds, or a failed one, doubles the pause, to
  30 seconds at most; quick answers halve it back. The pause in use is
  shown.
- **A round over the bound points every `every_s`** (default 900: history
  kept every 15 minutes gains one row a round). While any point is behind
  the next round follows at once.
- **Five requests unanswered in a row** end the round; the reader signs
  in again after a minute. One point the server refuses does not stop the
  others: its error is kept beside it (`haystack_cursor.last_error`).
- **How far a point has been asked** is `haystack_cursor.asked_through`.
  It moves to the last sample's time, or past a day that held nothing
  once that day is more than a day old. A recent empty answer does not
  move it: history that reaches the server late (a supervisor that
  collects from its controllers on a schedule) is still found.
- **A newly bound point starts** as far back as point data is kept in
  Postgres (`publish.sample_days`, 90 unless changed) and catches up from
  there. Older history is a backfill, which is not in this release.
- A server that refuses a range given as two times is asked by whole days
  instead.

### Its state

`haystack_status` carries: signed in or not and as what, the server's own
name and version, when the last round ended and how long it took, how
many points it read and how many are still behind, requests sent and
failed, the pause in use, and the last error. A group of a Haystack
source has failed when the reader is not running or is not signed in.
It is not judged by its newest sample: how many points are behind is
shown on the source's row.

`plenum haystack check CODE` (the **Test** button, the tool
`check_haystack_source`) tries a source before anything is bound: it
signs in, reads `about`, three points and a day of one point's history,
and reports each step. It writes nothing, here or there.

### Not in 0.34.0

- **Backfill** of history older than what Postgres keeps, to the landing
  table of the history import.
- **"This moved"**: proposing the rebind when a point's path changed on
  the server.
- **Live values** of points the server keeps no history for.
- **Writing** anything to a server, in any release.

## Finding the owner and the points (0.25.1)

Tried on a real building, the form for a new virtual point was slow in
two places: **Belongs to** was one drop-down of every equipment, loop and
space in the building, and **Add a point** was the browser's own
suggestion list of every point, matched on "owner: name" alone. Neither
could be searched by kind, and meters were missing from the first unless
one was marked virtual with a total to suggest.

Both are now one component (`ui/src/FindPicker.tsx`): a box that filters
a list already in the page as it is typed. Every word typed must be
somewhere in the row (its name, its kind, and for a point its owner, class,
unit and device name), so "ahu 3 supply" finds what it says. Buttons above
the list narrow it by kind, and say how many of each match.

- **Belongs to** lists equipment, meters, loops and systems, and spaces.
  Meters come from Utilities (`/api/utilities`), every one of them.
- **Add a point** opens on the owner's own points, because a formula most
  often reads those, and they are written by name alone. **Whole building**
  widens it; with no point of its own, the owner gets the whole building at
  once. A row says the owner, the unit, and *held* or *not published*: a
  point that is not going to the store gives the formula nothing to read.
  The list stays open after a choice. The point goes where the cursor was
  in the formula when the box was entered.
- **Templates** read points by class or name on each equipment, so their
  box lists those (`ops.virtual_template.template_points`,
  `GET /api/virtual-templates/points`): each class and each name the
  equipment of the kind have, with how many of them have exactly one. A
  class comes before a name, since a name can differ between equipment.

Nothing stored changes: a formula is the same text it was, and the server
checks it as before. At most 150 rows are drawn at once; past that the
list says how many more there are and asks for a few letters.

## Meters that share a name, and the meter on the form (0.42.0)

Feedback from building virtual meters at a central plant: several meters
in different buildings were called the same thing, all under one meter.

- **Telling owners apart.** In Belongs to, each meter shows its building
  and meter ID; in Add a point, an owner whose name is shared shows its
  building and meter ID; in the list, the same under the owner. Typing a
  meter ID or another name finds the meter.
- **A shared name is never guessed.** `[Owner: Point]` reads the owner by
  its name, its meter ID, another name it goes by (`alt_name`), or
  `Name (Building)`. When more than one owner matches and has that point,
  the formula is refused with the owners listed (building, meter ID).
  Before, the one in the virtual point's own building was taken silently.
  A formula is saved by point id as before; when it is shown again, an
  owner whose name is shared is written by its meter ID, else as
  `Name (Building)`, else the point by its id. Suggested totals and Add a
  point write it the same way (`GET /api/virtual-points/ref`). Under the
  formula, the points read are said the same way.
- **The meter around the form.** When Belongs to is a meter, the form shows
  the meter above it and the meters under it, with building, meter ID,
  what each measures and its points (`GET /api/virtual-points/meter`, MCP
  `virtual_meter`). **Add the submeters' usage points** writes the sum of
  each submeter's one point of the class chosen in What it is (or the one
  class every submeter with points has); a submeter without such a point
  is named. For a meter marked virtual, the form points to Suggested
  totals or says why there is none (no meters under it, a meter under it
  with no points, no class in common).
- **Synced inputs.** A point from a sync source has no sampling interval in
  Plenum, so the default step used to be five minutes. The default now
  follows the median gap of its latest 50 samples, rounded up to a step
  the page offers. The check says each synced input's spacing and the
  suggested step. Recent enough stays three steps counted from the step's
  time. Late samples were already worked out again when they arrive
  (0.22.2); the Help page now says so on the form's topic.
- **What a formula can use** is listed under the formula with examples, and
  a formula the parser refuses says the same list.
