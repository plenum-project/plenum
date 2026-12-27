# Data quality

Designed 2026-12-04. `decisions.md` (2026-12-04, "Data quality") records
the calls and what each replaced.

Built in 0.20.0: find and show (the five checks, findings, the Data quality
page, device health). 0.20.1 and 0.20.2 put right what the first
building's real samples showed. 0.20.3: deciding what happens to a finding
(fix at the source, exclude, not a problem), the sensitivity rules, and a
counter that rolls over. 0.20.5: fills and exclusions written to the
store, with undo (0.20.4 was the page menu). 0.20.6: the formula
language, saved custom checks and the one-time look. Not built: typical
day, fill from a file.

The model says what a building is; point data says what its devices
reported. This is the part that asks whether what was reported is a
faithful record, shows a person where it is not, and lets them decide what
to do about it. It decides for them only where the owner has said it
may: see Automatic cleaning.

## The line it holds

Data quality asks one question of a sample: **is this a faithful record of
what happened?** A sample that is missing, frozen, impossible, a one-sample
jump, or a counter running backwards is not.

Whether the equipment behaved well (a valve hunting, a sensor drifting
against its neighbour, a setpoint not met) is fault detection. It reads the
same data and is not this. A page that mixes the two fills with findings
nobody acts on.

## Where it works

**In the data foundation, directly.** Plenum queries the store for the
checks, for the graph and for its own screens past the Postgres window.
This settles the question `publish.md` left open (how Plenum reads both
stores) and replaces the 2026-10-30 role of Postgres as a cleaning buffer.

- The store is the only place with a point's whole history. Postgres keeps
  a window (90 days by default).
- Samples reach the store within minutes of being read, before anyone could
  review them. Cleaning before the send would mean holding data back until
  a person looked, or cleaning only the window.
- A fix made in the store is seen by every reader without asking Plenum.
- Nothing more for an owner to install. `pg_clickhouse` was the other way.

What stays in Postgres: the model, the rules (sensitivity, custom checks),
and the record of every finding and every fix. Postgres is still where
things are decided; the store is where samples live.

The cost: a finding is at most one send behind live (a few minutes). That
is right for data quality. "This device stopped answering just now" is the
device's status on Data sources, which reads the node.

**A run, many buildings (0.45.2).** The checks run after each send, over
every streaming building. What every building needs from the model (each
point's published setup, the owner's rules, the look-back setting, the
longest custom check) is read once a run, not once a building: read for
each, the whole model's setups made the run cost about the same for every
building however few its points, so an install of many small buildings
(utility sites with a handful of synced points) spent most of a run there.
A building with nothing new since it was last checked asks nothing of the
store. Each building with new samples still asks the store six questions
of its own; putting every building into the same questions is not done.

When one building's send fails, the checks (and the virtual points) still
run for the others: the run checks what reached the store, and the failed
building has nothing new. They are left out only when nothing could be sent
(the store did not answer) or another send is at work.

**A run at scale (0.45.3).** Seen on an install whose checks had stopped
for 22 hours: the first run took one building's 22 hours as one window,
held one transaction for over half an hour writing its findings one
statement at a time, and the five-minute send behind it in the same timer
job fell 35 minutes behind. Now:

- A window's findings are written together, a statement for all its new
  ones and one for all its changed ones, not one a finding. What is kept
  is the same.
- A building that is behind is checked in pieces of six hours (`_PIECE`),
  the newest last. Each piece commits and moves the building's
  `checked_through`, so a run that stops loses one piece at most and the
  progress shows on the page. A piece reads the hours before it too, as a
  day did, for the longest check, so the pieces find what one window would
  have. An older range asked for by a person (`check_range`) is still read
  a day at a time.
- The run's time is looked at between a building's pieces, not only
  between buildings: when a building's share is spent, it stops after the
  piece it is on and the next run goes on. Once the run's whole time is
  spent no other building is started; the buildings checked longest ago go
  first in every run, so the one left out goes first next time.
- A run that ended on its time is recorded as a run that worked, with how
  many buildings are left (Diagnostics: *worked, more to do*), so a long
  catch-up does not read as checks that have stopped.
- `plenum publish stream` gives the virtual points and the checks only
  what is left of its whole time (`--total-seconds`, 270 by default, under
  the timer's five minutes), each at most `--quality-seconds` and never
  less than ten seconds. The send goes first and has its own `--seconds`.

## What Plenum looks for

Five checks. Each runs on a point's finished values, as they are in
`point_data`.

| Check | What it finds | What it needs to know |
|---|---|---|
| **Missing** | A sample that should be there is not | The point's `sample_interval_s`, or `heartbeat_s` for a point kept on change. So a sampling rule changes what "missing" means, by design |
| **Flatline** | A sensor reading exactly the same value for too long | Sensors only: a setpoint, a command or a status that does not change is not a finding. How long is by class |
| **Out of range** | A value its class cannot have | Limits by Brick class and unit, shipped as defaults |
| **Spike** | One or two samples that jump and come straight back | How big a jump, by class |
| **Counter fault** | A running total (energy, volume) that goes backwards or leaps | Which points are counters: the point's Totalized mark, or by class and source where nobody set it |

- **When they run.** After each run of the sender (`plenum publish
  stream`), on the samples that run added. Heavy scans are queries in the
  store, not rows pulled into Plenum.
- **How far back Plenum looks by itself: 30 days, once.** The first time a
  building is checked (its point data starts streaming, or the release is
  installed), Plenum looks back 30 days and no further; the number is a
  setting. A pass over everything the store holds was the first design and
  was dropped: it would fill the page on the first day with what can no
  longer be fixed at the source, and an owner who copied years in from
  another system would get thousands of findings nobody asked for.
- **Anything older is checked when a person asks**, for a building or one
  point and a range of dates: on the page, by asking the agent, or
  `plenum quality check`. What that finds is listed with everything else.
- **A finding** is a check, a point, a time range and a state. It is one
  row for the range, not one a sample.
- **Findings are grouped by device.** Most missing data is a device or a
  network, not a point. A controller that drops for two minutes is one
  line ("168 points missing, 6:27 to 6:29"), not 168.

As built in 0.20.0 (`ops/quality.py`; the defaults are in its `DEFAULTS`):

- **Missing** is a gap of three intervals or more, the same three a
  device's "sampling" status uses. One missed read is not a finding; it
  still counts against delivery. A point kept on change is due once a
  heartbeat.
- **Flatline** is 24 hours of exactly the same value, for temperature,
  humidity and CO2 sensors; and for pressure, flow and power sensors unless
  the value is zero (off). Not for a counter, and not for a point kept on
  change, which has no two equal samples to compare.
- **Out of range** has limits for temperature (°F, °C, K), humidity, CO2
  and position and speed in percent, and takes a number point's sample
  that is not a number. A class or unit with no limit is not checked.
- **Spike** is a jump of more than a set size, there and back, in one or
  two samples: temperature, humidity, CO2.
- **Counter fault** is a step back, or a leap: one step that stands
  alone, more than 100 times the steps either side of it and 10 times the
  point's own busiest steps in the window. Energy and usage sensors.
  (0.20.0 called any step over 100 times the usual one a leap, and the
  first building's heat pump meter, idle most of the day, was flagged
  every time the heat pump ran. Fixed in 0.20.1.)
- **A value next to zero is the device's zero** (0.20.2): under 1e-30
  either side of zero, the checks read it as 0. Equipment that is off
  sends a negative zero, or the smallest bits a float has (3.5e-44), where
  another device sends 0. 0.20.1 took this for a wrongly typed point and
  made it a finding; the first building's drives and boiler meters, all
  off and all set up correctly, showed it is not. The stored sample stays
  what the device sent.
- **A counter that rolls over is not a finding** (0.20.3). A drive that
  counts to 1,000 reads 999.9 and then 0: the device's counter starting
  again, and a faithful record. A step back is a rollover when the counter
  was close under a place counters roll over at (a power of ten, or the end
  of a 16, 31 or 32 bit register, as it is or scaled by a power of ten) and
  came back close above zero. Close is a few of the counter's own busiest
  steps, a thousandth of the place for one that barely moves, and never
  more than a twentieth of it. Anything else that steps back is still a
  fault. Where a point rolls over is kept (`quality_point.rolls_over_at`)
  and said under its graph; counter spread (fills) will need it.
- **A point that keeps going out of range is one finding** (0.20.2): bad
  again within 30 minutes is the same finding, and it is still going on
  while the point was bad in the last 30 minutes.
- **Devices that went quiet together are one outage** (0.20.1): three or
  more devices of one node whose samples stopped and came back within five
  minutes of each other are listed once, with the devices under it. The
  findings are still kept a point; it is the listing that folds them.
- **Utility and mechanical** (0.20.1): a finding on a meter's point is
  utility, on anything else's mechanical. Utility is listed first, each
  with its count, and either can be listed alone. Device health stays a
  device's.
- **Findings going on now are listed first**, and a list that was cut says
  how many of how many it shows (0.20.1).
- A finding still going on has no end. It ends when the data comes back
  good. A missing finding whose samples arrive late (a node catching up)
  is taken away: it was never true.
- A run reads the new samples and the 25 hours before them, which is what
  the longest check needs, and merges what it finds with what is kept.
- **Findings are in Postgres only.** The store's `finding` table comes
  with the release that first writes a mark in the store.

### Sensitivity

The same shape as sampling rules (`publish.md`, What is kept), so there is
one thing to learn:

- Every check ships with **defaults** by kind of value and Brick class.
- A difference is a **rule** on a group: a kind of value, a Brick class
  with its subclasses, or one point. The most specific decides.
- A rule is a sentence said to the agent ("flag supply air temperature
  flatlines after 30 minutes"), or the same sentence filled in on the
  page's Rules tab (0.32.2). Rules are listed on that tab.
- A check has one or two settings (how long, how big), not a form of them.

As built in 0.20.3 (`ops/quality_rules.py`, table `quality_rule`):

- A rule is for **one check** and one group: a kind of value, a Brick
  class with its subclasses (in one unit, or whatever the unit), or one
  point. For a point the order is its own rule, the nearest class above it
  (in the point's unit before whatever the unit), its kind of value, the
  default.
- **What a rule does not say stays** as the less specific had it: "above
  600 °F" keeps the default "below -60".
- The settings: missing has `intervals` (how many missed in a row; 3);
  flatline has `hours` (up to 168) and `zero_ok`; range has `low` and
  `high`; spike has `size`; counter has none, and a counter rule checks the
  group's points as running totals. Any check can be turned `off` for a group.
- **Which points are counters comes from the point (0.49.1).** It is its
  Totalized mark, the one the data foundation publishes. Where nobody set
  one, a number point of an energy or usage class is a counter when Plenum
  reads it from a device. When another system sends it, or Plenum works it
  out, it is undecided, and it is not checked as a counter. Until 0.49.1
  it was the class alone, so a synced energy point was one too. A counter
  rule still turns the check off for its group. A rule that turns it on
  leaves out a point marked as not a running total, and is not published:
  to tell readers, mark the points. The fills ask the same question, so
  spread is offered on the points that are checked as counters.
- Set with `set_data_quality_rule` (the agent, MCP) or `plenum quality
  rule`; the dry run says how many points in the store the group has.
  Since 0.32.2 also set, changed and removed on the page's Rules tab,
  where they are listed with the defaults (before, read-only in Settings).
- **A rule is used from the next run, on new samples.** A finding going on
  that the rule no longer makes one ends there. What was found before is
  not judged again: the record of what was found under the rules of the
  time stays.
- A flatline rule longer than a day makes each run read that much further
  back (the run must see the whole flat stretch), which is why it stops at
  a week.
- Device health's window and thresholds are still fixed (7 days, 99 and
  95 %).

### What Plenum misses

- **A one-time look.** A person asks the agent ("every flow sensor that
  read zero while its fan ran last week") and it searches the store.
  Nothing is saved.
- **A saved custom check.** A look worth keeping becomes a named check: a
  written condition over a group of points, which runs with the five and
  files findings the same way. The condition is written in the formula
  language of `plan.md` (road to version 1, step 6: formulas, not
  programs). It is the same language generated points use, built once.

As built in 0.20.6 (`plenum/formula.py`, `ops/quality_checks.py`; table
`quality_check`):

- **The formula language** is arithmetic and comparisons and nothing
  else. It can name `value` (this sample; a bool is 1 or 0), `previous`
  (the sample before), `change`, `seconds` (since the sample before), `on`
  and `off`, and in square brackets another point of the same equipment,
  meter or room: `value = 0 and [Supply Fan Run Status] = on`. Also
  `+ - * /`, `( )`, `= != < <= > >=`, `and`, `or`, `not`, `abs`, `min`,
  `max`. No assignment, no loop, no text, no dates, no way to name a table.
- **Nothing a person typed reaches the store as text.** A formula is
  parsed into a tree, checked (a condition must come out true or false),
  and written out again as an expression from the tree: names become
  columns Plenum chose, numbers are written from their parsed value, a
  `[name]` is looked up in the model. Plenum keeps the formula as it
  writes it back, so there is one spelling for one meaning.
- **A `[name]`** is a point of the same owner, by its name first and then
  by its Brick class with the classes under it. It is read as it was at
  that moment: its last sample at or before, looking back a day. A point
  whose equipment has no such point, or more than one, is not checked, and
  setting a check says how many are. At most three names in a formula.
- **A saved check** is a name, a group (a sensitivity rule's: a kind of
  value, a Brick class with its subclasses, or one point; a unit narrows
  it), a condition, and optionally how long the condition must hold,
  sample after sample (up to a week). It runs on every building with the
  five, on number and on/off points, and skips samples a person corrected.
- **What it finds is a finding** of kind `custom`, with the check's name:
  listed, grouped, decided, filled and undone like any other, and counted
  in device health. A point that keeps meeting the condition is one
  finding, as for out of range. Two checks may find the same range; each
  finding is its check's own.
- **Used from the next run, on new samples**, as a sensitivity rule is. A
  check changed, turned off or removed stops finding; what it found stays,
  with its name, and a finding of it still going on ends there.
- **The one-time look** (`look_for_data_quality`, `plenum quality look`)
  runs the same condition over a range of at most 31 days and lists where
  it held. Nothing is saved and no finding is made. It is also how a
  condition is tried before it is saved.
- **Set by asking the agent** (`set_data_quality_check`,
  `remove_data_quality_check`, `data_quality_checks`) or `plenum quality
  custom` and `plenum quality checks`; listed on the page's Rules tab with
  the rules, where one can be removed (0.32.2; before, read-only in
  Settings), and written, tried and changed (0.35.0, below).
- **Not built**: a point of other equipment (the fan upstream of a box);
  "do not raise it again" for one point of a custom check, which is done
  by changing its group or condition.

As built in 0.35.0:

- **The time of day and the day of the week.** `hour` is the sample's
  time of day, 0 up to 24 (half past seven is 7.5); `weekday` is 1 for
  Monday to 7 for Sunday, and `monday` to `sunday` are those numbers.
  Plenum keeps no time zone for a building, so the check says where they
  are read: `quality_check.time_zone`, an IANA name, asked for only when
  a condition names either. One check has one zone; an owner with
  buildings in two writes it twice, for two groups.
- **An average over time.** `average(n)` is the point's average over the
  n minutes up to the sample, n up to a day, at most two in a condition.
  A run reads n minutes further back than it checks, so the first sample
  it looks at has its whole average behind it.
- **Written on the page** (Rules tab, **Write a formula**;
  `POST /api/quality/checks`, `POST /api/quality/checks/look`,
  `GET /api/quality/checks/names`). The form is the dry run: the
  condition is checked as it is typed, what is wrong is a sentence, and
  what reads is written back as Plenum understood it with how many points
  it would check. **Insert a point** offers the names and Brick classes
  found on the same equipment as the group's points, each with how many
  of the group's points have exactly one. **Try it** is the one-time look
  over the chosen building's last 31 days. A box hands a rule said in
  words to the docked agent, which writes and tries it; the form does not
  need an agent.
- **Who writes one.** A formula is for someone who knows the building's
  controls, not for everyone, and the sentence form (Add a rule) stays
  the first thing offered. Running an owner's own program inside Plenum
  was weighed and not built: see `decisions.md`, 2026-12-14.
- The line of this page still holds: a check is for a reading that is not
  a faithful record. Whether equipment behaves well is fault detection,
  and the same language could be used to write it, which is the owner's
  to keep apart.

### Checks that learn

Built in 0.37.0 (`plenum.ops.quality_learn`). A written check needs its
owner to say what is wrong. A reading can be inside every limit and still
not be what this point reads. Three checks take what is usual from the
point's own history:

| `method` | On the page | What it flags | Compared with | History it needs |
|---|---|---|---|---|
| `unusual` | readings far from what the point has read lately | an hour outside the middle half of the comparison, by k of its width | the same hour of the day, and the hour either side, in the two weeks before (0.46.0; widened to three hours either side when those are fewer than 15) | 72 hours, and 15 at that time of day |
| `pattern` | readings that are wrong for the time of the week | an hour more than k spreads from the middle of the comparison | the same hour of the week, and the hour either side, in the four weeks before | 6 such hours (two weeks) |
| `shift` | a point that moved to a new level and stayed | a day and the day before, both more than k spreads the same side of the middle | the fourteen days before those two | 7 days |

- **The same hours of the day (0.46.0).** `unusual` compared an hour
  with every hour of the two weeks before, so a daily routine (rooms
  warming from 7 to 10 every morning) was flagged every day where the
  rest of the day is cooler. It now compares with the same hour of the
  day and the hour either side, over the same two weeks (up to 42 hours);
  where those are fewer than 15 (a point that reports only some hours,
  or has a hole), three hours either side; with fewer still the hour is
  left alone. Hours are UTC, and the hour either side takes up a change
  of clocks. It is still worked out in the one query a check and a
  building.
- **How.** A point's good samples (`quality IS NULL`) are put into hours
  (UTC days for `shift`), each by its median, so one odd sample is
  nothing. A spread is the interquartile range of what is compared with.
  `pattern` compares with a dozen hours at most, so its spread is twice
  the median distance from their median: one bad afternoon among them
  does not hide the same thing a week later.
  `pattern` never takes a spread smaller than a tenth of the point's
  spread over the four weeks, so a fan that reads exactly zero every
  night is still caught the night it runs. k is the `level`: `low`,
  `normal`, `high` are 5, 3, 2 for `unusual`; 6, 4, 2.5 for `pattern`;
  4, 3, 2 for `shift`. Everything is medians and quartiles the store
  works out in one query for a check and a building; no model is trained
  and nothing is kept between runs.
- **A spread has a floor (0.38.0).** On the first real building,
  `unusual` at `normal` flagged 185 stretches on 72 of 217 room sensors:
  rooms held within a fifth of a degree, reading half a degree higher.
  The middle half of such a point is so narrow that a move nobody would
  look at is many spreads away. A spread is now never less than 15% of
  the whole swing of what is compared with (its 1st to 99th percentile;
  for `shift`, lowest to highest day), nor half a percent of the usual
  value (a third of a degree at 66). `pattern` keeps its tenth of the
  four weeks' spread and gains the second floor.
- **The least that matters (0.38.0).** A check may carry `least`
  (`quality_check.least`, migration 0082): an hour (a day) must also be
  that far outside the usual band, in the point's own unit. From 0.46.0
  it is measured from the band's nearest edge, the band a finding shows
  ("where 60 to 78 is usual"); 0.38.0 measured it from the band's middle,
  so a reading a hair outside the band was flagged with `least` 2.
  It is the owner's number where Plenum's floor is not theirs: `--least`
  in the shell, `least` on the tools and routes, "and only when it
  is outside the usual range by at least" on the page. A class whose points are
  in several units should be narrowed to one unit first.
- **A learned check is a saved check.** A row of `quality_check` with a
  `method` and a `level` and an empty condition (migration 0081). It is
  listed, changed, turned off and removed with the written ones, and
  what it finds is a finding of kind `custom` with `method`, `usual_low`
  and `usual_high` in its detail: "read 95 °F where 60 to 78 is usual,
  over 3 h". It is cleaned as any finding is.
- **None when installed.** An owner adds one for a kind of point, after
  trying it (`look`, the page's **Try it on the last 31 days**).
- **A Brick class or one point, not a kind of value.** Each look reads
  the group's history of two to four weeks. For every number in a
  building, every hour, that is more than it is worth.
- **Numbers that are not counters.** A counter is never where it was.
- **When it looks.** When an hour (a day) has ended since the last run:
  findings are up to an hour (a day) behind the samples, and always have
  an end. An hour just inside between two flagged hours is part of the
  same finding. `minutes` is how long it must last, in whole hours (two
  when not said); `shift` takes none.
- **What is usual moves.** The comparison slides with the point, so what
  stays wrong for weeks becomes usual and the finding ends. That is
  wanted for a setpoint somebody changed on purpose, and is the limit of
  the method for a sensor that failed slowly.
- **Limits.** Hours and days are UTC: the same time of the week is an
  hour off for four weeks after a clock change, which the hour either
  side mostly takes up. Weather moves outside air, and what follows it,
  to a new level for days: `shift` on those finds the weather. A point
  whose comparison has no spread at all (a setpoint that never moved) is
  not checked by `unusual` or `shift`.
- Routes, tools and the shell are the written check's, with `method` and
  `level` in place of a condition: `POST /api/quality/checks`,
  `POST /api/quality/checks/look`; `set_data_quality_check`,
  `look_for_data_quality`; `plenum quality custom NAME GROUP --learn
  unusual --level normal`, `plenum quality look BUILDING GROUP '' START
  END --learn pattern`.

### Equipment out of service

An equipment a person took out of service (0.45.0, `set_service`) is not
looked at: its points leave every run from then on (the points a run
reads are joined to the equipment's status), and its findings, open or
not, leave the to-do list and the count of what waits for a person
(`findings(shown='todo'|'open')`, `waiting`). `shown='all'` still lists
them, so what was found before stays readable. Put back in service, its
points are looked at again from the next run. The points are not removed
from `point_stream`: their history stays where it was.

## What happens to a finding

**A person chooses.** As installed Plenum fixes nothing by itself, for the
reason a publish is always a person. An owner can let it apply its own
suggestion to small problems (Automatic cleaning, below). Four outcomes:

1. **Fix at the source.** The sensor, the controller or the network is at
   fault. Nothing in the store changes. The finding stays open against the
   point and its device and closes when the data comes back good.
2. **Fill.** Something downstream needs a continuous series. The range gets
   values by a method the person picks (below). Filled samples are marked
   `estimated` wherever they are read.
3. **Exclude.** The data is wrong and cannot reasonably be estimated. The
   range is marked `excluded` and carries no value, so a total or an
   analysis skips it. No value is invented.
4. **Not a problem.** The reading is real (a meter that truly sat at zero
   through a shutdown). The finding is dismissed, and the person may turn
   that into a rule so it is not raised again.

As built in 0.20.3 (`ops.quality.decide`; `quality_finding.outcome`, with
who, when and a note):

- **Fix at the source, exclude and not a problem** are recorded on the
  finding by an operator: on the page, by asking the agent
  (`decide_data_quality`), or `plenum quality decide`. Any of them can be
  taken back. A line of several points and an outage are decided together.
- **The list holds what still wants a person**: findings nobody has
  decided, and the ones to be fixed at the source that are still going on.
  A finding fixed at the source that has ended is closed. The rest are
  listed by asking for them.
- **Not a problem** takes the finding out of device health: the reading
  was real. With "do not raise it again" the check is turned off for that
  point, as a sensitivity rule on the point, so the "may turn that into a
  rule" below is the same rules as everything else.
- **Exclude was recorded in Postgres only in 0.20.3.** From 0.20.5 it is
  written to the store, the same way a fill is (below), and the ranges
  excluded before are marked by the first run of the checks after the
  upgrade. A missing finding cannot be excluded: it has no samples.
- A later run keeps what was decided: a finding seen again is the same
  row.

A finding that is open, or set to fix at the source, changes nothing a
reader sees. Hiding it without a decision would be Plenum choosing.
Exclude matters as much as fill: an honest gap is often better than a
plausible number, above all for anything that feeds billing or a savings
claim.

### Ways to fill

Each is drawn over the bad range on the graph so they can be compared
before one is committed. Plenum suggests one by the kind of point and the
length of the gap; the person chooses.

| Method | For | Release |
|---|---|---|
| **Manual** | A value the person knows (a meter read off its face) | first |
| **Hold last good value** | Setpoints, statuses, anything that changes rarely | first |
| **Straight line** between the good samples either side | Short gaps in slow-moving sensors | first |
| **Counter spread** | Running totals. The reading before and after the gap is known, so the amount used is exact and only its shape is estimated: spread evenly, or by the typical-day shape once that exists | first |
| **Typical day** | Long gaps in anything that follows a schedule: the same time of the week in the last four weeks | 0.35.0 |
| **From a similar point** | A point with a neighbour that moves with it (a second sensor on the same equipment) | 0.35.0 |
| **From a file** | A range the owner has from somewhere else (a utility export, a logger, a spreadsheet) | 0.35.0 |

Counter spread is the one to get right first. A plain average over a
counter gives a wrong total, and totals are what get billed.

As built in 0.20.5 (`ops/quality_fix.py`; table `quality_correction`):

- **The first four methods**, each worked out in one place, so what is
  drawn on the graph is exactly what is written. Number points only.
- **A finding must be over to be filled or excluded.** One still going on
  has no end: it is fixed at the source, and corrected when the data comes
  back good.
- **What is filled.** A missing finding has no rows: samples are added on
  the point's interval, between the last sample before the gap and the
  first after. Any other finding has rows: each is replaced at its own
  time. A counter fault is the step to its last sample, so the sample
  before it is good and is kept.
- **The good sample either side** is the nearest one within 30 days that
  is a number and that nobody corrected. Hold needs the one before; line
  and spread need both.
- **Counter spread through a rollover.** When the reading after is lower
  than the one before and Plenum has seen where the counter rolls over
  (0.20.3), the amount is the way up to that place plus the reading after.
  Where it has not, spread is refused and says so.
- **What Plenum suggests**: spread for a running total; hold for a point
  that is not a sensor (a setpoint, a command); a straight line for a
  sensor's range of two hours or less; nothing for a longer one, and it
  says an honest gap is often better. Manual is never suggested.
- **One correction a finding, at most 100,000 samples**, and a range that
  already has a correction is refused until that one is undone.
- **How**: on the page (**Fill…**, then the method, then the button that
  says how many samples, which asks to confirm), by asking the agent
  (`preview_data_quality_fill`, `fill_data_quality`,
  `undo_data_quality_correction`, `data_quality_corrections`), or
  `plenum quality preview | fill | undo | history`.

**Many at once (0.34.1; `fill_suggested`).** An outage is thousands of
findings that are one event, and nobody opens them one by one. An outage
line, and a line of several points, has one button for all of its points
(**Estimate the missing data** since 0.34.2; first named "Fill every point
with Plenum's suggestion"):

- **Each finding gets what Plenum suggests for it**, worked out exactly
  as for one finding. The person chooses to fill them; Plenum does not
  choose a way it would not have suggested.
- **The count comes first**: how many points, by which ways, how many
  samples, and what is left and why. Nothing is written until the second
  press.
- **Critical points are left out unless the person says to include
  them** (0.34.2; `include_critical`, a tick beside the count, off each
  time). The first real outage tried was plant equipment and meters: 142
  of its 143 points were critical, and a button that fills one point is
  no help. Critical means Plenum does not act alone; a person who has
  seen the count and ticks the box is the review. Automatic cleaning is
  unchanged: it never cleans a critical point.
- **Left for a person**: a critical point's finding (unless included), one Plenum
  has no suggestion for, one still going on, one already decided, one
  whose range another correction holds.
- **One batch.** The corrections made together carry the same
  `quality_correction.batch`. History lists them as one line, and one
  undo takes them all back; each can still be undone alone.
- **Written a few hundred points at a time.** Gaps add rows and replace
  none, so the good samples either side are read in one question a set
  and the estimated rows go in as one write a set; an undo takes a set
  out with one delete. A correction that goes over measured rows (a
  spike in the same line) is still made one at a time, because the
  measured rows are kept first. Filling a point at a time would be
  thousands of small writes to the store.
- **How**: the page; `fill_data_quality_suggested` (by the findings'
  `ids`, or by `building`, `since` and `until`, with `kind`) and
  `undo_data_quality_correction` with `batch`;
  `plenum quality fill-all BUILDING --since --until [--kind]` and
  `plenum quality undo ID --batch`.

**Three more ways (0.35.0).** The first four need only the good sample
either side of the range. These read more, and are for the gap of hours
that the four cannot fill honestly:

- **Typical day** (`typical`). For each time in the range, the point's
  value at the same time of the week in each of the last four weeks
  (read between the samples there), and the middle of them, so one odd
  week does not move it. At least two of the four weeks must have a
  value at every time, or the way is refused and says so. The result is
  then moved to meet the good sample either side, when that sample is
  within an hour of the range: the difference at one end slides to the
  difference at the other. Without that, a week that ran two degrees
  warm leaves a step at each end. It uses the same time of the week, not
  a calendar: it needs no time zone and no schedule, and is off by an
  hour for the week either side of a clock change.
- **From a similar point** (`similar`, with `other`). A straight fit of
  this point against the other over the week before the range (own = a +
  b × other, on the samples both have), then the other point's values
  through the range put through it, and moved to meet the good sample
  either side as above. Refused when the two have fewer than 20 samples
  in common or move together less closely than 0.7 (the correlation,
  shown to the person as a share). The preview lists the other number
  points of the same equipment with that share, the closest first, and
  starts with the closest; any point can be named by its id from a shell
  or a tool.
- **From a file** (`file`, with `series`). A time and a value a line.
  The values are read between the file's lines to the range's own times,
  and the file must cover the range: a time with nothing in the file
  within an hour (or two of the point's intervals) is refused, with the
  range it has to cover. A time with no zone is read in the zone given
  (`time_zone`; the page uses the browser's, the shell `--tz`) and is
  refused without one. The file's name is kept on the correction.
- **Plenum does not choose them.** `suggested` is still one of the first
  four or nothing, and automatic cleaning and the fill of a whole outage
  use only those. When there is no suggestion and a typical day can be
  worked out, the preview says `hint` = `typical`: the page starts on it,
  marked "Try this first", and the person decides by the graph. A
  running total is offered none of the three: its total is known.
- **Kept with the correction**: `quality_correction.other_point` and
  `source` (migration 0079), shown in History. Undo needs neither.
- **How**: the page; `preview_data_quality_fill` and `fill_data_quality`
  with `similar`, `other`, `series`, `time_zone`, `source`;
  `plenum quality preview ID [--similar] [--other ID] [--file F --tz Z]`
  and `plenum quality fill ID typical|similar|file`.
- **Not built**: any of the three for many findings at once.

No method names another product. An owner moving off an existing historian
uses the history copy (`publish.md`, Moving off an existing historian),
which is a migration, not a way to fill.

## What a reader of the store gets

**The measured value is never lost, and a reader still reads one table.**

The 2026-12-03 call stands: the flag is in place in `point_data`, and there
is no second, cleaned table for a reader to choose between. A view over
the samples and a table of fixes was considered for this design and turned
down for the same reason, and because joining every read to time ranges is
slow on billions of rows.

- **A committed fill or exclusion is written into `point_data`**, with the
  row's `quality` set to `estimated` or `excluded`. An excluded row has no
  value, so a reader who ignores `quality` sees a gap, not a wrong number.
- **Before a row is changed, the measured row is copied to
  `point_data_measured`** (same columns). That table only ever holds the
  rows a fix replaced, so it is small, and it is never deleted from. A
  reader who wants what the device reported, whatever was done since, reads
  it there.
- **`correction`** has one row per committed fix: the point, the range, the
  outcome and method, who and when, and when it was undone if it was.
- **`finding`** has one row per finding with its state, so a reader can see
  what is open against a point without asking Plenum.
- **Undo** puts the measured rows back, takes out the rows a fill added,
  and marks the correction undone. The record of it stays.

`quality` is set only on a row that is not a plain measured sample.
Writing a mark on every assessed row would rewrite the table once per
check for nothing. So: **`point` gains `checked_through`**, the time up to
which a point's samples have been through the checks. A row at or before
it with no `quality` was assessed and nothing was done to it; a row after
it has not been looked at. This replaces "null means not assessed" in
`publish.md`, to be changed there when it is built.

`finding` and `correction` flow like point data, not like a model area:
they are written when they happen, for a building that is streaming. A
correction is already a person's decision; a finding changes no value.

As built in 0.20.5:

- **A correction is three steps**, each safe to do again: copy the
  measured rows to `point_data_measured`; delete them from `point_data`
  (a lightweight delete, waited for); add the new rows. `point_data` is
  read with a plain select, with no `FINAL`, so a correction has to leave
  exactly one row a sample: writing a newer version of the row and leaving
  the store to merge it would show a reader both for a while.
- **The record is written first** (`quality_correction`, state
  `writing`), then the store, then the record is marked `done` and the
  finding decided. A correction that was interrupted is left `writing` or
  `failed` and is listed so in the history; undoing it puts the measured
  rows back whichever step it reached.
- **An estimated row** has `quality` = `estimated`, `source` =
  `generated`, and no status flags. **An excluded row** keeps its time,
  flags and `source`, has no value, and `quality` = `excluded`.
- **The checks do not look at a corrected row.** A held value is not a
  flatline and a row with no value is not "not a number". The missing
  check counts it: a filled gap has its samples. Delivery in device health
  does not count an estimated row: it was not delivered.
- **A corrected finding is settled**: a later run neither finds it again,
  joins it to another, nor takes it away.
- **Not built yet**: the `correction` and `finding` tables in the store,
  and `point.checked_through`. The record of every correction is in
  Postgres and on the page. A reader of the store has `quality` on the row
  and the measured value in `point_data_measured`.
- **The store's design is version 9.** `point_data_measured` is made the
  first time a correction is written. Nothing needs publishing again.

The raw value a device sent, before scaling and decoding, is still only in
Postgres for the window, as before. "Measured" here is the finished value
that was sent to the store.

## Device health

One engine, two views: the Data quality page works single findings; health
rolls the same findings up by device.

**Two measured numbers, and a colour that follows from them.** A rating
nobody can explain is one nobody trusts, and an owner checking an
integrator's work needs to see why a device is red.

- **Delivery**: of the samples the device's points should have sent, the
  percentage that arrived. Counted a day at a time as the runs go
  (`quality_point_day`), from each point's first sample, not from the
  findings: one missed read counts here though it is no finding. A point
  kept on change is counted one a two heartbeats.
- **Data**: of the samples that arrived, the percentage with no finding
  against them.

They are kept apart because they mean different things and are fixed by
different people: a device can answer every poll and send nonsense.

- The colour takes the worse of the two over the last 7 days: green at 99%
  and up, yellow from 95%, red below. The window and the thresholds are
  settings, like the checks'.
- Shown as "Delivery 99.8% · Data 91.2%" beside the colour, on each device
  in Data sources and as the heading of each device's group on the Data
  quality page. Opening it lists the device's findings.
- A roll-up by building comes later.

## Automatic cleaning

Built in 0.33.0. **Off when installed.** An owner who has watched the
page for a while sees the same thing every day: a short gap, Plenum's
suggestion, Commit. Automatic cleaning is that press, made by Plenum,
for the cases where nobody would have chosen otherwise.

It is a rule, not a judgment. There is no model inside Plenum and nothing
is learned. Plenum applies **the suggestion it already makes** (the one
the page shows as chosen), and only when every line below holds. What it
does is recorded as decided by "Plenum, by rule", with the settings it
was working to, and has the same Undo as a person's fix.

### Critical points

Some points an owner cannot afford to have wrong. A critical point is
**never cleaned by Plenum by itself**, and what is found on it is listed
first.

- Critical is said by **the kind of point and what it is on**: a class of
  point (with every class under it), a kind of equipment or meter (with
  every kind under it), or both. "Supply Air Temperature Sensor on any
  AHU". One point can also be marked by itself, or marked not critical
  against a line that covers it; the most specific line wins.
- Plenum comes with a list (table `quality_critical`, `origin =
  'plenum'`):
  - every point on a meter;
  - water temperature and water flow sensors, on anything;
  - power sensors on a chiller, a boiler, a cooling tower or a pump;
  - supply air temperature and supply air static pressure sensors on an
    air handler.
- The owner adds, removes and changes lines; one of Plenum's can be
  removed like any other.
- A point with **no class** is not critical, and is not cleaned either:
  Plenum cannot say what it is.

### What has to hold

- Automatic cleaning is on, and so is the switch for this kind of problem.
  One switch each for **missing data, spikes, out of range and counter
  faults**. A stuck value has none: a sensor that is stuck needs repair,
  and Plenum has no suggestion for it.
- The finding is **over**. Something still going on has no end to fill to.
- The point is a number point in the store, has a class, and is not
  critical.
- The point is **established**: it has had data for long enough with the
  same setup. As installed, 30 days. The clock (table `quality_trust`)
  starts at the point's first sample and **starts again when its binding,
  unit or adjustment changes**, because the history before that describes
  a different thing.
- The finding is **short**. As installed: 15 minutes for a point
  established 30 to 90 days, one hour after 90 days. Time alone widens
  the limit. Two hours is the most that can be set, because that is as
  far as Plenum's own suggestion for a sensor goes.
- Plenum has a suggestion (a spread for a running total, a hold for a
  setpoint or command, a straight line for a short stretch of a sensor).
- The point has had fewer automatic fixes today than the daily limit (as
  installed, 3). A point that keeps needing a fix has something wrong
  with it, and the fourth finding is left for a person to see.
- Nobody undid Plenum's fix of this finding before. **An undo is a no**:
  Plenum does not clean that finding again.

Every number, each switch and the critical list are the owner's to
change (table `quality_auto`, one row). Each change is in Activity.

### How it runs

- In the same run as the checks, after them: what was just found and is
  already over can be cleaned in the same pass, so it need never be seen
  as waiting. At most 200 a run for a building.
- Before the switches are saved, Plenum says what the next check would
  clean with them and what it would leave, and why (critical, no class,
  not established, too long, daily limit, no suggestion). The count is of
  what is waiting now, not of a past period.
- **The count speaks in outages and events first, points second**
  (0.34.1), as the list does: "4 outages and 5 smaller events", then how
  many problems on how many points. The first building's count read
  "13,074 problems" and was four node outages of a few minutes each. An
  outage is devices of one node that went quiet together; an event is one
  line of the list. `would.words` is the sentence; `outages`, `events`,
  `left_outages`, `left_events`, `left_points` and `left_in` are the
  numbers.
- What Plenum cleaned is listed under **Cleaned by Plenum**, in History
  as "Plenum, by rule", and in Activity. The correction keeps the limits
  it was cleaned under (`quality_correction.auto`).
- Turning it off stops further cleaning. What was cleaned stays until it
  is undone.
- To stop it on one point, mark the point critical.

### Shell and tools

- `plenum quality critical` lists; `--group`, `--on`, `--point`,
  `--not-critical`, `--remove` change, with `--commit`.
- `plenum quality auto` shows the switches and what the next check would
  clean; `--on/--no-on`, `--missing`, `--spike`, `--range`, `--counter`,
  `--established-days`, `--long-days`, `--short-minutes`,
  `--long-minutes`, `--per-day` change them, with `--commit`.
- MCP: `data_quality_critical`, `set_data_quality_critical`,
  `data_quality_auto`, `set_data_quality_auto`. `data_quality` takes
  `outcome="auto"` and says `critical` and `by_rule` on each finding.
- Reading is for anyone signed in; changing is an operator's.

## The page

**Data quality**, its own page, one building at a time.

As first built (0.20.0 to 0.20.6) the page followed Plenum's own
bookkeeping: a list of findings behind five filters, four outcomes to
choose from, and the ways to fill behind one of them. An owner new to it
could not tell what to do. 0.32.2 lays it out the way a person cleans
data. Nothing about what is stored changed; the same operations are
behind it.

- **Three tabs**: Clean, Rules, History. The building picker is beside
  the page's name; Rules are for every building.
- **Every building at once (0.38.1).** The page needed a building before
  it showed anything, so an owner with several could not tell which one
  had a problem without opening each. With no building chosen, Clean now
  lists every building whose samples are checked with how much is waiting
  in it, the worst first (something on a critical point, then by count),
  each a click into that building; the picker says the same number after
  each name.
  - The count is `findings`' `total` with nothing asked for, computed the
    same way (the last 7 days; undecided, or to be fixed at the source and
    still going on; devices of one node that went quiet together once), so
    the number on the list is the number the building opens on.
  - One query over `quality_finding` for every building, not one a
    building; device health is not worked out for it.
  - A building not yet checked, not streaming, or whose last run failed
    says so on its line: a zero there is not a clean bill. A building that
    never streamed is not listed.
  - `GET /api/quality/buildings`; MCP `data_quality_buildings`;
    `plenum quality buildings`. Reading is for anyone signed in.
- **Clean, left: the list.** Each line is a sentence: the equipment and
  point, what happened, when. A search box, and three choices of what is
  listed: Needs attention (the default: undecided, or waiting on a repair
  and still going on), Cleaned (filled or left blank), All. The other
  filters (kind of problem, utility or mechanical, going on or over, how
  far back) and Check an older range are behind More filters. Utility
  before Mechanical, grouped by device with its health, outages on top,
  as before.
- **Clean, right: three steps and one button.** 1. Measured: the point
  with the stretch shaded. 2. Pick a way to clean it: the ways as
  buttons, the one Plenum suggests already chosen. 3. After cleaning: the
  same graph with that way applied, redrawn as each way is clicked.
  Then Commit this fix, with a sentence beside it saying what will be
  written. Leave blank (the exclusion) is one of the ways, because to the
  person it is the same choice.
- **The two outcomes that clean nothing** sit under the steps, smaller:
  Needs repair (fix at the source) and This reading is real (not a
  problem, with "and stop flagging it on this point").
- **No confirm dialog.** What will be written is said beside the button
  before it is pressed, and every fix has its Undo, on the finding and in
  History.
- **Rules tab**: "What counts as a problem". A person's rules and custom
  checks, then the rules Plenum comes with. Add a rule is a sentence to
  fill in (what to flag, on which points, the numbers), and says how many
  points it covers as it is filled in. Change and Remove on each. A rule
  for one point starts from the point, under its graph on Clean.
- **History tab**: every fill and exclusion as a table, each with Undo.
- **0.33.0** adds two sections to Rules (Critical points, What Plenum
  cleans without asking), a fourth choice of what is listed (Cleaned by
  Plenum), a Critical mark on a line, and critical points first in the
  list. See Automatic cleaning.

- **0.34.1** adds one button for every point of an outage,
  and of a line of several points (count first, then one button), a
  notice with one undo for all of it, and one line in History for what
  was filled together. See Ways to fill, Many at once.
- **0.34.2** says it in a person's words. The button was "Fill every
  point with Plenum's suggestion", which assumes the reader knows that
  Plenum picks a way for each point. It is now **Estimate the missing
  data for all N points** on an outage or a line of gaps, and **Clean
  them the way Plenum suggests** on a line of anything else, with a
  sentence under it that is always there: what is worked out, that the
  count comes first, that critical points are left, that one undo
  reverses it.

The words on the page are a person's (Needs repair, This reading is real,
Leave blank, Cleaned). The operations, the tools and the shell keep
theirs (`source`, `dismiss`, `exclude`, `fill`), and each tool's
description says which is which.

- **0.35.0** adds three ways to step 2 (**Typical day**, **From a
  similar point**, **From a file**; see Ways to fill) and, on the Rules
  tab, **Write a formula** beside Add a rule (see What Plenum misses, As
  built in 0.35.0).

- **0.37.0** adds **Learn what is usual** to the Rules tab, beside Write
  a formula (see Checks that learn).

Everything on the page is also an MCP tool, as everywhere in Plenum.

## Generated points

Generated points (virtual points: a value Plenum works out from other
points) are **their own feature, built after this one**, and live with
points, not on this page.

- They share the formula language with saved custom checks and the graph
  with this page. Both are built here first.
- They come after so they can carry the marks: a generated value worked out
  from an `estimated` input is itself `estimated`.
- Formulas, not programs, as `plan.md` already says.
- The virtual meter totals of 0.18.5 become generated points then.

## The order it is built in

Each is a release an owner can install and use before the next starts.

1. **0.20.0, find and show (built).** The five checks, findings, the page
   with its list and graph, device health. Nothing in the store's samples
   changes.
   What the checks find on a real building decides whether the defaults
   and the fill methods below are right before they are built.
2. **0.20.1, what the first building showed (built).** The counter rule
   put right, one outage for devices that
   stopped together, utility apart from mechanical, findings going on now
   first.
3. **0.20.2, the same, a second time (built).** A value next to zero is
   a zero; a point that keeps going bad is one finding.
4. **0.20.3, decide (built).** Fix at the source, exclude, not a
   problem; the sensitivity rules; a counter that rolls over is not a
   fault.
5. **0.20.5, fix (built).** The first four fill methods with the
   preview, `point_data_measured`, the record of each correction, undo;
   the mark in the store for ranges excluded since 0.20.3. (0.20.4 was the
   page menu.)
6. **0.20.6, custom checks (built)** and the formula language, with
   the one-time look.
7. **0.21.0, generated points**, with the Data integration page.
8. **0.32.2, the page laid out for cleaning (built).** Clean, Rules and
   History tabs; what was measured above what it would be after; rules
   set on the page and no longer listed in Settings.
9. **0.33.0, automatic cleaning (built).** Critical points; Plenum
   applies its own suggestion to small problems when the owner turns it
   on.

Typical day and From a file follow when asked for.

## Not settled

- A `[name]` reads the other point's last sample however old it is within
  a day. For a point kept on change that is right; for one that stopped
  sending it is a stale value, and nothing says so.
- Samples that arrive late into a gap that was filled. The measured rows
  are added beside the estimated ones, at their own times, and nothing
  says so. Whether the fill should then be undone by Plenum, or the
  finding raised again for a person.
- A fill has been run on a test host and in the checks' own store in CI,
  not yet on a real building's store. How long a lightweight delete of a
  large range takes there is not measured.
- Whether the store needs the `correction` and `finding` tables, now that
  `quality` is on the row and the measured value is beside it.
- The default limits and durations by class. To be set from what 0.20.0
  finds on the first building, not guessed. (Its first day: the counter
  rule was wrong and is fixed; delivery sat between 99.2 and 99.7 % on
  every device, close to the 99 % line for green, from short stops shared
  by the whole node.)
- Whether a row with an open finding should carry a `suspect` mark. It
  changes no value and would help a reader; it is also Plenum marking a
  row before a person decided.
- Missing samples have no row to mark. Delivery counts them from the
  expected rate; whether a reader of the store needs them as rows.
- Plenum querying the store directly has been timed on a test host only:
  a 25-hour window of 4,000 points at one minute goes through the five
  checks in about 2.5 s. Not yet measured on a real building, nor how long
  its 30-day first look takes.
- Device health reads a point's device as it is now. A point moved to
  another device takes its findings with it.
- A sampling rule changed part way through a day changes what was due
  for the whole of that day's count.
- A point kept on change: a flip and back inside one read is never seen
  (`publish.md`, What is kept), so no check can find it.
