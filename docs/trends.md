# Trends

Decided 2026-12-05 with the owner, built in 0.22.0. A page for looking at
points over time: pick points from the model, pick a range, see them as
charts or as a table. It reads the analytics store and changes nothing.

## What it is, and what it is not

Trends is a plain viewer. It is for the moment someone wants to see what a
point did: after a fill, after a history correction, after a virtual point
is made, or when a reading looks odd.

It is not a dashboard builder. There are no saved views, no layouts and no
calculations on the page. More than looking belongs in whatever is built on
the data foundation: the analytics store is there for that. The page's
address carries the points and the range, so a view can be bookmarked or
sent to someone, and that is all the saving there is.

## The page

Menu: **Trends**, after Data quality and before Publish.

**Left: the picker.** The same lists as the left of Mechanical, with the
same options: **Systems and loops**, **Equipment** (by what feeds it, by
zone, by type, with the find box) and **Spaces**. Trends adds a fourth,
**Utilities**: the meters, as the Utilities page lists them. Open a row to
its points and tick the ones to see. Only points take a tick. The building
picker in the heading narrows the lists; ticks are kept when it changes, so
one view can hold points of several buildings. At most 24 points in a view.

A point that has never been published has nothing in the store: it is
listed greyed, and ticking it says so.

**Right: the view.**

- The range: quick picks (last 24 hours, 7 days, 30 days, 90 days) or two
  dates. Dragging across a chart zooms to that stretch; **Back** returns.
- The interval, shared by charts and table: **Auto**, 1 minute, 5 minutes,
  15 minutes, 1 hour, 1 day, and **Samples** (every sample as it was
  stored). Auto takes the shortest interval that keeps a view under about
  1,500 values a point.
- **Charts**: stacked, one chart per unit, all on one time axis. Points
  that are on/off or a state are drawn as strips under the charts. One
  cursor crosses every chart and the values at that time are read out in
  the legend.
- **Table**: one row per time, one column per point. **Download CSV**
  gives what is on screen.

## What a value is

With an interval, each value is the mean of the point's samples in that
interval; the chart also draws the lowest and highest, so a spike still
shows on a long range. A state or on/off point gives its last sample of the
interval. A day is a day where the person looking is (their browser's time
zone): Plenum keeps no time zone for a building yet.

Samples a person filled are marked estimated and samples excluded have no
value; both are marked on the chart and in the table, and the CSV has a
column for it. Findings of Data quality that are still undecided are shaded
on the chart of their point.

A virtual point is a point like any other here.

## How it reads

One read of `point_data` for all the points of a view, grouped in the
store. Nothing is kept in Postgres and nothing is cached. A view of
**Samples** is refused over 20,000 samples: choose an interval or a
shorter range.

## Links in

**Open in Trends** on a finding in Data quality (the point, around the
finding) and on a point in Data integration.

## Not in 0.22.0

- Saved views (decided against, above).
- A building's own time zone for days.
- Comparing a range with an earlier one, and scatter (one point against
  another).
