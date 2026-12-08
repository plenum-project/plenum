<p>
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/plenum-logo-dark.svg">
    <img src="docs/assets/plenum-logo.svg" alt="Plenum GDF" width="320">
  </picture>
</p>

# Plenum GDF

The Grounded Data Foundation for Buildings.

Plenum GDF — Plenum for short — ingests, normalizes and models building data
sources into a grounded data foundation. The command, the Python package and
the repository are all `plenum`.

A plenum is the chamber where air from many sources is gathered before it is
distributed. Plenum does that for building data: spaces from a space-management
system, points from BMS controllers, meters, documents — gathered into one
Brick-modeled store in Postgres, cleaned and related, then published to an
analytics database where an agent or an analyst can query everything in one place.

**Status: alpha.** Plenum runs against its first buildings on an owner's
own host: the spatial, mechanical and utility model, live data from BACnet,
Distech ECLYPSE (REST) and Modbus devices polled by
[VOLTTRON](https://volttron.org), publishing to ClickHouse, and data
quality, virtual points, trends and diagnostics on top of that. Expect
changes between releases; [`CHANGELOG.md`](CHANGELOG.md) says what each one
brings, and the runbook's Upgrading section what each one needs. A
connector for Niagara (Jasper) is a placeholder; a new kind of source
implements [`docs/connector-interface.md`](docs/connector-interface.md).

## The idea in one paragraph

Owners of large buildings do not control their own operational data. It sits in
vendor platforms, each with its own model, and getting it out means buying
another platform. Plenum is the owner-side alternative: a small, open ingest and
modeling layer that an owner runs on their own hardware. Postgres is where the
model is built and the data is cleaned; an OLAP store (ClickHouse first) is the
only thing downstream consumers read. The model is Brick, with Haystack tags as
the field vocabulary, and every fact carries its provenance so gaps are a query,
not a guess. See [`docs/architecture.md`](docs/architecture.md).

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

**The five-minute look.** With the package installed with its `brick` extra and an empty database
(`PLENUM_DATABASE_URL` set), four commands give you a made-up building to
click through ([`docs/demo.md`](docs/demo.md)):

```bash
plenum migrate
plenum demo --commit                           # one sample building; refused if a model is already there
plenum user add YOURNAME --role admin          # asks for a password (12+)
plenum web                                     # http://127.0.0.1:8420
```

It has spaces, an air handler and its boxes, a meter, devices and bound
points, and no values: nothing is polled.

**The longer way, with the example files.** From a clone of this repository, with Postgres 16 or newer running, a
database named `plenum` and Node 22 (to build the web app). Every file
named is in `examples/`, so this runs as written:

```bash
python3 -m venv .venv && source .venv/bin/activate
(cd ui && npm ci && npm run build)             # the web app, built into the package
pip install -e ".[dev]"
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

## The web app

```bash
plenum web                                     # http://127.0.0.1:8420
```

One app; its workflows are listed down the left side:

- **Spatial** (home) — the location tree with provenance, the
  completeness report, the review queue (keyboard-driven, one decision per
  group). A learned point that measures a space itself drags from the right
  pane onto that space; equipment is Mechanical's.
- **Mechanical** — equipment, built on its own and top-down by what
  feeds what: a plant and its parts, the air handlers it feeds, their terminal
  units, the spaces those feed. Its own tree, apart from the spatial one;
  every equipment shows what feeds it and what it feeds, and the Spaces pane
  ties it to rooms (one unit to many rooms, many units to one room; a room
  feeds its exhaust box). What an equipment is fed with is Brick's loops
  and systems — chilled water, hot water, air — listed under the tree.
  Types are picked from Brick's classes.
- **Utilities** — meters: what each measures (a building, an
  equipment, a loop, a space, or a custom item such as an MRI), which meter
  sits under which, and how a building's total for each utility is formed.
  Meter IDs, utility account numbers and Historian IDs are kept here.
- **Wiki** — one page per building for what the model cannot hold: the
  building's naming conventions, its history, its quirks. Markdown, every
  save kept. Never structure. Published as its own area on the Publish page.
- **Ontology check** — reads the whole model and lists what Brick does
  not accept; a finding is fixed in the model or approved as a deviation
  with a reason. Checking and loading a newer Brick release is here too.
- **Publish** — what readers of the analytics store see. One row per
  building with the state of each area (spatial, mechanical, utilities,
  wiki): not published, changed since the last publish, or up to date. A
  person publishes; nothing is sent on a schedule
  ([`docs/publish.md`](docs/publish.md)).
- **Data sources** — every device the acquisition layer reaches, by source
  kind (BACnet, Distech REST and Modbus; Jasper as a placeholder). One
  thin row per device, double-click for the popup (address, tuning profile,
  for Distech the credential, Learn, points, Remove). Select rows for bulk tuning, Learn or Remove.
  Nothing is imported from this page: bulk loads go through the agent.
- **Data integration** — where a device's points are joined to the model:
  bound to the equipment or space they belong to, named, given a unit, and
  their values adjusted or converted. Virtual points, worked out from other
  points by a formula, and their templates are here
  ([`docs/data-integration.md`](docs/data-integration.md)).
- **Data quality** — what Plenum found in the stored samples: missing
  data, flatlines, values out of range, spikes, counter faults, and your
  own checks. You decide what happens to each finding; a fill or an
  exclusion keeps what was measured and can be undone
  ([`docs/data-quality.md`](docs/data-quality.md)).
- **Trends** — points over time, read from the analytics store: tick
  points from the model, of one building or several, and see them as
  stacked charts on one time axis or as a table with a CSV download. A
  viewer and nothing more: no saved views, nothing written
  ([`docs/trends.md`](docs/trends.md)).
- **Diagnostics** — how the install itself is keeping up as buildings are
  added, for admins: processor, memory and disks of the Plenum host, each
  node and the analytics store's host; the size of both stores; how fresh
  the data is; how long each scheduled job and each route takes. A recent
  view and a long-term one, a warning line on each figure, and a line on
  Home when one is crossed ([`docs/diagnostics.md`](docs/diagnostics.md)).
  A warning that stands is sent to a webhook or by email
  ([`docs/alerts.md`](docs/alerts.md)).
- **Activity** — who changed what, and when: every change to the model and
  the setup, newest first, whichever way it was made (the web app, the agent
  in it, an AI assistant, the command line), with how many things were
  added, changed or removed and their names. Narrow it by person, by kind
  of thing or by name. Changes to the setup, and sign-ins, are an admin's
  to read ([`docs/activity.md`](docs/activity.md)).
- **Settings** — the one-time setup: users and their roles (admin, operator,
  viewer; every page needs sign-in — the first admin is made on the host with
  `plenum user add NAME --role admin`), acquisition nodes (the VOLTTRON hosts),
  credentials (device logins, encrypted and write-only; nodes fetch them with
  their own token — runbook §8.6), the model connection, owner.

Built with React; see `ui/README.md` to build or develop it (`pip install`
of a release includes the built app).

### The agent panel

Plenum is AI-native: the agent docked under every screen is how you load
things. Drop a file on it — a device list, an Archibus room export — and it
reads it, shows what it would build, takes your corrections, and builds when
you say **go**. A commit on any other turn is
refused and the agent asks for the go; dry runs, reads and explanations
need none. It drives the same tools as the CLI and the API. An admin
configures it in the app, under Settings › Model connection; or in the
environment of `plenum web`, which takes precedence:

```bash
# direct, or any host that speaks the Messages API
PLENUM_LLM_PROVIDER=anthropic
PLENUM_LLM_MODEL=claude-sonnet-4-5
ANTHROPIC_API_KEY=...
PLENUM_LLM_BASE_URL=https://...          # optional

# a Bedrock-compatible gateway (an enterprise "unified API", or AWS itself)
PLENUM_LLM_PROVIDER=bedrock
PLENUM_LLM_MODEL=us.anthropic.claude-sonnet-4-5
PLENUM_LLM_BASE_URL=https://gateway.example.edu/awsai   # omit for AWS
AWS_ACCESS_KEY_ID=... AWS_SECRET_ACCESS_KEY=... AWS_REGION=us-west-2
```

Unconfigured, the panel says what is missing and the rest of the app works.

## Devices, points and polling

The acquisition layer is three tables, layered the way BAS operators already think:
`connection` (a device the node reaches: `bacnet://host/deviceID`, or
`bacnet://routerIP/deviceID?dnet=N&dadr=MAC` behind a router) →
`connection_point` (what Learn found on it) → `point` (bound into the
model, under an equipment, with a topic). Each connection points at a
`tuning_profile` (named per kind — "30 s", "1 min", "5 min" — with the
kind's knobs); change the profile and every device on it follows. Devices
arrive from a device list:

```
name,address,group,vendor,model,notes
AH_1,bacnet://10.0.0.203/102501,AHU,Alerton,VIP-363-HOA,
AH_1_SF,bacnet://10.0.0.201/101003?dnet=1010&dadr=03,AHU,ABB,ACH580,behind the router
```

That is Plenum's format (`/api/connections/template.csv`). Drop an export
from your BAS on the agent instead and it maps the columns into that shape
— two common export layouts are recognized outright, anything else by a
column map the agent proposes from the header and you confirm. Then:

```bash
plenum node register node-1 --label "Pilot host" --host 10.0.0.5
plenum conn import node-1 devices.csv --prefix campus/bldg      # or drop the file on the agent
plenum conn learn campus/bldg/AH_1 --local-address 10.0.0.5/24   # read its object list
plenum edit create-equipment AH-1 --class brick:AHU --location 101 --connection AH_1 --commit
plenum edit bind-connection AH_1 AH-1 --commit                # every learned point, bound
```

The node fetches the resulting driver configs itself (`plenum-node-sync`,
runbook 8.9): a bound point reaches the node within two minutes. `plenum conn
export-config` writes the same configs as files, for a node with no route
to Plenum.

VOLTTRON's platform driver polls; its Postgres historian writes into
schema `volttron` of Plenum's own database (day-partitioned, a rolling
window — `plenum conn maintain` keeps it). `sample` is the view the rest
of Plenum reads; ClickHouse holds the history. `docs/runbook.md` §8 has the
node side.

## Using it from an agent

`plenum serve` runs the MCP server over stdio: one tool per command above,
plus the model as resources (`plenum://status`, `plenum://tree/{root}`,
`plenum://completeness/{site}`, `plenum://load-runs`, `plenum://checks`,
`plenum://vocabulary`, `plenum://mappings`, `plenum://proposals/{scope}`).
Loads are dry runs unless the agent passes `commit: true` — and over MCP a
commit is refused until an admin allows builds (`plenum mcp-builds on`, or
Settings; `docs/runbook.md` §6a). The server
subprocess does not inherit your shell, so give it the database URL. For
Claude Code, from the directory you work in:

```bash
claude mcp add plenum -e PLENUM_DATABASE_URL=postgresql://plenum@localhost:5432/plenum -- plenum serve
```

Any MCP client works the same way: command `plenum`, args `serve`, env
`PLENUM_DATABASE_URL` (or args `--database-url URL serve`).

An assistant that is not on the host connects to the web app at `/mcp`
with an access token a user makes under Settings (`Authorization: Bearer
plm_…`); it can do what that user's role can.
[`docs/connect-an-assistant.md`](docs/connect-an-assistant.md) is the
recipe for any client: Claude, ChatGPT, Codex, an editor's assistant or
your own agent.

Onboarding an export is then a conversation: the agent inspects the file,
proposes what each column is and what each room type means (from learned
aliases, the shipped vocabulary, value shape and the preset library), fills
the gaps with proposals of its own, presents the decisions in groups, builds
the mapping from what you confirmed, saves it by name, and loads. The same
steps are CLI commands:

```bash
plenum inspect rooms.csv
plenum propose-mapping rooms.csv --scope draft --source archibus
plenum proposals draft                         # review groups
plenum decide accept --group column_role:vocabulary:f02cd605 --scope draft
plenum decide correct --group room_class:vocabulary:62970979 --value '{"class": "rec:Lobby"}'
plenum build-mapping draft --name my-rooms --source archibus --file rooms.csv
plenum load-locations rooms.csv --mapping my-rooms
```

## What's here

| Path | What it is |
|---|---|
| `skills/` | Procedures an agent follows (`onboard-spatial` first); see `skills/README.md`. |
| `ui/` | The web app (React); `src/plenum/web.py` is the HTTP API it calls. |
| `src/plenum/db/migrations/` | The model. Plain SQL, forward-only, applied by `plenum migrate`. |
| `src/plenum/adapters/` | Spatial sources. `base.py` is the contract; `csv_locations.py` is the reference implementation; `mapped_csv.py` loads a vendor export (one row per room) through a TOML mapping; `enrich.py` adds attributes from a secondary source to entities that already exist; `loader.py` puts records into the model. |
| `src/plenum/connectors/` | Live sources. `bacnet_address.py` (the `bacnet://` URI), `bacnet_learn.py` (object list over bacpypes3), `device_list.py` (the device list and the export layouts mapped into it), `volttron.py` (driver/registry config export). `base.py` is the contract. |
| `src/plenum/ops/` | The service layer every surface calls: `core`, `edit`, `source`, `attributes`, `completeness`, `mechanical` and `utilities` (equipment, zones, loops, meters), `wiki`, `publish` (and `publish_mechanical`, `publish_utilities`), `stream` and `sampling` (point data), `quality`, `quality_rules`, `quality_fix` and `quality_checks` (the checks on it, findings and what was decided about them, sensitivity rules, device health, fills and exclusions with undo, saved custom checks written in the formula language of `plenum/formula.py`), `adjust`, `adjust_history` and `point_list` (a point's value adjusted and converted, samples already stored put right, every point in one list), `virtual`, `virtual_calc` and `virtual_template` (points worked out from other points by a formula, in the store, and one formula made on every equipment of a kind), `acquisition` (nodes, tuning, connections, learn, bind, export), `credentials` (the encrypted store, node tokens, audit), `users` (accounts, roles, sessions), `demo` (`plenum demo`: one made-up building in an empty Plenum), `backup` (`plenum backup` and `plenum restore`: the database to one checked `pg_dump` file and back, each run recorded as a job), `activity` (who changed what: it reads what the database's own triggers keep, migration 0064), `model_stamp` (a count of saved changes to the model, migration 0066, so that Home and Publish work out what is published once and keep it until the model changes), `diagnostics` and `jobs` (the install's own figures, kept each minute, their warning lines, and the scheduled work timing itself; `plenum/machine.py` reads a machine's processor, memory and disks). Dry run unless `commit=True`. |
| `src/plenum/web.py`, `cli.py`, `mcp_server.py`, `agent.py` | The four surfaces over `ops`: the HTTP API the web app calls, the command line, the MCP server an outside assistant connects to, and the agent in the web app. |
| `src/plenum/publish/` | The published tables (`design.py`: every table and column with the description a reader gets) and the ClickHouse client. |
| `src/plenum/help/` | The Help button's pages, one per screen. The agent reads them too. |
| `src/plenum/brick/` | Load the Brick release into the class table; SHACL-validate an export. |
| `src/plenum/export/brick.py` | Model → RDF/Turtle, for SHACL validation and Brick tooling. |
| `docs/` | Deployment, runbook, architecture, the published tables, requirements, plan, and a dated decisions log. [`docs/README.md`](docs/README.md) is the reading order. |
| `node/` | The two packages installed on a VOLTTRON node, released with Plenum under the same version number: `node/credentials` (`plenum-node-credentials`: a driver fetches a device login from Plenum, and `plenum-node-sync` keeps the node's device configs the ones Plenum wants) and `node/distech` (`plenum-node-distech`: the VOLTTRON driver for Distech ECLYPSE controllers over REST). |
| `contrib/` | The BACnet proxy's static-routes change as a patch (also published as a build: `plenum-project/plenum-node-bacnet`). |
| `tests/` | `pytest`, against a throwaway Postgres (`CONTRIBUTING.md`). |
| `examples/` | Sample inputs that run end to end, including an Archibus-shaped export and its mapping. |

## The model, briefly

Every modeled thing is an `entity` with a class from the Brick release.
Locations use the RealEstateCore classes Brick bundles — `rec:Site` (a piece
of land with buildings: a campus, or a single-building site) → `rec:Building`
→ `rec:Level` → `rec:Room` and ~90 room types — because Brick 1.4+ deprecates
its own location classes in favor of them. Groupings above the tree
(`rec:Portfolio`, `rec:Campus`) are collection entities with `rec:includes` edges. Classes are loaded
from the release by `plenum brick-load`, never typed by hand. Around an entity:

- `identifier` — what each external system calls it. One entity, many identities.
- `attribute` — a fact with provenance: source, reference, confidence, timestamp.
  `attribute_current` picks the best value per key.
- `tag` — Haystack marker and value tags.
- `relationship` — Brick edges: `feeds`, `hasPoint`, `hasLocation`, ...
- `location` — the one structural relationship, containment, as `parent_id`,
  because every query walks it. `location_ancestor` is the derived closure.
- `load_run` — every load from a source. An identifier the source stops
  listing is flagged `missing_since` and shows in `missing_from_source`;
  nothing is deleted by a load.
- `equipment` and `point` — subtypes of entity (Brick classes), `point`
  carrying its `connection_point`, topic, kind, unit; `acquisition_node`,
  `connection`, `connection_point`, `tuning_profile` — the acquisition side;
  schema `volttron` — the historian's tables, with `sample` as the view.

Site-specific anything — adapters for a particular CMMS, point lists, network
details — lives outside this repository. The core never knows which site it is
running at.

## Contributing

Contributions are welcome, especially adapters and connectors for systems you
run. Read [`CONTRIBUTING.md`](CONTRIBUTING.md) first; the contracts in
`adapters/base.py` and `connectors/base.py` are what a contribution implements.

## License

Apache 2.0. See [`LICENSE`](LICENSE).
