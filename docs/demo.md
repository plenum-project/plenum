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
| Data integration | thirty points, learned and bound to the air handler and the boxes |
| Wiki | a page for the building that says it is made up |
| Home | the building's row, and honest gaps: rooms with no area, a building never published |
| Activity | the whole build, under the login that ran the command |

If Brick's classes are not loaded yet, it loads them first, as `plenum
brick-load` does (so it needs the `brick` extra).

## What it does not build

**No values.** The node does not exist and nothing is polled. Trends, Data
quality and the point data on Publish stay empty: they need a real node and
an analytics store (runbook 8 and 9). The demo says so when it runs, and
Home shows the node as silent, which is what a silent node looks like.

Made-up samples were considered and left out. They would need the
analytics store, which a five-minute look does not have, and data that
looks real in a product about trustworthy data is the wrong first
impression.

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

Or on **Ontology check**, under **223 files read in**, click **Try the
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
