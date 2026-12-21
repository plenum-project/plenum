# A sample building: `plenum demo`

Built in 0.28.0. No migration.

## What it is for

A new install is empty, and an empty Plenum shows nothing: every page says
there is nothing yet. To see what Plenum does, a person had to have a
space export, a node and devices, or follow the README's quick start line
by line. `plenum demo` builds one made-up building in an empty Plenum, in
a few seconds, so that there is something on every page of the model to
click before any of that exists.

```
plenum demo            # says what it would build
plenum demo --commit   # builds it
```

With Docker there is nothing to install or type: `docker compose up`
starts Plenum and its database and builds this building at the first start
([`docker.md`](docker.md)).

## What it builds

| Page | What is there |
|---|---|
| Spatial | Demo Campus, Demo Building, two levels, nine rooms |
| Mechanical | AHU-1 in the Mechanical Room, four VAV boxes fed by it on one air loop, a zone of two rooms for each box |
| Utilities | one electric meter on the building |
| Data sources | a node, `demo-node`, and five BACnet devices |
| Data integration | thirty points, learned and bound to the air handler and the boxes, each said to be what it is (a supply air temperature sensor, a damper command) |
| Wiki | a page for the building that says it is made up |
| Home | the building's row, and honest gaps: rooms with no area, a building never published |
| Activity | the whole build, under the login that ran the command |

If Brick's classes are not loaded yet, it loads them first, as `plenum
brick-load` does (so it needs the `brick` extra).

## What it does not build

**No values, until you ask for them.** The node does not exist and nothing
is polled, so after `plenum demo` Trends, Data quality and the point data
on Publish are empty, and Home shows the node as silent, which is what a
silent node looks like. A first look at the model needs no more than that.

## Values for it: `plenum demo values`

Added in 0.40.0. Trends and Data quality are where Plenum shows what it
does with point data, and an empty page shows nothing. This writes
made-up values for the thirty points:

```
plenum demo values            # says how many it would write
plenum demo values --commit   # writes them
```

- **A week back the first time, then up to now.** One value a minute for
  each point. Run it again and it goes on from the last minute it wrote,
  so it is safe to run every minute. `--days` changes how far back the
  first run goes (1 to 30).
- **From a small model, not from a device.** An air handler and its boxes
  on a working-day schedule: the fan starts at 6:30 and stops at 18:00 on
  weekdays, outside air warms through the day, zones drift when nobody is
  in. The same minute always has the same values.
- **With faults planted on purpose**, each of a size the checks find as
  they come installed, so Data quality has something to list and you have
  something to clean: a zone temperature that stops arriving for 3 hours,
  a return air temperature stuck at one value for 26 hours, a supply air
  temperature that jumps for 2 minutes, a box whose every point stops for
  90 minutes, and an outside air temperature that reads -196.6 for half
  an hour.
- **Written where a node writes.** From there they are ordinary samples:
  sent to the store by the same job, checked and cleaned the same way.
  Nothing is special-cased for them further on.
- **Said to be made up, everywhere.** The web app shows **Simulated
  values** at the top of every page, the building's wiki page lists the
  planted faults, `plenum status` and the `status` tool say so
  (`simulated_values`), so an assistant reports them as simulated.
- **Only for the sample building.** In a Plenum that does not hold it the
  command refuses. There is no assistant tool and no button: like the
  building itself it is done on the host, on a first look.

To see them, the building has to be published and its point data started,
and `plenum publish stream` has to run, as for any building (the next
section, then runbook 9.1). With Docker, `docker compose up` does all of
it (0.46.0; before, it took `--profile analytics`) ([`docker.md`](docker.md)).

Until 0.40.0 made-up samples were left out, for two reasons: they need the
analytics store, and data that looks real in a product about trustworthy
data is the wrong first impression. The first no longer holds where the
store is one option away, and the second is answered by saying what they
are on every page.

## Publishing the sample building

Publish sends the model to an analytics store, so it needs one. A
five-minute look does not; to see Publish work on the sample:

1. Set up ClickHouse and an account for Plenum, as runbook section 9 says.
2. In Plenum, **Settings**, **Analytics store**: enter the host, the
   account and its password, and **Test connection**.
3. Open **Publish**. Demo Building is listed as built and never published.
   **Publish all** lists what will go out (the building's record, its
   spatial, mechanical and utilities areas, and its wiki page) and sends
   it when you confirm.

The building's point data stays unstarted: there is no node behind the
sample's devices, so there are no samples to send.

## A handover to try: the sample 223 model

Plenum comes with the sample building's air system written as an ASHRAE
223 model, the kind of file a project hands over: the air handler with its
dampers, coil, valve and fan, the supply main branching to the four boxes,
the part of each room they serve, the return, and all 30 points with what
they measure and their BACnet objects.

```bash
plenum s223 import "Demo Building" --sample            # says what it would do
plenum s223 import "Demo Building" --sample --commit
plenum s223 check "Demo Building"
```

Or on **Ontology check**, under **Read in a 223 file**, click **Try the
sample file**. The 30 points match the demo's own by BACnet object, nine
parts are new, and Mechanical then shows each equipment's inlets and
outlets. [`ashrae-223.md`](ashrae-223.md) says what reading a file in does.
`plenum demo` itself does not read it in, so that you can.

## The rules it keeps

- **Only into an empty Plenum.** If the model holds anything (a space, an
  equipment, a node), the command refuses and changes nothing. A sample
  can never be mixed into real buildings.
- **A dry run unless `--commit`,** like every command that writes.
- **Built through the ordinary operations,** the same ones the pages, the
  assistant tools and the other commands call. Nothing is inserted behind
  them, so the sample is a model Plenum itself would accept, and it keeps
  working as Plenum changes: a test builds it on every change.
- **Plainly made up.** The names say Demo. The device addresses are from
  192.0.2.0/24, the range reserved for documentation, and no device is
  ever contacted.
- **Command line only.** There is no button and no assistant tool: it is a
  thing done once, on a new install, by whoever installed it.

## Taking it out again

There is no `plenum demo --remove`. The sample goes only into an empty
Plenum, so taking it out is starting again: make a new empty database and
run `plenum migrate`.

```bash
dropdb plenum && createdb -O plenum plenum      # as a Postgres superuser
plenum migrate && plenum brick-load
```

Users are in the database too, so add the first admin again. A command
that deleted "the demo" from a database would have to be sure nothing real
had been built on it since, and it cannot be.

## Limits

- One building, one air system. It shows the shape of the pages, not the
  scale: nothing about it tests how Plenum behaves with a campus.
- It builds in several steps, each committed. If one fails, the command
  names it and stops, and what was built before it stays; start again on
  an empty database.
