# Data quality

Plenum looks at the samples in the analytics store and asks one thing of each: is this a faithful record of what happened? This page shows where it is not, and is where you say what happens to each finding. Plenum never decides that for you. Finding something changes no sample in the store; filling or excluding does, keeps what was measured, and can be undone.

Whether the equipment behaved well (a valve hunting, a setpoint not met) is fault detection, and is not on this page.

## What Plenum looks for

- **Missing**: a sample that was due did not arrive. What is due comes from how the point is kept (**Settings**, Sampling rules): a point kept every minute is due every minute; a point kept on change is due at least once each heartbeat. A gap of three intervals or more is a finding.
- **Flatline**: a sensor read exactly the same value for a day or more. Temperature, humidity and CO2 sensors; and pressure, flow and power sensors unless the value is zero, which is equipment that is off. A setpoint, a command or a status that does not change is not a finding. A value next to zero, such as 3.5e-44, is read as zero: some devices send that when equipment is off.
- **Out of range**: a value its class cannot have (a temperature above 500 °F, a humidity above 100 %), or a sample of a number point that is not a number. A point that keeps going out of range is one finding, not one a time, and it is still going on while it was bad in the last half hour.
- **Spike**: one or two samples that jump and come straight back.
- **Counter fault**: a running total (energy, water, gas) that went backwards, or took one step that stands alone, far above the steps either side of it and above the meter's own busiest steps. Equipment starting up takes many large steps in a row and is not a fault. Nor is a counter that rolls over: a drive that counts to 1,000 reads 999.9 and then 0, and that is the device's counter starting again. Under the graph of such a point Plenum says where it rolls over.

- **Custom check**: a check of your own, by its name. See Custom checks below.

The limits are wide on purpose, so that what is listed is worth reading. They can be changed for a group of points: see Sensitivity rules below.

## What is on the screen

- **Building**, beside the page's name: data quality is worked one building at a time. To the right, how many findings are going on now, how many were found, and the time the building's samples were checked through.
- On the left, the findings, in two sections: **Utility** first (the points of meters), then **Mechanical** (everything else). Each section says how many it has.
- In a section the findings are **grouped by device**. Each device is headed by its health. Under it, one line for what happened together: a controller that dropped for two minutes is one line that says how many points, not one line a point. Click a line with several points to open it. A device with both kinds of point is in both sections.
- **Outage**, above the sections: three or more devices of one node that went quiet together are one line, not a line a device, because what stopped is upstream of them (the node, its network). Click it for the devices.
- Findings going on now are listed first. When more was found than is listed, the list says how many of how many.
- Five filters: the check, utility or mechanical, whether it is going on now or over, what was decided, and how far back to list. To begin with the list holds what still wants you: the findings nobody has decided, and the ones to be fixed at the source that are still going on.
- To the right of the page's name, beside how many were found, is how many are still to decide.
- On the right, the samples of the point you chose, from the store, with the finding shaded and as much time again either side. A long range is drawn as one value an interval, from its lowest to its highest, so a spike still shows.

## Deciding what happens to a finding

Choose a finding. Under its name an operator has three choices, and **Fill…** below them. Each is recorded with who chose it and when, and each can be undone with **Take back** (**Undo** for one that changed the store).

- **Fix at the source**: the sensor, the controller or the network is at fault, and someone is going to put it right. The finding stays on the list, marked, while it goes on, and closes by itself when the data comes back good.
- **Exclude**: the data is wrong and should not be estimated. An honest gap is often better than a plausible number, above all for anything that feeds a bill. The range's samples stay in the store with no value, marked excluded, so a total or an analysis skips them. Plenum asks you to confirm. A missing finding cannot be excluded, because it has no samples, and neither can a finding that is still going on, because it has no end yet.
- **Not a problem**: the reading is real, such as a meter that truly sat at zero through a shutdown. The finding leaves the list and no longer counts against the device's health. Tick **Do not raise it again** first to also turn that check off for the point, so it is not found again.

You can write why in the box beside the choices. A line with several points, or an outage, is decided for all of its points at once: open it and the same choices are under it.

The filter that reads "To decide or being fixed" lists what was decided when you change it: fixed at the source, filled, excluded, not a problem, or every outcome.

## Filling a range

When something downstream needs a continuous series, a finding that is over can be filled. Choose it and click **Fill…**. Plenum lists the ways, with what each would put there, and draws the one you tick over the graph as a dashed line, so you see it before anything is written:

- **Manual value**: one value you know, such as a meter read off its face. Type it in the box beside it.
- **Hold last good value**: the last good sample before the range, carried through it. For setpoints, statuses and anything that changes rarely.
- **Straight line**: from the good sample before the range to the good one after. For short gaps in slow-moving sensors.
- **Counter spread**: for a running total only. The readings either side are known, so the amount used is exact; it is spread evenly over the range. A counter that rolled over inside the range is carried through the place it rolls over.

A way that cannot be used here says why. Plenum marks the one it would start with, and for a long gap in a sensor it suggests none: an honest gap is often better than an invented shape. The choice is yours.

The button under the list, which reads "Fill" and the number of samples, asks you to confirm, then writes them. For a missing finding the samples are added, at the point's interval. For any other finding the bad samples are replaced at their own times. Filled samples are marked estimated wherever they are read, and a bar along the bottom of the graph marks them. Fills are for number points.

## Undo and History

What was measured is never lost: before a sample is replaced or blanked, it is copied to a table of its own in the store. So every fill and exclusion can be undone. **Undo** on the finding puts the measured samples back, takes out the samples a fill added, and returns the finding to the ones nobody has decided.

**History**, beside the counts at the top, lists every fill and exclusion made in the building: the point, the way, how many samples, the range, who and when. Each has its own **Undo**. One that was undone stays listed, struck through. A range that already has a fill or an exclusion cannot be given another until that one is undone.

## Sensitivity rules

Every check has a default, by the kind of point and its unit: a temperature below -60 or above 500 °F, a flatline after a day, a missing finding after three missed in a row. A rule changes one check for a group of points: every point of a kind of value, a class of point with every class under it, or one point. The most specific rule decides, and what a rule does not say stays as it was.

Rules are set by asking the agent, for example "flag supply air temperature flatlines after 30 minutes", "boiler water can reach 250 °F" or "stop checking that meter for spikes". It says how many points the rule covers before it sets it. The rules in force and the defaults are listed in **Settings**, Data quality rules.

A rule is used from the next run of the checks, a few minutes later, on new samples. A finding that is going on and that the rule no longer makes a finding ends there. What was found before stays as it was found.

## Custom checks

The five checks look for what is wrong with any building's data. What is wrong with yours is for you to say. A custom check is a name, a group of points, and a condition that is true of a bad sample. It runs with the five, a few minutes after each read, and what it finds is listed here like any other finding: you decide it, fill it or exclude it the same way.

Ask the agent, in words: "flag any flow sensor that reads zero while its fan runs", or "zone temperature more than 4 degrees above its setpoint for an hour". It writes the condition, looks back over a range to show you what it would have found, says how many points it would check, and saves it when you say so. To look once without saving anything, say so: "look for that over last week".

A condition is a formula. It can name:

- `value`, this sample's value (on is 1, off is 0); `previous`, the sample before; `change`, the difference; `seconds`, the time since the sample before.
- Another point of the same equipment, meter or room, in square brackets, by its name or its kind: `[Supply Fan Run Status]`. It is read as it was at that moment.
- Numbers, `on` and `off`, `+ - * /`, brackets, `= != < <= > >=`, `and`, `or`, `not`, `abs( )`, `min( , )`, `max( , )`.

So: `value = 0 and [Supply Fan Run Status] = on`, or `abs(change) > 5 and seconds < 120`. A formula can do arithmetic and comparisons and nothing else. A point whose equipment has no point of that name, or more than one, is not checked, and the agent says how many are.

The saved checks are listed in **Settings**, Custom data quality checks. A check is used from the next run, on new samples. One that is changed or removed stops finding; what it found stays listed.

Keep to the line this page holds: a check is for a reading that is not a faithful record. Whether equipment behaves well is fault detection.

## Device health

Two measured numbers over the last 7 days, never a score:

- **Delivery**: of the samples that were due from the device's points, the share that arrived.
- **Data**: of the samples that arrived, the share with no finding against them.

They are kept apart because they are fixed by different people: a device can answer every read and send nonsense. The dot is green when the worse of the two is 99 % or more, yellow from 95 %, red below, and grey when nothing was due. Hold the pointer on it for the counts. The same two numbers are on every device in **Data sources**.

## How far back Plenum looks

By itself Plenum checks new samples, a few minutes after they are read. The first time it meets a building (when its point data starts streaming, or when this release is installed) it looks back 30 days and no further. That first look takes a few runs.

For anything older, an operator uses **Check an older range**: choose the dates, **Check** says how many points and what range, and **Check this range** does it. A long range of a whole building takes a while. What it finds is listed with everything else: choose "Everything found". You can also ask the agent ("check last March for this building").

## What a finding does not do

A finding changes nothing a reader of the store sees, and neither does fixing it at the source or saying it is not a problem. Only a fill or an exclusion does. A finding that is going on ends by itself when the data comes back good, and a missing finding goes away when its samples arrive late (a node catching up). The checks do not look at samples you filled or excluded, so a held value is not found again as a flatline.
