# ASHRAE Standard 223 in Plenum

Since 0.36.0 Plenum holds ASHRAE Standard 223 beside Brick. Brick stays the
model's ontology: every thing has a Brick class, and the pages offer
Brick's. 223 is a second standard the same model is said in. This page says
what that covers today, what it does not, and how a later release of the
standard is taken.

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
- **Checks a building against 223's own rules**, on the Ontology check
  page or with `plenum s223 check`.
- **Publishes what it knows.** In the analytics store, `relationship` has a
  `medium` column for feeds links, `serves.medium` uses the recorded medium
  where every link of a chain carries the same one, and `class` names each
  type's 223 class. The shape of the published tables is otherwise as it
  was: 223 adds facts to them, not tables to join.

## What 223 has that Plenum does not hold yet

223 describes how equipment is physically connected: each equipment's
inlets and outlets, the ducts, pipes and wires between them, the junctions
where they branch, and what medium is in each. It also treats a sensor as a
piece of equipment with a place it observes, and separates the physical
space (a room) from the space a system serves.

Plenum does not record those yet, and **writes none of them**. Nothing is
invented to satisfy the standard: an export says only what the model holds.
The 223 check therefore reports them, and keeps them apart from real
faults:

- **Against the standard**: what the model says that 223 refuses. These are
  worth fixing.
- **Not recorded yet**: what 223 requires that is not in the model, such as
  "an AirHandlingUnit shall have at least one inlet using the medium
  Fluid-Air". A model built in Plenum today has many, and they are not
  failures of the model.

Reading a complete 223 file in (inlets, outlets, connections and all),
storing it and writing it back out is the next 223 release.

Two more gaps a reader of the export should know:

- A recorded medium is in Postgres and in the published tables, and not in
  the 223 file: 223 puts a medium on an inlet, an outlet or a connection,
  and there are none to put it on yet.
- A number point is written as a quantifiable property with its unit. 223
  also asks for its quantity kind (temperature, pressure); Plenum does not
  hold that as a QUDT term, so the check lists it as not recorded.

## The check needs one more library

The 223 check uses the `shifty` validator, an optional part of Plenum: the
`s223` extra (runbook section 2). 223's rules are heavy for the validator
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
2. On **Ontology check**, under ASHRAE 223, an admin chooses **Check a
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

`NOTICE.md` in that folder has the sources and hashes. The text of the
standard itself is ASHRAE's and is not in Plenum.
