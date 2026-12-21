# Data integration

This is where a device's points are joined to the model: put on the equipment or space they belong to, named, given a unit, and their values put right. Mechanical builds the model; this page puts data on it. Devices themselves are added and learned on Data sources.

## The screen

- **Building**, beside the page's name: the building everything below is for.
- **Bind**, **Points** and **Virtual points** (top right): the three tabs.
  - **Bind** has the model on the left, the devices on the right, and in the middle what the selected thing is, with **Bind** and **Unbind** above it.
  - **Points** is every point of the building in one table.
  - **Virtual points** is the points Plenum works out from other points.

## Bind: put a device's points on the model

A controller is not an equipment. One controller often carries the points of several equipment, so points are put on equipment one equipment at a time.

1. On the right, under **Devices**, click a device to see its points. (A sync source opens as a tree instead: see Sync sources below.) Beside each point's name is its object on the device, in the short form: AV1, BI3, MSV2 (for a Modbus point, its register: HR100). Hover it for the full identifier.
2. Click the row on the left the point goes on, click the point on the right to pick it (click more to pick several), and press **Bind** above the middle. Or drag the point onto a row on the left, or onto the middle panel when that row is selected; to drag several, pick them, then drag any of them.
3. A dialog lists each point with the name it has on the device. For each, type a few letters of what it is and choose from the list: "zone air temp" finds Zone Air Temperature Sensor. The list is Brick's point names.
4. Click **Add point**.

The left side lists what a point can go on, in four groups, with how many points each has. The find box above narrows all four. Under it, **All**, **Equipment**, **Meters**, **Loops and systems** and **Spaces** show one group or all of them, each with its count: click a group to see only it, click it again or **All** to see everything.

- **Equipment**: the building's equipment, by name.
- **Meters**: the building's meters. A meter's reading, its interval data from a utility or a sync source, goes on the meter. Meters are made and wired on Utilities.
- **Loops and systems**: a point that is no single equipment's goes on its loop or system: the duct pressure two exhaust fans hold together, a chilled water loop's differential pressure and its setpoint.
- **Spaces**: a point that measures a space itself goes on the space: building pressure, or a room sensor that belongs to no equipment. A point goes on one equipment, loop or space, never two.

Click a row on the left and two things happen.

- Its points open under it, each with the device it is read from and its name there. Click the row again to close it.
- The middle says what it is. For a meter: its type and utility, its building, its meter ID and utility account (and the other meters on that account), its Historian ID, the meter it is under and its submeters, what it measures, and whether it is the building meter or a virtual one. For an equipment: its type, where it is, what feeds it and what it feeds, its loops and its facts (a fact that is a web address, starting `https://` or `http://`, is a link that opens in a new tab). For a loop or a system: the equipment on it. For a space: what it is in. Check these before you bind, above all for a meter, where two meters can have nearly the same name. A name shown as a link selects that thing on the left. **Open on Utilities** opens the meter where its ID and account are changed.

The model is not changed here. To add an equipment, a loop or a room, use Mechanical or Spatial; to add a meter, use Utilities.

The point is named in full for what it is (Zone Air Temperature Sensor), not for what the controller calls it (ZN-T). The device's own name stays visible beside it.

- **Remembered names.** After you name ZN-T once, the dialog offers the same name the next time a device has a ZN-T. It is offered, not applied: check it. Nothing is offered for a device name you have not named before.
- **Qualifier.** An equipment cannot have two points with the same name. If it has two of the same thing, give each a qualifier: North and South, or 1 and 2. The name becomes Mixed Air Temperature Sensor North. Leave it empty otherwise.
- **New name…** If Brick has no name for the point, add your own: type the name, and choose the Brick name it is a kind of (for example Pressure Sensor). Your name is then in the list for every later point, and is exported as a subclass of the Brick name.
- **Unbind** takes a bound point off what it is on. It stays on its device and can be bound again. Click the point under its row on the left and press **Unbind** above the middle, or press **Unbind** on the point's line, at the foot of its panel, or on its row in the Points table.

**Bind** and **Unbind** above the middle can be pressed only when what they need is selected; hover one that cannot to see what to select.

- **Unbind** needs a bound point selected on the left. **Bind** cannot be pressed then.
- **Bind** needs an equipment, a meter, a loop or a space selected on the left and, on the right, one or more points picked that are not in the model yet. It opens the same naming dialog as a drop.

## A point

Click a point, under its row on Bind or in the table, to see what it has. Click the owner's name under the title to go back.

- **Change name…** changes what the point is, from the same list, and its qualifier. The point is renamed. The new name is the one offered the next time a device has a point of that device name.
- **Unit**: type a few letters and choose from the units list. A unit set here is kept when the device is learned again. **Use the device's** goes back to the unit the device reports. The unit is a label: changing it does not convert the value. A point that reads 22 in °C still reads 22 if you relabel it °F. To convert, use **Adjust value…**.
- **Value** says how the point's number is made from what the device sends: see the next section.
- **Located in**: for an equipment's point, the room its sensor is in. A VAV that feeds three rooms has its temperature sensor in one of them. The list offers the rooms the equipment feeds or is fed by (its zone's rooms, when it is on a zone), so tie the equipment to its rooms on Mechanical first. The point still belongs to the equipment; the room shows it too. Leave it empty when the place is not known or does not matter.
- **Read from** shows the data source the point comes through, by name, then the device, the point's name, object (AV1) and unit there, and its topic. For a point of a sync source the data source is the sync source, and the lines below it read Site, Name at the source and Unit at the source. These come from the device or the source and are not changed here.
- **Sampling** says whether values are arriving: *sampling* when a sample came within the last three poll intervals, *not sampling* with how long ago the last one came, *no samples yet*, *device disabled*, or *not bound*. A point of a sync source reads *synced* with how long ago its newest sample came: Plenum does not poll it, the source sends what it has, and that can run days behind. Whether the source itself is sending is on Data sources. **History from** is the oldest sample Plenum still keeps for the point, and **Last sample** is the newest value and its time.
- **Historian ID** is the point's record id in the system that holds its history. Import history puts past data on the point by it. A point bound from a sync source has it filled in; change it here if it is wrong.

## A value that reads wrong, or is in the wrong unit

Some devices do not send the number you want: a register that holds tenths, so 723 means 72.3; a temperature in °F in a building kept in °C. This is a setting of the point. It is not a second point.

Open the point and click **Adjust value…**.

- **Divide by** or **Multiply by** a number. A register of tenths is **Divide by** 10. **As the device sends it** takes the step away.
- **then add** a number. A minus sign takes it away from the value.
- **Convert from** the unit the device's value is in, **to** the unit to keep. The unit to keep becomes the point's unit. Plenum converts between units that measure the same thing: °F and °C, W and kW, cfm and L/s, psi and kPa. A pair that does not is refused, and so is a unit Plenum has no factor for (pH, dB).

The value is multiplied or divided first, then added to, then converted: the first two put the device's number right in the device's own unit.

Under the form Plenum shows the point's latest sample three ways: what the device sent, what it reads now, and what it would read. Check it there, then click **Save**. Number points only.

- What the device sent is kept as it was. **Last sample** shows the finished value, and beside it what was sent.
- If the building's point data is streaming, the point is held from the analytics store until the building's points are published again (Publish). Its samples wait in Plenum meanwhile, and none is lost.
- Samples already in the store stay as they were sent, until you correct them: see the next section.

## Samples already stored, after a value was adjusted

A meter that was a factor of ten out since it was bound is still a factor of ten out in the analytics store for all that time. Changing the adjustment puts right what is sent from then on. The earlier samples are put right only when you ask.

After you save an adjustment and publish the building's points, the point shows **Samples already stored**: each stretch of its samples, with the adjustment it was sent under.

1. Click **Correct them…**.
2. **Starting from**: leave it empty for every sample from the first, or choose a date if the value was only wrong from then.
3. Plenum counts the samples it would rewrite. Click **Correct samples**.

- Every stretch that was sent under another adjustment than the present one is rewritten to read as the point does now. A stretch that already reads right is left alone.
- What was first sent is kept in the store, in `point_data_measured`. The rewritten samples are not marked estimated: they are the measured value, read correctly.
- Each correction is listed under the stretches with who made it and when. **Undo** takes the newest one back, and the samples read again as they were sent. The record stays, marked undone.
- A correction is refused while samples in the range are filled or excluded on Data quality: undo those there first, correct, then fill again.
- Findings on Data quality are not looked at again by themselves. If a range limit was tripping only because of the wrong scale, ask for the point to be checked again there.
- One correction rewrites at most 5,000,000 samples. For more, choose a later date and correct in parts.

## Points: every point in one table

One row a point: what it is, what it belongs to, its unit, how its value is made, its device and its name there, and whether it is going to the analytics store.

- The find box, the device list and **No unit** narrow the table. **No unit** lists the number points with no unit, with how many there are. An on/off or a state point never has a unit, so it is not listed (0.45.0: it was). Nor is a point someone said has no unit, or a count whose type has none by nature (0.45.4): its Unit cell says *none*.
- An assistant asks for the same list with `points` (`missing: "unit"`), and with `compact: true` gets each point's id, name, class and unit only, which is short enough to give units to hundreds of points with `set_points`. The command line is `plenum points list BUILDING --no-unit --compact`.
- **Store** is *flowing* when the point's samples are going to the analytics store, *held* when the point changed since it was published and waits to be published again, and *not published* when its building's point data has not been started.
- Click a point's name to open it beside the table. **Unbind** at the end of a row takes the point off what it is on; it stays on its device.
- To change several at once, tick them (the box in the heading ticks every point shown). Then choose a class and click **Set class**, or choose a unit and click **Set unit**. Every ticked point is checked first: if one is refused, none is changed. **Set unit** sets a label and converts nothing. **Clear** unticks them.

## Needs attention: what wants a person, one line each

Above the table, **Needs attention** lists what wants a person on the points of the building chosen at the top of the page (or every building). Each line says what is wrong in a sentence and asks the fix, with Plenum's suggestion already chosen. One click fixes it, and **Undo** in the bar above the list takes back the last thing done. **Check again** reads the list once more.

The buttons at the top show one kind at a time, with how many there are: **All**, **Wrong type**, **Setpoint not matched** and **No unit**.

### Wrong type

A point whose type says less than its names do, or says something else. The Ontology check asks whether each type is one Brick has; it does not ask whether it says as much as the point's own names, so a reheat valve's command bound to the VAV box as a plain Valve Position Command passes, and a fault rule that must tell a heating valve from a cooling valve cannot use it. Two cases:

- *Valve Position Command on VAV-3 is a valve's point, but VAV-3 is not a valve. Put it on a Reheat Valve that is part of VAV-3?* Brick says what a valve controls on the valve itself. **Change** makes the part when VAV-3 has none of that name and puts the point on it; the point keeps its id, its binding and its history. When the names do not say which valve, the line says so and **Pick one** chooses the kind of valve.
- *Zone Air Temperature Sensor on VAV-3 is set as a Zone Air Temperature Sensor, but its name on the device (ZN-FLOW) reads like flow.* The device's name says one kind of quantity and the type another. **Pick one** chooses the type it really is, and **Change** sets it.

**Pick another** chooses a different fix than the one suggested. **Leave it** says the point is right as it is: it is not listed again.

### Setpoint not matched

A loop's pumps often hold a differential pressure at two or three remote sensors, each with its own setpoint, and Brick puts them all on the loop and stops: nothing says setpoint 1A is for sensor 1A. ASHRAE 223 says it with *has setpoint*, and Plenum keeps the same match between two points: this sensor, held to that setpoint. A setpoint is for one sensor; a sensor can have several (a zone temperature has a heating and a cooling setpoint).

A setpoint is listed when no match says which sensor it is for and more than one of its owner's sensors fits it equally well. A setpoint that one sensor fits best is not listed: that pair is clear.

- *Differential Pressure Setpoint 1A on AHU-1 is not matched to a sensor. Match it to Differential Pressure Sensor 1A?* **Match** matches it to the suggested sensor. **Pick another** chooses another of the sensors it could be for.
- A sensor is suggested when the names pair them (the same qualifier after the type, 1A and 1A). A zone's temperature setpoint is never offered a discharge or supply air temperature sensor; when its owner, or the spaces it feeds, has exactly one zone air temperature sensor, that one is suggested. This goes by the points' Brick types, not their names.
- Tick several setpoints and click **Match N ticked**, or **Match every suggested one** for every line that has a suggestion. **Undo** takes them all back.

**Matched**, at the top right, lists the matches made. **Unmatch** takes one away; both points stay. A match reaches the analytics store at the building's next publish of point data: the setpoint's row in `point` carries `setpoint_for_id` and `setpoint_for_name`, and the ASHRAE 223 export writes it as `s223:hasSetpoint`.

### No unit

*Fan Speed on AHU-1 has no unit. Set it to %?* A number point with no unit. The unit box beside the line has Plenum's suggestion in it when there is one, and **Set** sets it. A unit is a label: nothing is converted. A unit is suggested only from what the model already says: the unit the other points of the same type on the same kind of equipment carry, or else the unit the other points of the same quantity carry (a temperature, a flow), and only when nearly all of them agree. Otherwise the box is empty: choose one.

A point whose data is already going to the store is held when its unit is set, until the building's points are published again (Publish); the line says so.

Some points rightly have no unit: a heating or cooling request, a count. **It has none** says so: the point is not listed again and is not counted under **No unit**. Nothing is sent to the store for this, and the point is not held. Plenum does not ask at all for a type that is a count by the Brick ontology (an occupancy count, a cycle count) or that was added saying it has none; the list says how many such points it left out.

### Many alike

Lines that are the same case, the same point on boxes of the same kind with the same suggestion, are one line: *and 107 more like it*. **Show them** lists each with its own buttons; the buttons on the line fix them all at once: **Change all N like this**, **Match all N like this**, **Set all N like this**, **They have none**, **Leave all N like this**.

### Left as it is

**Left as it is**, at the top right, lists the points someone left as they are and those someone said have no unit. **Ask again** puts one back on the list.

An assistant reads the same list with `needs_attention`, answers "it has none" with `set_points` (`no_unit: true`), and uses `too_general`, `move_points`, `setpoints_to_link`, `link_setpoints`, `setpoint_links` and `unlink_setpoint` for the rest. The command line is `plenum points attention`, `plenum points set ID… --has-no-unit --commit`, `plenum setpoints list`, `plenum setpoints link "<setpoint>" --sensor "<sensor>" --commit` and `plenum setpoints unlink "<setpoint>" --commit`.

## Virtual points: a value worked out from other points

A virtual point is a point like any other: it has a name, a unit and an equipment, meter or space it belongs to, and its samples are in the analytics store. Its samples do not come from a device. Plenum works them out from other points by a formula you write: a total of several meters, a difference, an average.

It is not for a device value that reads wrong. That is **Adjust value…** on the point itself.

1. Click **New virtual point**.
2. **Belongs to**: the equipment, meter, loop or space it is a point of. Type a few letters of its name or its kind ("ahu 3", "chiller", "main elec") and choose. The buttons above the list narrow it to **Equipment**, **Meters**, **Loops and systems** or **Spaces**. Every meter on Utilities is under Meters. Each meter shows its building and meter ID beside it, so meters with the same name can be told apart.
   When it belongs to a meter, the form shows the meter it is under and the meters under it: each one's building, meter ID, what it measures and its points. **Add the submeters' usage points** writes the sum of the submeters' points of the kind chosen in **What it is** (or the one kind they all have) into the formula. For a meter marked virtual, the form points to **Suggested totals** and, when there is no suggestion, says why: for instance a submeter that has no points yet.
3. **What it is**: type a few letters and choose from Brick's point names. **Name** starts as that name; change it if the owner has one already.
4. **Unit**: the unit of the result. Plenum does not convert inside a formula. If you add points that are in different units, it says so and still lets you save.
5. **Formula**: name each point the value is made of in square brackets, with arithmetic between them. Use the **Add a point** box under the formula to find one. It opens on the points of what you chose in Belongs to; **Whole building** shows every point, grouped by the kind of thing that owns it. Type a point's name, its owner, what it is or its unit ("supply air temp", "kW", "AHU-3"). Each row shows the owner, the unit, and *held* or *not published* when the point is not going to the store. Choosing one puts it into the formula where the cursor was, and the list stays open for the next; press Esc or click away to close it.
6. Click **Draw it** to see what the formula gives over the last day in the store, with each point it reads drawn beneath. Nothing is saved by this.
7. Click **Make virtual point**, then publish the building's points (Publish). It is worked out from the first time all of its points have samples.

Writing a formula:

- A point of the same owner is written by its name: `[Supply Air Temperature Sensor]`. A point of another owner is written with the owner first: `[Chiller 1: Electric Power Sensor]`.
- The owner may be written by its name, by its meter ID (`[CHW-12: Chilled Water Flow Sensor]`), by another name it goes by, or with its building in parentheses: `[Chilled Water Meter (Building B): Chilled Water Flow Sensor]`. When several owners share the name you wrote, Plenum does not guess: it lists them with their building and meter ID and asks you to write the one you mean. **Add a point** writes it that way for you. Plenum saves the formula by point, so renaming changes nothing.
- Between them: `+ - * /`, parentheses, and `abs(x)`, `min(a, b)`, `max(a, b)`. Numbers are written plainly: `([A] + [B]) / 2`.
- A formula reads at most 12 points. It may read another virtual point, but not itself, and not through a chain more than five deep. Long owner and point names are fine: the limit is the number of points, not the length of the formula.
- A true/false point counts as 1 or 0, and so do the words `true`/`false` and `on`/`off`.
- Nothing else is understood: no comparisons, no `if`, no other functions. Anything else is refused with what is allowed.
- Examples: `[Meter A: Energy] + [Meter B: Energy] - [Meter C: Energy]`, `max([Pump 1: Speed], [Pump 2: Speed]) / 100`.
- Under the formula Plenum says which points it read the names as, or what is wrong, as you type.

How it is worked out:

- **One value every** is its step: one value at each step, on the clock. Left as it is, the step is the longest interval among the points it reads, or five minutes.
- At each step every point gives its latest sample at or before that time, if it is recent enough: within three steps, or longer for a point that is sampled less often or kept on change.
- If a point it reads has no recent sample, or its sample there was excluded on Data quality, the virtual point has no value at that step. It is a gap, not a guess. Fix the point it reads, and the gap closes.
- **When an input has no reading for a step** says what a step does when one of its points has no reading of its own in it. *Use its last reading* is for levels such as a temperature or a power: a point's latest reading counts for about three steps. *Leave the step empty* is for usage such as energy, water or gas used in an interval: the step has a value only when every point it reads has a reading inside that step, so an hour a meter has not reported is never counted twice. A new virtual point whose class is an energy or usage class (under Energy Sensor or Usage Sensor) starts on *leave the step empty*; others start on *use its last reading*. Virtual points made before 0.45.2 use their last reading until you change them. With *leave the step empty*, the form warns when a point it reads has readings more or less often than the step. Readings that arrive late, and past data copied in, fill the empty steps.
- If a point it reads was filled on Data quality, the virtual point's value there is marked estimated.
- It is worked out again after every few minutes' new samples. When a point it reads is filled, excluded or corrected, that stretch is worked out again.
- If one virtual point cannot be worked out, it shows **stopped** with the reason, and the others go on being worked out. A virtual point that reads a stopped one says so.

Points from a sync source (another historian, MQTT, Haystack):

- They have no sampling interval of their own in Plenum, and their samples may arrive hours or days after their time.
- Left as it is, **One value every** follows how far apart their samples are, rounded up to a step the list offers (a meter sent every 15 minutes gives 15 minutes). Under the formula Plenum says how often each synced point's samples come. The suggested setting is that: match the source's interval. A shorter step only repeats the same value; a longer one skips samples.
- "Recent enough" is counted from each step's time, not from when the sample arrived: the latest sample at or before that time, within three steps. With the step matched to the source, that is three of its samples.
- Steps worked out before a synced point's samples arrived are gaps at first. When the late samples arrive, those steps are worked out again and the gaps close. Samples older than what Plenum keeps (90 days by default) do not come in this way; they come through past data.
- Renaming a point it reads changes nothing: the formula follows the new name.

The list shows each virtual point's **Calculation**: *not published* until the building's points are published, *waiting* or *calculating* while its history is worked out, *up to date*, *held*, or *stopped* with the reason when you hover it.

- Click a virtual point to change it. Changing its formula, step, unit or what it does when an input has no reading holds it until the building's points are published again, and its whole history is then worked out again. **Save** asks first. To switch many usage totals at once, use `plenum virtual missing gap "Building"` on the host (a dry run until `--commit`).
- **Remove** takes it out of the model. Its samples stay in the store.
- A point that a formula reads cannot be removed or unbound until the formula is changed.
- Data quality does not check a virtual point's samples. A fault in one is a fault in a point it reads or in its formula.

**Suggested totals**: for each meter marked virtual on Utilities (a sum of the meters under it), Plenum lists the sums it would make, one for each thing every meter under it measures. Click **Review…** to open one, check or change it, and make it. Nothing is made until you do. No suggestion appears until every meter under it has points, and the meters under it share a kind of value; the form for that meter says which is missing.

## Templates: one virtual point for every equipment of a kind

A template is a virtual point written once for a kind of equipment and made on every equipment of that kind: the temperature difference across every air handler, the load of every chiller. A template is of no building. It serves them all, and is listed above the virtual points whichever building is chosen.

To make one:

1. Click **New template** and give it a name.
2. **For every**: the kind of equipment. Kinds under it are taken in: Air Handling Unit takes in every kind of air handler. A meter is equipment, so a kind of meter can be chosen.
3. **It makes a**, **Named**, **Unit**: the point each equipment gets. The name is the class's name unless you type one. **When an input has no reading for a step** is set on every point it makes, as on a single virtual point; a new template follows the class of the point it makes unless you choose.
4. Write the **Formula**, naming each point by what it is in [square brackets]:

   ```
   [Return Air Temperature Sensor] - [Supply Air Temperature Sensor]
   ```

   The **Add a point** box under the formula lists what the equipment of that kind have: by what a point is (its Brick class) first, then by name where a name differs from the class. *On 12 of 14* is how many of them have exactly one such point, which is where the formula can be read. Choosing one puts it into the formula.

   On each equipment a name is read first as a point of that equipment with that name, then as its one point of that Brick class or of a class under it. Only the equipment's own points can be named.
5. As you type, the panel says how many equipment can have the point and which cannot, with why. The **Draw it for** button works the formula out for one of them over the last day.
6. Click **Save template**. No point is made yet.
7. Click **Apply…**. Plenum lists the equipment that will get the point (untick any you do not want), how many already have it, and those that cannot, with why. Click the **Make** button, then publish the building's points.

Three more worked examples to copy and change to your own classes and units:

| For every | It makes | Formula |
|---|---|---|
| Chiller | Chilled water temperature difference, °F | `[Chilled Water Return Temperature Sensor] - [Chilled Water Supply Temperature Sensor]` |
| Variable Air Volume Box | Air flow error, cfm | `[Supply Air Flow Sensor] - [Supply Air Flow Setpoint]` |
| Electrical Meter | Power in MW, MW | `[Electric Power Sensor] / 1000` |

What to know:

- Plenum never makes a point by itself. When equipment is added, or one gains the point it was missing, the template's row says how many more can have it. Open it and **Apply…** again.
- An equipment that cannot have the point is not an error. The reason is a gap in the model: it has no such point, the point has no class, or two points fit the name. Fix it on Bind or Points and apply again. Where two points are of the named class, name the one meant by its point name.
- Each point a template makes is an ordinary virtual point: worked out, published and held like any other. The list shows which template it is from.
- Changing a template changes every point it made. **Save** says how many first. Each that is published is held until its building's points are published again, and its history is then worked out again. A point the new formula cannot be read on stays as it was, and is listed.
- A point a template made is not changed by hand. Open it and click **Detach** to make it an ordinary virtual point; the template then leaves it alone, and may make its point on that equipment again.
- **Remove** on a template asks whether the points it made go too. Kept, they are ordinary virtual points.
- A template's formula cannot yet read a point of other equipment (the air handler that feeds a box), or add up however many meters are under one. Building totals are under **Suggested totals**.

## Sync sources: points another system sends

Some points are not on a device Plenum can read. They are held by another system that already has their samples, each with its own time: an existing historian, utility interval data, a vendor's feed. Plenum calls that system a sync source. It is not read. A small program on its side, the sender, sends to Plenum.

- A sync source is one data source, however many sites it covers. On Data sources, the **Sync sources** kind has three tools: **Sources**, **Sites** and **How often**.
- **Sources** lists each source: whether it is sending, when it was last heard, how many of its points are bound, and how many samples were taken and not taken. An admin adds one with **Add and show its token**. The token is shown once; copy it and put it in the sender with this Plenum's address. **New…** beside the token replaces it, and the sender sends nothing until it has the new one.
- **Set…** beside a source's project says which one project at the source system this source is for, by the project's name there, exactly. A system may hold several projects, and its sender tells Plenum which one it runs in: with the project set, a point list or samples from any other project are refused, and the refusal shows on the source's row. Left empty, the source takes any.
- **Learn** asks the source for its point list again. Plenum does not reach into the source: the sender sees the ask at its next call and sends the list, usually within minutes. The row reads *asked, waiting for the sender* until the list is in, then the day and time it was learned. Click it when the source has new points. Under **Learn** nothing is shown but that time; the points are in the tree described below.
- **Points** on a source's row lists only its points that are in the model: the name each has there, what it is on, where the source keeps it, and the time of its newest sample. The rest of what the source lists is not shown there.
- To bind, come here to Data integration. Under **Devices** the source is one entry. Click it and it opens as the source's own tree: its sites, then each site's equipment, then the points, each marked **Bound** or **Unbound**. The numbers beside a site or an equipment are bound of listed. Nothing below a level is read until you open it, so a source with a great many points opens at once.
- A source that says where its equipment is keeps that arrangement inside a site: floors, rooms, and an equipment that others are part of, each opening to what is in it. A source that does not say lists a site's equipment in one list.
- The find box inside the source narrows the tree to the points and equipment that match, and **unbound** leaves out what is already in the model.
- Drag a point onto what it belongs to, as with a device's point. Utility data goes on its meter: click **Meters** above the left list to see only the meters. Click points to pick several, then drag any of them. Drag an opened equipment to take all of its unbound points at once. Only a bound point takes samples.
- **Sites** lists the source's sites one row each, to switch a site off or give it a different pace. There is nothing to ping or learn. A site's points there are also only the bound ones.
- **How often** is how often the source is asked to send what is new: every 15 minutes unless changed.
- A synced point's samples carry the source's times. They can arrive hours late and still land at the right time. They have no alarm, fault or override flags.
- A sample older than Plenum keeps (Settings, Keep samples in Plenum) is not taken this way. That is past data: see **Past data** below.
- **Past data** on a source's row (Data sources, Sync sources, Sources) brings in what the source holds from before Plenum. Pick a site, or every site with points, pick how far back (**Back to**, or 1 year, 2 years, 4 years), and click **Bring in past data**. Plenum holds the request. The source's sender picks it up at its next call and sends a month at a time, newest first; Plenum adds each month to the points as it comes in. Nobody runs anything at the source. An admin asks.
- The line under the form says how many points and months the ask covers before you click. A point takes past data once it is bound to one of the source's points (or carries the source's id as its Historian ID) and its building is published with its point data started. Points the source lists that nothing in Plenum claims are not asked for.
- Each request shows a bar and *n of m months in*. **Months** lists them: *waiting*, *being sent*, *sent, being copied*, *in*, *nothing to send*, or *failed*, with the rows the sender sent and the samples added. Added can be less than sent: a point's past data stops at its first sample of its own, and a point whose unit cannot be converted is left out, which the month says.
- *waiting for the sender* means the sender has not asked yet. It asks at its next scheduled call. A sender from before 0.41.0 does not take these requests: update it. The sender also needs its own settings for the analytics store, since it writes past data there directly.
- *stopped* means a month could not be sent or copied; the reason is shown. Put it right, then **Try again**. **Cancel** stops a request: months not yet sent are not sent, and what was copied stays.
- Asking again later sends only what is new: points bound since, or months further back. Tick **send again what was sent before** after putting a point's Historian ID right.
- A point you bind from a sync source is given its Historian ID for you: the id the source keeps that point under. Import history uses it to put the source's past data on the point, so there is nothing to type. If something else already has that id, the point is left without one; set it on the point's panel.
- A source reads **sending** while its sender keeps calling Plenum, and **quiet** when nothing has been heard for three of its intervals. Its sites read **ok** and **fail** the same way.

## MQTT sources: points that are published to a broker

Some devices and systems do not wait to be read. They publish their values to an MQTT broker, a server that passes each message on to whoever subscribed. Plenum can be one of the subscribers. Nothing is installed on the device's side, and Plenum never publishes.

- On Data sources, the **MQTT** kind has five tools: **Sources**, **Groups**, **Expected every**, **Credentials** and **Broker**. Broker is only for a site with no broker of its own; it is described below.
- If the broker asks for a login, add it under **Credentials** first. Give Plenum a login of its own on the broker that may only read.
- **Sources** lists each broker Plenum listens to. An admin adds one with **Add an MQTT source…**: the broker's name or address, its port, whether the connection is encrypted, the login, the topics to listen to and how its messages are read.
- **Messages** is the layout: how a message becomes values. *LoRaWAN uplink* reads what a LoRaWAN network server publishes for an uplink it has decoded (ChirpStack's format): several values in one message, with the device's name, its application and the time. *JSON, several values in a message* and *One value per topic* cover most other publishers. A JSON message may also hold a list of records, one a value, as building systems often publish: each record's `id` or `name` names the value, its `value` is the reading, and a `time` or `ts` in it is when it was measured. **Custom** lets you say which part of the topic is the device and where in the message the values, the time and the names are.
- **Client name** is the name Plenum connects under. A broker keeps one connection a name, so a name another system already uses would disconnect that system. Leave it empty and Plenum makes one.
- A source's row shows whether Plenum is **connected**, how many messages it has heard, and how many its layout could not read. Hover the *not readable* count for the last reason. **no listener** means Plenum has not listened for two minutes: it starts listening by itself when it starts, so restart Plenum on its host. *not connected* carries the reason; when a broker closes the connection before answering, its host is usually not allowing connections from Plenum's address.
- Devices and values list themselves the first time they are heard. There is nothing to learn. Once everything you want is bound you can switch **list new devices and values** off under **Edit…**.
- To bind, come here to Data integration. Under **Devices** the source is one entry. It opens as a tree: its groups (for LoRaWAN, the applications), then the devices, then each device's values, each marked **Bound** or **Unbound**. Drag a value onto what it belongs to, as with a device's point.
- Only a bound value keeps its samples. A sample carries the message's own time when the message has one; otherwise the time it arrived.
- A message carries no unit. Set the unit on the point with Adjust and Convert. A counter that only goes up, such as a pulse count, is bound as it is; a virtual point turns it into a usage or a rate.
- **Groups** lists the source's groups one row each, to switch one off. **Expected every** is how often a group is expected to be heard from: one hour unless changed. A group with bound values that has been silent for longer reads **fail**.
- **Edit…** on a source changes any of it. The listener takes a change up within seconds. Unchecking **on** disconnects Plenum from that broker.

### Plenum's broker: for a site that has none

A site whose devices can publish over MQTT, and that has no broker for them to publish to, gets one from Plenum. It is a standard Mosquitto that Plenum starts, sets up and stops. If the site already has a broker, skip this and add that broker under **Sources**.

- Mosquitto has to be installed on the Plenum host, once (its package is named `mosquitto`). Nothing else is done outside Plenum: no file is edited by hand.
- On Data sources, MQTT, open **Broker**. An admin presses **Switch on**. Within seconds it reads **running**, with the address and port to give to devices. **stopped** carries the reason; the usual one is that Mosquitto is not installed. **not running** means nothing of Plenum has looked after the broker for two minutes: restart Plenum on its host.
- **Add a device login…** makes a login for one device, gateway or system: a name, and the topics it may publish to under **May publish to** (left empty, `devices/` and its name). Plenum makes the password and shows it once, with what to enter in the device. It is not kept, so copy it then. **New password…** makes another and the old one stops working.
- A login may publish to its own topics and read nothing. Give each device its own, so that one can be taken away with **Remove…** without touching the others.
- **Listen to it…** adds the MQTT source that reads what devices publish to Plenum's broker. Choose how the messages are read under **Messages**, as for any source. From there on it is an MQTT source like any other: its devices and values list themselves under **Sources** and are bound here on Data integration.
- **Device logins** shows which logins are connected now and when each was last seen.
- **Change…** sets the port devices connect to, and a certificate file and its key file on the Plenum host. With both, devices connect encrypted. Without them the row reads **not encrypted**: logins and messages cross the network in the clear, which is for a network you trust.
- **Switch off** stops the broker. Logins and what devices sent stay.

## Haystack sources: a server whose stored history Plenum reads

Some systems already keep history for their points and answer the open Haystack protocol: a building controller or supervisor with a Haystack service installed, or another Haystack server. Plenum signs in to one and reads the history it has stored. Nothing is installed on the server, Plenum never subscribes to live values there, and it never writes to it.

- On Data sources, the **Haystack** kind has three tools: **Sources**, **Groups** and **Credentials**.
- Add the server's login under **Credentials** first. Ask for a user of Plenum's own on the server that may only read, and that sees only what Plenum should bring in. A person's login stops working when their password changes.
- **Sources** lists each server. An admin adds one with **Add a Haystack source…**: the address of the server's Haystack service (it usually ends in `/haystack` or `/api/` and a project name) and the login.
- **Sign-in** is how the server signs a caller in. Leave it on *find out*: Plenum asks the server. A server with a certificate of its own needs its certificate authority file named.
- **Test** signs in and reads the server's name, three points and one day of one point's history, and shows what each step returned. It writes nothing. Use it before anything else.
- **Learn** lists the server's points. It is one request, made only when you press it. **Points to list** is the filter it uses: `point and his` is every point that keeps history. On a server with a great many points, narrow it to one site before pressing Learn.
- Plenum keeps the server's own structure, with nothing to set. A server that tags its points with a site, a building and a floor opens that way; a controller that tags nothing opens by the folders it keeps its devices in. **Group by** is only for a server that names its places with other tags: give the tags, outermost first, separated by commas.
- To bind, go to Data integration. Under **Devices** the source is one entry that opens as folders, one inside the other: for example the site, its buildings, a building's floors, a floor's equipment, then the points, each marked **Bound** or **Unbound**. Drag a point onto what it belongs to.
- Only a bound point is read. Plenum asks for its history since the last read, one point and at most one day a request, one request at a time. A newly bound point catches up from as far back as Plenum keeps point data, a day a request, so the first hours show a count of points **behind** that falls to zero.
- A sample carries the time the server stored it, not the time Plenum read it. So nothing is lost while Plenum or the network is down: the next read picks up where the last one ended.
- A point the server keeps no history for has nothing to read. Switch on history for it on the server, or bring it in another way.
- **Pace** under **Edit…** is how gently the server is read: how often Plenum looks for new history (15 minutes unless changed) and the pause between two requests. Plenum lengthens the pause by itself when the server answers slowly, and the row shows the pause in use.
- A source's row shows whether Plenum is **signed in**, the server's own name and version, the last round, and how many points are behind. *not signed in* carries the reason. **no reader** means Plenum has not read for two minutes: it starts reading by itself when it starts, so restart Plenum on its host.
- A point's id is the one the server gives it. On a controller that is the point's path, so a point renamed or moved there appears as a new, unbound point after the next Learn, and the old one is marked missing. Bind the new one.
- History older than what Plenum keeps in point data is not brought in by this source yet.

## Many points at once: a table

Controllers of one kind run one program, so their points are the same objects under the same numbers. You do not bind two hundred boxes by hand, and you do not have to learn each one first. Work the first controller out, then give the agent a table with one row for each point:

```
device,object,target,brick_class,qualifier,historian_id
VAV-201,AV5,VAV-201,Discharge Air Flow Sensor,,
VAV-201,AV51,EAV-201,Exhaust Air Flow Setpoint,,
```

- device is the controller, by its name on Data sources. object is the object on it, written as AV5 or in full as analogValue,5.
- target is the equipment the point goes on. It is per row, so one controller's points are divided between the equipment it runs: a supply box and its exhaust box.
- brick_class is what the point is, in Brick's words. qualifier tells two of the same apart on one equipment.
- historian_id is optional: the point's record ID in the system that holds its history today.
- A controller that was never learned takes the object as you wrote it. A controller that was learned is checked: a row naming an object it does not have is refused.

Drop the file into the agent and say which building it is for. The agent shows what it would bind and every row with a problem. Nothing is written until no row has one and you say go. A table can be run again: points already bound that way are left alone.

## With the agent or the shell

Everything on this page can be asked of the agent, which shows what it would change before it changes it. From the shell:

```
plenum points list "Building A" --no-unit
plenum points adjust <point id> --divide 10
plenum points adjust <point id> --from "°F" --to "°C" --commit
plenum points set <point id> <point id> --unit "%" --commit
plenum points history <point id>
plenum points correct <point id> --since 2026-11-01 --commit
plenum points undo-correction <correction id> --commit
```

Virtual points:

```
plenum virtual list "Building A"
plenum virtual check "Main Meter" "[Meter A: Electric Power Sensor] + [Meter B: Electric Power Sensor]"
plenum virtual set --owner "Main Meter" --class "Electric Power Sensor" --unit kW --formula "[Meter A: Electric Power Sensor] + [Meter B: Electric Power Sensor]" --commit
plenum virtual proposals "Building A"
plenum virtual missing gap "Building A"        # usage and energy totals: leave a step empty when an input has no reading (add --commit)
```

Templates:

```
plenum virtual template list
plenum virtual template set --name "AHU temperature difference" --for "Air Handling Unit" --class "Differential Temperature Sensor" --unit "°F" --formula "[Return Air Temperature Sensor] - [Supply Air Temperature Sensor]" --commit
plenum virtual template apply "AHU temperature difference" "Building A"
plenum virtual template apply "AHU temperature difference" "Building A" --commit
plenum virtual template remove "AHU temperature difference" --commit
plenum virtual detach <point id> --commit
```

Each is a dry run until `--commit`.

## Not here yet

- Python for a virtual point where a formula is not enough.
- A virtual point that is true/false or a state: the result is a number.
- Turning a counter into a rate inside a formula.
- A template that reads a point of other equipment, or adds up the meters under one.
- One setting for the same point on many equipment of a kind.
- A sender for a particular historian: the one shipped reads files, as an example.
