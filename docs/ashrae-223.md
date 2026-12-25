# ASHRAE Standard 223 in Plenum

Since 0.36.0 Plenum holds ASHRAE Standard 223 beside Brick, and since 0.39.0
it reads a project's complete 223 model in. Brick stays the model's
ontology: every thing has a Brick class, and the pages offer Brick's. 223
is a second standard the same model is said in, and the standard a handover
model arrives in. This page says what that covers, what it does not, and
how a later release of the standard is taken.

## What Plenum does with 223 today

- **Loads the standard's ontology from its own file.** A copy ships inside
  Plenum, so nothing is fetched and a host with no route out works.
  `plenum migrate` loads it the first time; there is no separate step.
  Every class, medium, role and domain Plenum knows of 223 is a row read
  from that file (`s223_class`); none is typed into the code.
- **Says which 223 class each thing is.** A table that ships with Plenum
  maps Brick classes to 223 classes (`brick:AHU` to `s223:AirHandlingUnit`,
  a space to `s223:PhysicalSpace`, a loop or system to `s223:System`, a
  point to a 223 property). A class with no row of its own takes the answer
  of the nearest class above it: a VAV is written as a `TerminalUnit`
  because Terminal Unit is. An owner can answer differently for a class, or
  say it has no 223 class (`plenum s223 set-class`, or the assistant).
- **Records what flows along a feeds link.** On Mechanical, each link under
  **Feeds** and **Fed by** has a list of 223's mediums: air, chilled water,
  hot water, steam, natural gas, electricity and the rest. It is what a
  person knows about the link. Plenum never works one out, and a link has
  none until someone picks it.
- **Writes the model in 223.** `plenum s223 export` writes 223 alone;
  `plenum export-brick --s223` writes one file in which each thing has its
  Brick class and its 223 class, Brick's relations and 223's.
  One thing is said differently in 223 than in Brick. 223 does not let a
  part inside a unit be connected straight to equipment outside that unit:
  the unit is what is connected. So where the model says a fan inside an
  air handler feeds a box, the 223 file says the air handler is connected
  to the box. The Brick side of the file keeps the link on the fan, as
  recorded.
- **Writes an equipment's design facts as 223 properties** (0.49.0). 223
  has no named property for a design capacity or a rated power: it says one
  as a `QuantifiableProperty` of the equipment with a fixed value
  (`s223:hasValue`), a unit, a quantity kind, and aspects that say what the
  value is: `Aspect-Nominal` for a design value, `Aspect-Rated` for a
  nameplate one, with `Aspect-Maximum` or `Aspect-Minimum` where it is a
  limit. The property's IRI is the equipment's with the fact's key after
  it (`…/design_cooling_capacity`), the same in every model.
  [`design-facts.md`](design-facts.md) lists the facts.
- **Checks a building against 223's own rules**, on the Model check
  page or with `plenum s223 check`.
- **Publishes what it knows.** In the data foundation, `relationship` has a
  `medium` column for feeds links, `serves.medium` uses the recorded medium
  where every link of a chain carries the same one, and `class` names each
  type's 223 class. The shape of the published tables is otherwise as it
  was: 223 adds facts to them, not tables to join.

## Reading a project's 223 model in

Since 0.39.0 Plenum reads a complete 223 model: the file a project hands
over that describes the building as built, with each equipment's inlets and
outlets, the ducts, pipes and wires between them, the junctions where they
branch, the sensors and where each one observes, and the part of each room a
system serves.

On **Model check**, under **Read in a 223 file**, choose the building and
**Read a 223 file in** (or `plenum s223 import BUILDING FILE`, or ask the
assistant). The file is read first and nothing is kept. Plenum says:

- **What is new and what it matched.** Equipment and spaces are matched to
  what the building already has by name, and points by their BACnet device
  and object. So a building whose devices were learned before the model
  arrived keeps its points, their bindings and their history, and gains
  what the file says about them. What matches nothing is made: equipment
  with the Brick class the file names or the one its 223 class is written
  as, spaces under the building, points with no binding yet.
- **How many connection points, connections, junctions and domain spaces**
  it holds.
- **How many feeds links follow.** An outlet joined to an inlet by a
  connection is a `feeds` link with the connection's medium; a junction
  passes the flow on; a domain space is the room or zone it belongs to. A
  link the building already has is left as it is, and takes the file's
  medium if nobody had recorded one.
- **How many ways back it found.** Air and water come back: the return
  duct, the return pipe. Plenum's feeds links run one way, from the plant
  down to the rooms, because that is what "what serves this room" reads. A
  link that would close a circle is not made. The connection is still
  held, and still written back.
- **How many statements it keeps as said.** Whatever the file says that no
  table of Plenum's holds (a control function's inputs and outputs, a
  vendor's own relations, a comment) is kept word for word with the import.
  Nothing in the file is dropped.
- **Whether the file passes 223's own rules**, as handed over, when the
  validator is installed.

**Read it in** keeps it. Then run the 223 check on the building, and
publish the building again: the new feeds links and mediums reach the
`serves` rows, and nothing else about the published tables changes.

What was read in shows on **Mechanical**: an equipment has its **Inlets and
outlets**, each with its medium, the connection it is on and what is at the
other end (`plenum s223 connections EQUIPMENT`). They are the file's, and
are not edited by hand in this release.

### Writing it back out

`plenum s223 export` writes everything the file gave, with the rest of the
model. With `--as-read`, each thing that came from a file is written under
the name (the IRI) it had there, so the file that comes out holds every
statement that went in. That was tested on the 22 published example models
of the 223 project: none lost a named statement.

### Taking an import out

**Take out** beside an import (or `plenum s223 remove-import ID`) removes
what that import made and kept: its equipment, points, spaces, connection
points, connections, links and kept statements. It says what would go
before it does it. What the import only matched stays, as it was before.
A space the import made that something else has since been put in stays
too, and is named.

### A sample to try

Plenum comes with one small 223 model: the air system of the sample
building of `plenum demo` (an air handler with its dampers, coil, valve and
fan, a supply main that branches to four boxes, the rooms and the return).
**Try the sample file** on the page, or `plenum s223 import "Demo Building"
--sample`, reads it into that building. Its 30 points match the demo's by
BACnet object, and the building then passes the 223 check for everything
but the electric meter, which the file does not describe.

## What Plenum still does not do with 223

- **Drawing connections by hand.** Inlets, outlets and connections come
  from a file. A building modelled only in Plenum has none, and the check
  lists them as **missing info**, apart from real faults (**fails the
  standard**). Nothing is invented to satisfy the standard.
- **A hand-recorded medium is not in the 223 file.** 223 puts a medium on
  an inlet, an outlet or a connection. A medium a person picked on a feeds
  link is in Postgres and the published tables only. A medium that came
  from a file is on its connection points and is written.
- **Quantity kinds only from a file.** A point read from a 223 file keeps
  its quantity kind (temperature, pressure). A point made in Plenum has a
  unit and no quantity kind, and the check lists that as missing info.
- **One building per file.** A file is read into the building you name.
- **Matching is by name and by BACnet object.** A point the file describes
  with no BACnet reference, or under another name than the building's, is
  made as a new point with no binding. The dry run says how many.

## The check needs one more library

The 223 check uses the `shifty` validator, an optional part of Plenum: the
`s223` extra (runbook section 2; the extra was missing from the 0.37.0 to
0.38.1 packages by mistake and is back in 0.39.0). 223's rules are heavy for the validator
the Brick check uses, which needs about a minute for a thousand statements;
`shifty` needs about a second. Without the extra, the release, the mediums,
the export and the published columns all work, and the page says the check
cannot run.

The library installs ready-built on Linux (x86-64 and ARM), Windows and
Apple-silicon Macs. The container image (`docs/docker.md`) has it.

The check is per building, and its last result is kept and shown until the
next one. Measured on published example models, a model of 8,000 statements
takes about 7 seconds and 700 MB of memory, and one of 35,000 statements
about 22 seconds and 1.9 GB. Check a large building when the host has room.

## Taking a later release of the standard

Nothing tells Plenum that a newer 223 has been published; someone looks.

1. Download the ontology file (`223p.ttl`) from ASHRAE's 223 data site.
2. On **Model check**, under ASHRAE 223, an admin chooses **Check a
   newer release** and picks the file (or `plenum s223 load --file F`). It
   is read and nothing is loaded. The page says how many classes it adds
   and removes, and whether it removes anything this model names: a medium
   recorded on a link, or a 223 class things are written as.
3. **Load this release** (or `--commit`) makes it the release in use. The
   file is kept, with its hash, who loaded it and what it replaced.

A class a release drops is kept and marked removed, so a link that names it
does not break; it is no longer offered. Loading changes nothing of the
model. Run the 223 check again afterwards: it then checks against the new
release. A new version of Plenum may ship a newer packaged copy; an install
that loaded a file of its own keeps that file until an admin changes it.

Brick is upgraded the same way, from its own file, on the same page.

## The files inside Plenum, and their licences

In `src/plenum/s223/data/`:

| File | What it is | Licence |
|---|---|---|
| `223.ttl.gz` | The ASHRAE 223 ontology, the standard's file dated 2026-10-06, copyright 2026 ASHRAE | Apache 2.0 |
| `qudt-units.ttl.gz`, `qudt-quantitykinds.ttl.gz`, `qudt-schema.ttl.gz` | QUDT 3.4.0 units, quantity kinds and shapes, which 223's rules read | CC BY 4.0, QUDT.org |
| `brick-223.csv.gz` | Plenum's Brick-to-223 class table | Apache 2.0, with Plenum |
| `demo-air-system.ttl.gz` | The sample building's air system as a 223 model, written for Plenum | Apache 2.0, with Plenum |

`NOTICE.md` in that folder has the sources and hashes. The text of the
standard itself is ASHRAE's and is not in Plenum.
