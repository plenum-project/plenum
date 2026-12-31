<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/plenum-logo-dark.svg">
    <img src="docs/assets/plenum-logo.svg" alt="Plenum GDF" width="320">
  </picture>
</p>

# Plenum GDF

The Grounded Data Foundation for Buildings. Built to be worked with an AI
assistant.

[![Release](https://img.shields.io/github/v/release/plenum-project/plenum)](https://github.com/plenum-project/plenum/releases)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)

Plenum GDF — Plenum for short — ingests, normalizes and models building data
sources into a grounded data foundation. The command, the Python package and
the repository are all `plenum`.

A plenum is the chamber where air from many sources is gathered before it is
distributed. Plenum does that for building data: spaces from a space-management
system, points from BMS controllers, meters, documents — gathered into one
Brick-modeled store in Postgres, cleaned and related, then published to the
data foundation: a ClickHouse database where an agent or an analyst can query
everything in one place.
An AI assistant does the gathering, modeling and checking with you; you
review what it proposes and say go.

**Status: alpha.** Plenum runs against its first buildings on an owner's
own host: the spatial, mechanical and utility model, live data from BACnet,
Distech ECLYPSE (REST) and Modbus devices polled by
[VOLTTRON](https://volttron.org), publishing to ClickHouse, and data
quality, virtual points, trends and diagnostics on top of that. Expect
changes between releases; [`CHANGELOG.md`](CHANGELOG.md) says what each one
brings, and the runbook's Upgrading section what each one needs. A new
kind of source implements [`docs/connector-interface.md`](docs/connector-interface.md).

## Why a building data foundation

Most buildings already produce plenty of data: controllers, meters, space
records, work orders, utility bills. The trouble is that it lives in many
separate systems, each naming things its own way. A point called
`AHU1_SAT` in one system and `SupplyTemp` in another may be the same
thing, and nothing says which air handler serves which rooms or which
meter covers which building. So every new project (fault detection, an
energy report, a dashboard, an AI assistant) starts by gathering and
untangling the same data again, and that work is thrown away when the
vendor or the project changes.

A data foundation does that work once. Every space, piece of equipment,
meter and point is named the same way, tied to what it belongs to and what
it serves, and its readings are checked and cleaned. Everything else is
built on top of it.

<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/data-foundation-levels-dark.svg">
    <img src="docs/assets/data-foundation-levels.svg" alt="Six levels from building data to AI agents. Levels 1 to 4 are the data foundation Plenum builds: connect the sources, model them in Postgres, clean the readings, publish to ClickHouse. Levels 5 and 6, analysis and AI agents, are built on it." width="760">
  </picture>
</p>

Plenum is the first four levels: it connects the sources, builds the
model, cleans the readings and publishes the result. Analysis and AI
agents are what you build on it, with whatever tools you choose.

**Operations**

- Dashboards and reports built once that work for every modeled building.
- Fault detection and diagnostics that run across the whole portfolio,
  not set up site by site.
- Faster troubleshooting: see what feeds what (chiller, air handler,
  terminal unit, room) with the trends side by side.
- Alarms and alerts that make sense, because each point knows its
  equipment and its space.

**Energy and cost**

- Utility bills joined to meters and spaces: cost per building, per floor,
  per department.
- Measurement and verification of retrofits, before and after, on data
  you can trust.
- Carbon, benchmarking and disclosure reports from the same data.
- Demand response and load studies, with meters and equipment already
  related.

**Planning and capital**

- An equipment inventory with what each unit serves, for capital planning.
- Space and occupancy next to energy use, to right-size systems and space.
- Faster commissioning and retro-commissioning, with the points already
  sorted.

**Data and technology**

- Clean history for analysis and machine learning: gaps filled, bad
  readings flagged, every correction recorded.
- AI assistants that give answers grounded in real records, with a source
  for each fact, instead of guesses.
- New tools and vendors plug into the foundation instead of starting over.
- A head start on a digital twin: the model is the hard part of one, and
  it is done.
- Open standards (Brick and ASHRAE 223), so the model outlives any one
  product.

**Owner control**

- The data stays on the owner's own hardware, in open formats.
- Less lock-in, and a lower cost of changing or adding vendors.
- One source of truth instead of numbers that disagree between systems.

## Use it with an AI assistant

Plenum is designed to be driven by an AI assistant, and that is how you
should try it. Modeling a building means thousands of small decisions:
naming equipment, classifying points, relating what serves what, checking
the data. An assistant does that work in minutes and you review what it
proposes. Doing the same by hand in the web app works, but it is slow, and
it is not what Plenum was built for.

There are two ways in:

- **The agent in the web app**, docked under every page. An admin gives it
  a model to use, once, under Settings › Model connection.
- **The assistant you already use**, connected to Plenum's MCP server,
  which offers what the web app and the command line do.
  [`docs/connect-an-assistant.md`](docs/connect-an-assistant.md) is the
  recipe for any client.

Either way you stay in charge. A load is shown as a dry run first, and
nothing is built until you say go: in the web app the agent builds only on
the message where you tell it to, and an assistant connected from outside
can read and dry-run only until an admin allows it to build. Every fact
records who or what made it, and Activity lists every change.

## How Plenum does it

Owners of large buildings do not control their own operational data. It sits in
vendor platforms, each with its own model, and getting it out means buying
another platform. Plenum is the owner-side alternative: a small, open ingest and
modeling layer that an owner runs on their own hardware. Postgres is where the
model is built and the data is cleaned; an OLAP store (ClickHouse first) is the
only thing downstream consumers read. The model is Brick, an open ontology with
formal classes and relationships that can be validated, with ASHRAE Standard 223
held beside it: the same model is written and checked in both. Plenum is built to read many data sources and
the vocabularies they come in, Haystack among them, and translate them into
that one model. Every fact carries its provenance so gaps are a query, not a
guess. See
[`docs/architecture.md`](docs/architecture.md).

## How data flows

```mermaid
flowchart LR
  subgraph sources["Data sources"]
    direction TB
    dev["Building devices<br/>BACnet · Distech REST · Modbus"]
    held["Systems that hold or publish data<br/>sync sources · MQTT brokers · Haystack servers · history files"]
    rec["Space and equipment records<br/>exports from the systems you run"]
  end
  nodes["VOLTTRON nodes<br/>poll the devices"]
  subgraph plenum["Plenum (Postgres)"]
    direction TB
    data["Point data<br/>checked, cleaned, virtual points"]
    model["Model<br/>spaces, equipment, meters, points"]
  end
  store[("ClickHouse")]
  readers["Agents · analysts · dashboards"]
  dev --> nodes --> data
  held --> data
  rec --> model
  data -- "continuously" --> store
  model -- "a person publishes" --> store
  store --> readers
```

Devices are polled by nodes you run; a system that already holds samples
sends them; records of spaces and equipment are loaded from exports.
Plenum builds the model and cleans the data in Postgres. ClickHouse is the
one place anything downstream reads.

## Installing

Start with [`docs/deploy.md`](docs/deploy.md): what the pieces are (Plenum,
Postgres, VOLTTRON nodes, ClickHouse), which of them you need, the ports
between them and the order to stand them up. The commands are in
[`docs/runbook.md`](docs/runbook.md). Plenum and Postgres alone are enough to
build a model; live data and publishing are added when you want them.
What changed in each release is in [`CHANGELOG.md`](CHANGELOG.md).

Install Plenum from the wheel on the
[releases page](https://github.com/plenum-project/plenum/releases), or from
this repository. **Do not `pip install plenum`:** that name on PyPI belongs
to an unrelated project, and Plenum is not published there yet.

New to the repository? [`docs/README.md`](docs/README.md) says what to read,
in what order. An AI assistant reading the repository starts at
[`AGENTS.md`](AGENTS.md).

## Quick start

**The five-minute look, with Docker.** One command starts Plenum, its
database, its data foundation (ClickHouse) and a made-up building with a week of
simulated values on your own computer. It needs
[Docker](https://docs.docker.com/get-started/get-docker/) and nothing else
([`docs/docker.md`](docs/docker.md)):

```bash
git clone https://github.com/plenum-project/plenum
cd plenum
docker compose up
```

Trends, Data quality and Ask have something to show from the first
minute. `docker compose up postgres plenum` is a lighter start without the
store. **The agent and Ask need a model API key** (any provider Plenum
supports, or a model you run yourself): paste it in Settings › Model
connection once you are signed in.

It ends by printing an address, `http://localhost:8420`, and a sign-in:
the username `admin` and a password made up on your computer and shown
that once. No password ships with Plenum. This is a first look, on your
computer only; a real install is under [Installing](#installing).

**Then connect an assistant.** This is the step that shows what Plenum is
for; clicking through the pages alone does not.

- **The agent in the web app:** open Settings › Model connection, choose
  the provider, name the model and paste your own key. No key ships with
  Plenum. Then **Show agent**, at the top of any page.
- **The assistant you already use:** one that starts a program needs two
  things in its form for adding an MCP server, the command `docker` and
  the arguments `exec -i plenum plenum serve`. One that connects to an
  address uses `http://localhost:8420/mcp` and a token from Settings ›
  Access tokens ([`docs/connect-an-assistant.md`](docs/connect-an-assistant.md)).

Ask it "Using Plenum, what is in Demo Building, and what is missing?" To
let your own assistant build and not only read and dry-run, turn on
Settings › MCP › **Allow builds over MCP**, and keep its approval prompt
on.

**The same look without Docker.** With the package installed with its `brick` extra and an empty database
(`PLENUM_DATABASE_URL` set), four commands give you the same building
([`docs/demo.md`](docs/demo.md)):

```bash
plenum migrate
plenum demo --commit                           # one sample building; refused if a model is already there
plenum user add YOURNAME --role admin          # asks for a password (12+)
plenum web                                     # http://127.0.0.1:8420
```

It has spaces, an air handler and its boxes, a meter, devices and bound
points, and no values: nothing is polled. `plenum demo values --commit`
writes simulated ones, for an install that has a data foundation.

Then connect an assistant, as above: Settings › Model connection for the
agent in the web app, or your own assistant
([`docs/connect-an-assistant.md`](docs/connect-an-assistant.md)). On the
machine Plenum runs on, an assistant that can start a program needs only
three things in its form for adding an MCP server:

| Field | Value |
|---|---|
| Command | `plenum` (the full path, if it is in a virtual environment) |
| Arguments | `serve` |
| Environment variable | `PLENUM_DATABASE_URL`, the same value as above |

Ask it "Using Plenum, what is in Demo Building, and what is missing?" To
let it build and not only read and dry-run, run `plenum mcp-builds on`
(or Settings › MCP › **Allow builds over MCP**), and keep your
assistant's own approval prompt on.

**The longer way, with the example files.** From a clone of this repository, with Postgres 16 or newer running, a
database named `plenum` and Node 22 (to build the web app). Every file
named is in `examples/`, so this runs as written:

```bash
python3 -m venv .venv && source .venv/bin/activate
(cd ui && npm ci && npm run build)             # the web app, built into the package
pip install -c constraints.txt -e ".[dev]"     # the library versions Plenum was tested with
export PLENUM_DATABASE_URL=postgresql://plenum@localhost:5432/plenum   # add :password after the name if the role has one

plenum migrate                                 # create the schema
plenum brick-load                              # load the Brick release
plenum load-locations examples/locations.csv   # a site, a building, levels, rooms
plenum load-locations examples/archibus-buildings-sample.csv --mapping examples/mappings/archibus-buildings.toml  # a vendor export, as-is
plenum load-locations examples/archibus-rooms-sample.csv     --mapping examples/mappings/archibus-rooms.toml
plenum load-attributes examples/ceiling-heights-sample.csv   --mapping examples/mappings/ceiling-heights.toml --dry-run  # enrich from a 2nd source
plenum status                                  # entity counts by class
plenum completeness NORTH                      # gap / population per check, blocking first
plenum tree NORTH --depth 3                    # the location tree with provenance
plenum export-brick model.ttl                  # the same model as a Brick graph
plenum validate-brick                          # SHACL-validate the model (or a .ttl file)
plenum deviations                              # approved deviations from Brick (approve | revoke)

plenum user add YOURNAME --role admin          # the first sign-in; asks for a password (12+)
plenum web                                     # http://127.0.0.1:8420
```

The ceiling heights sample has one row for a room that does not exist, on
purpose: Plenum names the row it could not place (`unmatched`) and loads
the rest. The line above is a dry run; without `--dry-run` it writes.

Every command takes `--json` and the loads take `--dry-run`. The commands
are a front on `plenum.ops`, the service layer an agent drives through the
MCP server (`docs/model-building.md`); the same functions, dry-run by default,
return the same structures.
## What it looks like

The screens below are the made-up building that `plenum demo` builds.

![Home: every building with the state of its model and its point data, and what needs attention](docs/assets/screenshots/home.png)

| Mechanical: what feeds what | Data integration: points joined to the model |
|---|---|
| ![The Mechanical diagram: an air handler, four VAV boxes and their zones](docs/assets/screenshots/mechanical.png) | ![Data integration: an air handler with the ten points bound to it](docs/assets/screenshots/data-integration.png) |

## What you get

- **A model you own.** Spaces, equipment, meters and points in Postgres,
  with Brick and RealEstateCore classes, and the source of every fact
  kept. Data that arrives in another vocabulary, such as Haystack, is read
  and translated to Brick.
- **Live and Sync data.** BACnet, Modbus, nHaystack, MQTT, Skyspark and Distech ECLYPSE (REST) devices, polled
  by VOLTTRON nodes you run.
- **Data you can trust.** Missing data, flatlines, spikes and your own
  checks are found; a fill or an exclusion keeps what was measured and can
  be undone. Virtual points are worked out from other points by a formula.
- **One place to read.** A person publishes the model and its data to
  ClickHouse, where an agent, an analyst or a dashboard reads everything.
- **Ask the store.** The Ask page puts plain-word questions to an agent
  that can only read the published store, and shows the query it ran, the
  rows and a chart under each answer. Needs a model API key.
- **Built to be driven by an AI assistant.** The web app, its agent, the
  command line and an MCP server are fronts on one service layer; every
  load is a dry run until you say go.

[`docs/tour.md`](docs/tour.md) goes through every page of the web app, how
devices and points reach the model, using Plenum from an AI assistant, the
map of the source, and the model in brief.

## Where it is going

[`ROADMAP.md`](ROADMAP.md) says what comes next and what Plenum needs
before it leaves alpha.

## Getting help

Found a bug or want something added? Open an
[issue](https://github.com/plenum-project/plenum/issues). A security
problem is reported privately: see [`SECURITY.md`](SECURITY.md).

## Contributing

Contributions are welcome, especially adapters and connectors for systems you
run. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first; [`ROADMAP.md`](ROADMAP.md)
says where help is most wanted, and the contracts in
`adapters/base.py` and `connectors/base.py` are what a contribution implements.

## License

Apache 2.0. See [`LICENSE`](LICENSE).
