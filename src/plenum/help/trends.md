# Trends

Trends is for looking at points over time: tick points on the left, see them on the right as charts or as a table. It reads the analytics store and changes nothing. Use it to see what a point did, to check a fill or a correction, or to look at a virtual point beside the points it is worked out from.

There are no saved views. The page's address holds the points and the range, so a bookmark or a link sent to someone opens the same view.

## Picking points

The left of the page is the left of Mechanical, with the same lists:

- **Systems and loops**: each system and loop, with the points that are its own.
- **Equipment**: by what feeds it (**By what feeds it**), by floor and HVAC zone (**By zone**), or every equipment under its kind (**By type**). The find box narrows the list.
- **Spaces**: the buildings, floors and rooms, with their points.
- **Utilities**: the meters, under their utility, with their points.

Open a row to get to its points and tick the ones to see. Only points take a tick. At most 24 points in one view.

**Building**, beside the page's name, narrows the lists to one building. Ticks are kept when it changes, so one view can hold points of several buildings.

A point shown greyed has no samples in the analytics store: its building's point data has not been published. It can be ticked, and says so above the charts.

## The range and the interval

- **24 hours**, **7 days**, **30 days**, **90 days**: the last that long, up to now.
- **From** and **To**: any two times.
- Drag across a chart to zoom in to that stretch. **Back** returns to the range before.
- **Interval**: how much time one value stands for. **Auto** takes the shortest that keeps the view readable. With an interval, a value is the mean of the point's samples in it, and the chart draws the lowest and highest behind the line while there are three points or fewer on it, so a spike still shows over a long range. An on/off point gives its last sample of the interval. **Samples** shows every sample as it was stored, up to 20,000 in a view.
- **Refresh** reads the store again.

A day is a day where you are: Plenum keeps no time zone for a building yet.

## Charts

**Charts** stacks one chart for each unit, all on the same time axis, so temperatures are never drawn on the scale of flows. Points that are on or off are drawn as strips under the charts, numbered in the order of their names above.

Move over any chart: one cursor crosses them all, and the value of every point at that time is read out beside its name.

A range a data quality finding covers is shaded, while nobody has decided the finding. Along the bottom of a chart, a green mark is samples a person filled (estimated) and a grey mark is samples excluded (no value).

Each point keeps its colour while it is ticked. After eight points the colours come round again as dashed lines, then dotted.

## Table

**Table** shows the same values: one row for each time, one column for each point. A filled value is in italics with a green edge; an excluded one says so. **Download CSV** gives every row of what the table shows, with the time where you are and in UTC, and a column of marks for any point that has them.

## Getting here from elsewhere

**Open in Trends** is on a point's panel (Mechanical and Data integration) and under a finding's graph on Data quality, where it opens the point around the finding.

## By asking, and from the shell

The agent reads the same with `point_trend`. From the shell: `plenum trend <point id> … --start … --end … --interval auto|samples|60|300|900|3600|86400`.
