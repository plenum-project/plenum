# Data quality

Plenum looks at the samples in the data foundation and asks one thing of each: is this a faithful record of what happened? This page shows where it is not, and is where you clean it: you see what was measured, try the ways to clean it on the graph, and commit the one you like. Plenum cleans nothing on its own unless you turn that on, on the Rules tab. Finding something changes no sample in the store; a fix does, keeps what was measured, and can be undone.

Whether the equipment behaved well (a valve hunting, a setpoint not met) is fault detection, and is not on this page.

The checks run after each send to the store, every few minutes, on what was sent. When one building's send fails, the other buildings are still checked; the failed building is checked once its samples reach the store.

A building that is behind (new to the checks, or after the checks were stopped) is caught up a few hours at a time, over several runs, so that the send to the store is never held up behind it. What each run got through is kept, and its page shows how far it has been checked. Diagnostics shows such a run as *worked, more to do*.

## What Plenum looks for

- **Missing**: a sample that was due did not arrive. What is due comes from how the point is kept (**Settings**, Sampling rules): a point kept every minute is due every minute; a point kept on change is due at least once each heartbeat. A gap of three intervals or more is a finding.
- **Stuck value**: a sensor read exactly the same value for a day or more. Temperature, humidity and CO2 sensors; and pressure, flow and power sensors unless the value is zero, which is equipment that is off. A setpoint, a command or a status that does not change is not a finding. A value next to zero, such as 3.5e-44, is read as zero: some devices send that when equipment is off.
- **Out of range**: a value its class cannot have (a temperature above 500 °F, a humidity above 100 %), or a sample of a number point that is not a number. A point that keeps going out of range is one finding, not one a time, and it is still going on while it was bad in the last half hour.
- **Spike**: one or two samples that jump and come straight back.
- **Counter fault**: a running total (energy, water, gas) that went backwards, or took one step that stands alone, far above the steps either side of it and above the meter's own busiest steps. Equipment starting up takes many large steps in a row and is not a fault. Nor is a counter that rolls over: a drive that counts to 1,000 reads 999.9 and then 0, and that is the device's counter starting again. Under the graph of such a point Plenum says where it rolls over. Which points are running totals is said on the point: **Totalized**, on its panel in Data integration. An energy or usage point read from a device is one unless you untick it. One that another system sends is not checked until you tick it.

- **Custom check**: a check of your own, by its name. See Custom checks below.

The limits are wide on purpose, so that what is listed is worth reading. They can be changed for a group of points: see Rules below.

The points of equipment taken out of service (Mechanical, Service) are not looked at from the day it went out, and what was found on them before no longer waits for you. The All list still shows it.

## What is on the screen

The page has three tabs, at the top right:

- **Clean**: what was found in the building, and where you clean it.
- **Rules**: what counts as a problem, and where you add or change a rule.
- **History**: every time the building's data was cleaned, each with its **Undo**.

**Building**, beside the page's name, says which building Clean and History show: data is cleaned one building at a time. Rules are for every building. In that list a number after a building's name is how much is waiting in it.

## Every building at once

Set **Building** to **All buildings** and Clean lists every building whose samples are checked, each with how much is waiting for you in it. You do not have to open each building to learn where the problems are.

- The number is what that building's own list opens on: what was found in the last 7 days that nobody has dealt with yet, and what is waiting on a repair and still going on. An outage counts once, as it does there.
- The worst are first: buildings with something on a critical point, marked with how many, then by how much is waiting.
- A line also says how many are still going on and how many are outages.
- Buildings with nothing waiting are folded under one button at the end.
- A building that is not checked yet, or whose last run of the checks failed, says so. Nothing waiting there does not mean its data is good.
- A building whose point data has never streamed is not listed: there are no samples to check.

Click a building to open its list.

## The list (Clean, on the left)

Each line is one thing that was found, in words: the equipment and the point, what happened, and when. "VAV-201 · Zone Air Temperature Sensor. Missing data: no samples for 41 min, Dec 13, 4:16 AM to 4:57 AM."

- **Find equipment or a point** narrows the list as you type.
- **Needs attention** is what the list holds to begin with: what nobody has dealt with yet, and what is waiting on a repair and still going on. **Cleaned** is what was filled or left blank. **Cleaned by Plenum** is what Plenum cleaned on its own (see below). **All** is everything.
- A line marked **Critical** is on a critical point. Those are listed first.
- **More filters** narrows it further: the kind of problem, utility or mechanical, still going on or over, and how far back. **Check an older range** is there too.
- The list is in two sections: **Utility** first (the points of meters), then **Mechanical** (everything else). In a section the lines are grouped by device, each headed by the device's health.
- What happened to several points together is one line that says how many: a controller that dropped for two minutes is one line, not one a point. Click it to open it.
- **Outage**, above the sections: three or more devices of one node that went quiet together are one line, because what stopped is upstream of them (the node, its network). Click it for the devices.
- What is still going on is listed first. When more was found than is listed, the list says how many of how many.

## Cleaning one (Clean, on the right)

Click a line. The right side shows it in three steps, top to bottom:

1. **Measured**: the point's samples from the store, with the stretch that was found shaded and as much time again either side. A long range is drawn as one value an interval, from its lowest to its highest, so a spike still shows.
2. **Pick a way to clean it**: the ways as buttons. The one Plenum would start with is already chosen and says "Plenum suggests". Click another to try it.
3. **After cleaning**: the same graph as it would be with that way applied. What Plenum would write is drawn in green. It changes as you click each way, and nothing is written yet.

Then **Commit this fix** does it. Beside the button Plenum says what it will write. You can write why in the box.

The ways:

- **Straight line**: from the good sample before the stretch to the good one after. For short gaps in slow-moving sensors.
- **Hold last value**: the last good sample before the stretch, carried through it. For setpoints, statuses and anything that changes rarely.
- **Spread the total**: for a running total only, and only offered on one. The readings either side are known, so the amount used is exact; it is spread evenly over the stretch. A counter that rolled over inside it is carried through the place it rolls over.
- **Typical day**: what this point usually reads at that time on that day of the week. Plenum takes the same stretch from each of the last four weeks and uses the middle of them, so one odd week does not move it, then shifts the result to meet the good readings either side. For a gap of hours in something that follows a schedule, where a straight line would draw a flat ramp through a whole afternoon. It needs two weeks of good history at those times, and says so when it has less.
- **From a similar point**: worked out from another point of the same equipment that normally moves with this one, such as a second temperature sensor. Plenum compares the two over the week before, shows each candidate with how closely it moves with this one, and starts with the closest; choose another under **Point**. A point that does not move with this one closely enough is refused.
- **From a file**: readings you have from somewhere else, such as a utility's interval data or a logger that was on site. Choose a file with a time and a value on each line and a comma between, as a spreadsheet saves a CSV. Plenum reads between the file's lines to the times it needs, and says so if the file does not cover the whole stretch. A time that names no time zone is read as your computer's.
- **Enter a value**: one value you know, such as a meter read off its face. Type it and press Enter to see it on the graph.
- **Leave blank**: the data is wrong and should not be estimated. An honest gap is often better than a plausible number, above all for anything that feeds a bill. The samples stay in the store with no value, marked excluded, so a total or an analysis skips them. Missing data cannot be left blank, because it is already empty.

A way that cannot be used here is greyed, and says why when you hold the pointer on it. For a long gap in a sensor Plenum suggests none of the first four, because a line or a held value through hours is an invented shape. When the point has the history for it, **Typical day** is chosen to begin with and says "Try this first": look at the graph and decide. Typical day, From a similar point and From a file are only ever used when you pick them. Plenum does not use them when it cleans on its own, or when a whole outage is estimated at once.

For missing data the samples are added, at the point's interval. For anything else the bad samples are replaced at their own times. What was written is marked estimated wherever it is read, and a bar along the bottom of the graph marks it. Filling is for number points. Something that is still going on cannot be cleaned yet, because it has no end: it can be once good data returns.

As installed, Plenum cleans nothing on its own. It suggests; you commit. You can let it commit the small ones: see What Plenum cleans without asking.

## When it is not something to clean

Under the three steps are two more choices, for what should not be cleaned at all:

- **Needs repair**: the sensor, the controller or the network is at fault, and someone is going to put it right. It stays on the list, marked, while it goes on, and closes by itself when the data comes back good. Nothing in the store changes.
- **This reading is real**: such as a meter that truly sat at zero through a shutdown. It leaves the list and no longer counts against the device's health. Tick **and stop flagging it on this point** first to also turn that check off for the point, so it is not found again.

A line with several points, or an outage, is dealt with for all of its points at once: open it and **Needs repair**, **These readings are real** and **Leave blank** are under it. To fill one of its points your own way, click that point.

## Estimating a whole outage

An outage is often thousands of points that each lost the same few minutes. Open the outage, or a line with several points, and press **Estimate the missing data**. The button says how many points it is for, and the sentence under it says what it does.

"Estimate" means Plenum works out the readings that did not arrive, point by point, the same way it would suggest if you opened that point alone: a straight line between the readings either side for a sensor, the last value held for a setpoint, the total spread evenly for a meter's counter. What it writes is marked as estimated wherever it is read.

1. Plenum first counts, and writes nothing: how many points would get estimated data and by which ways, and how many samples that is.
2. It says what it would leave for you, and why: points that are critical, points it has no suggestion for (a long gap in a sensor), anything still going on, anything already dealt with.
3. Critical points are left out to begin with. An outage of plant equipment and meters can be almost all critical points, so the count has a tick, **Include the critical points**. Tick it and the count is worked out again with them in. This is your call each time: Plenum on its own never cleans a critical point, whatever is ticked here.
4. Press the button that says how many points, and it is done. **Cancel** leaves everything as it was.

A line of several points that is not missing data (spikes, values out of range) has **Clean them the way Plenum suggests** in its place, which works the same way.

What was left stays under Needs attention.

A notice above the list says what was written, with **Undo the whole outage**: one press puts every point back as it was measured. The same undo is on the outage under **Cleaned**, and in **History**, where everything done together is one line with **Undo all**. To undo one point alone, open it under Cleaned.

## Undo and History

What was measured is never lost: before a sample is replaced or blanked, it is copied to a table of its own in the store. So every fix can be undone. Once something is cleaned, the right side shows the point as it is now, with **Undo**. Undo puts the measured samples back, takes out the samples a fill added, and returns it to what needs attention. **Take back** does the same for Needs repair and This reading is real, which changed no samples.

The **History** tab lists every fill and every stretch left blank in the building: when, the point, what was done and to how many samples, and who did it. Each has its own **Undo**. Points filled together (a whole outage) are one line, which says how many points, with **Undo all**. One that was undone stays listed. A stretch that already has a fix cannot be given another until that one is undone.

## Rules

The **Rules** tab is what counts as a problem. Plenum comes with a rule for each check, by the kind of point and its unit: a temperature below -60 or above 500 °F, a stuck value after a day, missing data after three readings missed in a row. The button that shows the **rules Plenum comes with** lists them.

A rule of your own changes one check for a group of points: every point of a kind of value, a class of point with every class under it, or one point. The most specific rule wins, and what a rule does not say stays as it was. Rules are for every building.

**Add a rule** opens a sentence to fill in: "Flag *a value out of range* on *every Zone Air Temperature Sensor* when it reads below *40* or above *110*." Choose what to flag, choose the points (the kinds of point that have data, with how many each has), and fill in the numbers. As you do, Plenum says how many points the rule covers and what it replaces. **Save rule** sets it. Tick **Do not look for this on these points at all** to turn a check off for them.

- **Change** on a rule of yours opens it in the same sentence. **Change** on one of Plenum's makes a rule of your own for the same points; Plenum's stays underneath and comes back if yours is removed.
- **Remove** takes a rule of yours away. Its points go back to the next rule that covers them.
- To make a rule for one point, start from it: on the Clean tab, under the graph, **Change the rule for this point**.

**Write a formula** is for what that sentence cannot say: two points at once, a time of day, an average. See Custom checks below.

**Learn what is usual** is for what nobody can put a number on. See Rules that learn below.

An operator sets rules; anyone can read them. You can also ask the agent, for example "flag supply air temperature that is stuck for 30 minutes", "boiler water can reach 250 °F" or "stop checking that meter for spikes". It says how many points the rule covers before it sets it.

A rule is used from the next run of the checks, a few minutes later, on new samples. Something that is going on and that the rule no longer makes a problem ends there. What was found before stays as it was found.

## Critical points

Some points you cannot afford to have wrong: a meter that feeds a bill, the plant's supply water temperature, an air handler's supply air temperature. A critical point is treated with more care: what is found on it is listed first, and Plenum never cleans it on its own.

The **Rules** tab lists them under **Critical points**. Critical is said by the kind of point and what it is on, for every building: "Supply Air Temperature Sensor on any AHU". Plenum comes with a list: every point on a meter; water temperature and water flow sensors; power sensors on chillers, boilers, cooling towers and pumps; supply air temperature and supply air static pressure on air handlers. The list is yours to change.

- **Add critical points** opens a line to fill in: a kind of point, what it is on, or both. Plenum says how many points it covers before you **Save**.
- **Remove** takes a line away, one of Plenum's included.
- For one point, open something found on it on the Clean tab and use **Mark this point critical** under the graph. **This point is not critical** does the opposite for a point that a line covers.

An operator changes the list; anyone can read it. You can also ask the agent: "make every chilled water valve command critical".

## What Plenum cleans without asking

Most of what is cleaned is the same small thing: a few minutes missing, Plenum's suggestion, Commit. On the **Rules** tab, under **What Plenum cleans without asking**, you can let Plenum make that press itself. It is off until you turn it on.

Plenum then applies the fix it already suggests, and nothing else, when all of this is true:

- The switch is **On**, and the kind of problem is ticked: missing data, spikes, values out of range, counter faults. Each has its own tick. A stuck value is never cleaned: a sensor that is stuck needs repair.
- The problem is over and short.
- The point is not critical, and has a class, so Plenum knows what it is.
- The point has a steady history. A new point is left alone; a point that has trended for months is given more room.
- Plenum has a suggestion for it.

The numbers are in the sentence under the ticks, and are yours to change: how many days of steady data before Plenum touches a point (30 as installed), how long a problem it cleans then (15 minutes), after how many days it cleans longer ones (90) and how long (one hour), and how many fixes on one point in a day before it stops and leaves the rest for you (3). A point starts over when its unit, adjustment or binding changes. Two hours is the most Plenum fills on its own.

Before you **Save**, Plenum counts what the next check would clean with these settings, and what it would leave for you and why. It counts the way the list does: outages and events first, points second. Four node outages that each touched three thousand points read as "4 outages", with the number of points after, because four is the number of things that happened.

What Plenum cleaned does not come to Needs attention. It is listed under **Cleaned by Plenum**, and in **History** as done by "Plenum, by rule". Each has the same **Undo** as a fix of your own. If you undo one, Plenum does not clean it again. To keep Plenum off one point, mark it critical. Turning the switch **Off** stops further cleaning; what was cleaned stays until you undo it.

An operator changes these; anyone can read them. You can also ask the agent: "what would automatic cleaning do if I turned it on?", "let Plenum clean missing data up to 30 minutes", "fill the outage of December 3 with your suggestions and show me the count first".

## Custom checks

The five checks look for what is wrong with any building's data. What is wrong with yours is for you to say. A custom check is a name, a group of points, and a condition that is true of a bad sample. It runs with the five, a few minutes after each read, and what it finds is listed on Clean like anything else: you clean it the same way.

There are two ways to make one.

**Write a formula**, on the Rules tab, opens a form:

1. Give it a name, and choose the points it checks.
2. Type the formula under "Flag a reading when", or build it by pressing the words under the box. **Insert a point** lists the other points found on the same equipment and puts the one you choose in square brackets.
3. Plenum checks the formula as you type. A mistake is said in a sentence under the box. When it reads, Plenum writes it back the way it understood it and says how many points it would check.
4. **Try it on the last 31 days** runs it over the building chosen at the top of the page and lists what it would have flagged. Click one to see it on a graph. Nothing is saved and nothing is flagged. A rule that would have fired thousands of times is wrong, and this is where you find out.
5. **Save rule** keeps it. It runs from the next check, on new data, in every building.

**Change** on a check of yours opens it in the same form. **Remove** takes it away; what it found stays listed.

Or ask the agent, in words: "flag any flow sensor that reads zero while its fan runs", or "zone temperature more than 4 degrees above its setpoint for an hour". It writes the condition, looks back over a range to show you what it would have found, says how many points it would check, and saves it when you say so. To look once without saving anything, say so: "look for that over last week". The form has a box for this too: say it in words and press **Ask the assistant**.

A condition is a formula. It can name:

- `value`, this sample's value (on is 1, off is 0); `previous`, the sample before; `change`, the difference; `seconds`, the time since the sample before.
- Another point of the same equipment, meter or room, in square brackets, by its name or its kind: `[Supply Fan Run Status]`. It is read as it was at that moment.
- Numbers, `on` and `off`, `+ - * /`, brackets, `= != < <= > >=`, `and`, `or`, `not`, `abs( )`, `min( , )`, `max( , )`.
- `hour`: the time of day, from 0 up to 24. Half past seven in the morning is 7.5.
- `weekday`: the day of the week, written `monday` to `sunday`. `weekday <= friday` is a working day.
- `average(60)`: this point's average over the 60 minutes up to the reading. Any number of minutes up to a day.

So: `value = 0 and [Supply Fan Run Status] = on`, or `abs(change) > 5 and seconds < 120`, or `value > 78 and hour >= 8 and hour < 18 and weekday <= friday`, or `average(60) > 85`. A formula can do arithmetic and comparisons and nothing else.

A formula that names `hour` or `weekday` needs to know where the clock is read. The form shows "with hours in" and your computer's time zone as soon as you type either; change it if the buildings are somewhere else. One check has one time zone. A point whose equipment has no point of that name, or more than one, is not checked, and the agent says how many are.

The saved checks are listed on the **Rules** tab, with your rules, each with **Change** and **Remove**. It is used from the next run, on new samples. One that is changed or removed stops finding; what it found stays listed.

Keep to the line this page holds: a check is for a reading that is not a faithful record. Whether equipment behaves well is fault detection.

## Rules that learn

Every rule above needs you to say what is wrong: a limit, a length of time, a formula. Much of what goes wrong cannot be said that way. A room sensor that reads 80 is inside every limit, and is still wrong for a room that sits at 71. A rule that learns takes what is usual from each point's own history, so you do not have to say it.

**Learn what is usual**, on the Rules tab, opens a form:

1. Give it a name, and choose the kind of point it watches. It is for a kind of point (every zone temperature sensor) or one point, not for every number in the building.
2. Choose what to flag. There are three:
   - *Readings far from what the point has read lately.* An hour far outside what the point read at the same time of day in the two weeks before. A room that warms up every morning is usual in the morning, and is not flagged for it.
   - *Readings that are wrong for the time of the week.* An hour far from what the point reads at that time of the week, taken from the four weeks before. A fan that runs at night is inside every limit and is caught by this one.
   - *A point that moved to a new level and stayed.* Two days running that are both higher, or both lower, than the two weeks before. A sensor that drifted, or a setpoint somebody changed.
3. Choose how easily it flags (only when it is far off, normally, or easily) and, for the first two, how many hours it must last. Two hours is the start.
4. If you know how big a difference matters to you, type it under "and only when it is outside the usual range by at least", in the point's own unit: 2 for two degrees. It is counted from the nearest edge of the usual range, the range a finding shows: with 2, a reading of 79 where 68 to 78 is usual is not flagged, and 80 is. Left empty, Plenum decides. It already ignores very small moves: a room held within a fifth of a degree is not flagged for reading half a degree higher.
5. **Try it on the last 31 days** lists what it would have flagged on the building chosen at the top of the page, each with what it read and what was usual. Click one to see it on a graph. Nothing is saved. Try the three levels and keep the one that flags what you would want to look at.
6. **Save rule** keeps it. It is listed with your other rules, with **Change** and **Remove**.

None of these is there until you add one. Things to know:

- It only adds to the list on Clean. It cleans nothing by itself.
- A point is left alone until it has enough history: about three days for the first, two weeks for the second, nine days for the third. A new building is quiet at first.
- It looks once an hour is over (once a day is over, for a point that moved), so what it finds appears up to an hour, or a day, after the readings.
- What is usual moves with the point. Something that stays wrong for weeks becomes what is usual, and the finding ends.
- Weather moves some points to a new level for days. On those, a point that moved and stayed is the weather, not a fault. Try a rule before you save it.
- It reads numbers only, and not meters' running totals.

You can also ask the agent: "watch the zone temperature sensors for anything unusual, and show me what that would have flagged last month".

## Device health

Two measured numbers over the last 7 days, never a score:

- **Delivery**: of the samples that were due from the device's points, the share that arrived.
- **Data**: of the samples that arrived, the share with no finding against them.

They are kept apart because they are fixed by different people: a device can answer every read and send nonsense. The dot is green when the worse of the two is 99 % or more, yellow from 95 %, red below, and grey when nothing was due. Hold the pointer on it for the counts. The same two numbers are on every device in **Data sources**.

## How far back Plenum looks

By itself Plenum checks new samples, a few minutes after they are read. The first time it meets a building (when its point data starts streaming, or when this release is installed) it looks back 30 days and no further. That first look takes a few runs.

For anything older, an operator uses **Check an older range**, under **More filters**: choose the dates, **Check** says how many points and what range, and **Check this range** does it. A long range of a whole building takes a while. What it finds is listed with everything else: under More filters, choose "Everything found". You can also ask the agent ("check last March for this building").

## What a finding does not do

A finding changes nothing a reader of the store sees, and neither does Needs repair or This reading is real. Only a fill or a stretch left blank does. A finding that is going on ends by itself when the data comes back good, and a missing finding goes away when its samples arrive late (a node catching up). The checks do not look at samples you filled or excluded, so a held value is not found again as a flatline.
