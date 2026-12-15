# Plan

Status: a working plan, kept as a record (see `docs/README.md`). Phases are
sequential; each ends with a checkable deliverable and may be the last one
built. Requirement ids refer to
`requirements.md`.

## Phase 0 — Foundations (done)

Repository, license, package layout, CI, core model migration, CSV spatial
adapter, loader, Brick export, connector interface draft, architecture and
decisions docs.

**Done when:** `plenum migrate && plenum load-locations examples/locations.csv
&& plenum export-brick` runs in CI against Postgres 16. ✔ 2026-11-01.

## Phase 1 — Spatial shell

Covers R-1 to R-5, R-14, R-15, R-16, N-4, N-5.

1. Accept the owner's actual space-management export. Add a column-mapping
   layer to the CSV adapter so an Archibus (or any) export loads without
   reshaping the file by hand; the mapping is a small config file per source.
   ✔ 2026-11-02 (`--mapping`, TOML; a real 755-room Archibus export loads,
   exports and validates clean; reload is an update).
2. Change detection on reload (R-4): report new / updated / missing; missing
   are flagged, not deleted. ✔ 2026-11-02 (`load_run` per load; identifiers
   the source stops listing get `missing_since`; `missing_from_source` view;
   reinstated on reappearance; `updated` means something actually changed).
3. Secondary-source attributes (R-5): a manual-entry path for heights and
   design values, recorded with provenance alongside the primary source.
   ✔ 2026-11-02 (`plenum load-attributes FILE --mapping`: an enrichment load
   matches rows to existing entities by a named source's identifier and
   records attributes under its own source, confidence and per-row
   reference — a drawing takeoff, a BIM schedule, a document-corpus
   extraction or a hand-typed sheet all go the same way; unmatched rows
   reported, nothing created).
4. SHACL validation of the export (R-16) in the test suite, against the
   Brick release shapes. ✔ 2026-11-02 (`plenum validate-brick`; classes now
   loaded from the release by `plenum brick-load`; locations on REC classes).
5. UX doc: the operator workflow (stage-gated onboarding, discovery inbox,
   review queue, completeness report) and the tables it implies. Design
   only; screens are Phase 5. ✔ 2026-11-02 (`docs/operator-workflow.md`:
   six stages per site with a `site_stage` row each; `discovery_item`
   inbox; `proposal` rows as the decision log, reviewed in groups;
   `alias` dictionary; completeness checks as a code registry with
   blocking/advisory severity; CLI names for all of it).

(The first ClickHouse publish was here; moved to Phase 2, where meters give
`dim_*` a consumer. Nothing reads a location dimension on its own.)

**Done when:** a real space-management export for one building loads;
every room has a level and building; the completeness query lists rooms
missing height; a secondary source fills some of them with provenance; the
Brick export validates; a second load reports the diff and flags what
disappeared. ✔ 2026-11-02.

## Phase 1.5 — The modeler: the agent surface over the spatial shell

Covers R-28, R-30, R-31, N-10. Decided 2026-11-03: an agent is how Plenum
is built out, so the agent surface comes before the next connector, while
the only thing to drive is the spatial shell and the design can be checked
against a real export. Design in `model-building.md`.

1. Service layer: every Phase 0–1 operation (migrate, brick-load, load
   locations/attributes, export, validate, completeness) as a function
   returning structured results with population counts; the CLI becomes a
   front on it. No behavior change. ✔ 2026-11-03 (`plenum.ops`: loads
   dry-run by default with `commit=`, `Count(have, population)` on every
   load and check, the spatial completeness registry (six checks, blocking
   first, each naming the source that closes it), `tree` with provenance,
   `validate-brick` straight from the database; CLI gains `--json`,
   `--dry-run`, `completeness`, `tree`).
2. MCP server (`plenum serve`, stdio): one tool per operation, the model as
   resources (tree, load runs, completeness, source mappings).
   ✔ 2026-11-03 (`plenum.mcp_server` on the official `mcp` SDK 2.x; eleven
   tools with read/write annotations, seven resources, server instructions
   carrying the operation contract; anticipated failures — missing file or
   site, no database URL — return their reason to the agent; driven end to
   end over stdio from a separate client process. Source mappings as a
   resource wait on step 3, which creates them).
3. Source inspection: `inspect_source` (sniff a file: header row, columns,
   sample values, distinct counts) and `propose_mapping` (column roles →
   hierarchy → vocabulary, returned as a mapping the agent presents and the
   operator confirms; the confirmed mapping is saved as TOML). `proposal`
   and `alias` tables from `operator-workflow.md` land here (migration
   0006), since vocabulary proposals are the first proposals.
   ✔ 2026-11-03 (option 3, "both": Plenum classifies from learned aliases,
   the shipped vocabulary, value shape and preset fingerprints and returns
   what it could not; the agent fills the rest with `propose`, method
   `agent`, capped below auto-apply. `decide` records the operator's call
   per group and teaches the alias table; `build_mapping` assembles the
   TOML the adapter already reads — an accepted preset wins — and saves it
   by name; loads take a mapping name. On the sample Archibus room export:
   15 of 18 columns and 13 of 13 room-type values classified by Plenum,
   3 columns left for the agent, and the built mapping loads identically
   to the hand-written one.)
4. First skill: spatial onboarding — the procedure an agent follows from
   "here is an export" to a validated, loaded site with the completeness
   report, every decision confirmed by the operator.
   ✔ 2026-11-03 (`skills/onboard-spatial/SKILL.md`: seven steps, the
   column-role table the agent fills gaps from, how to present groups, what
   it never does; plus a `vocabulary` tool/resource so agent proposals use
   real space-type codes and REC classes, never invented ones).
5. Agent-surface test: in CI, an agent task against the synthetic examples
   must reach a validated load; the number of operator decisions is
   reported. ✔ 2026-11-03, scripted (`tests/test_agent_surface.py`: a
   scripted agent follows `onboard-spatial` through the MCP server for
   both Archibus exports — inspect, propose, fill gaps, decide, build,
   load, report — asserting the end state and printing the decision count:
   28 for two exports; a second draft of the same export costs 0). A
   model-driven run in CI stays open (needs a key secret and a cost per
   run). Follow-up found by the test: the mapping builder cannot express
   the buildings preset's placeholder exclusions (`exclude`) or the
   leasehold-as-own-site rule, so a built buildings mapping creates one
   location more than the preset; `build_mapping` needs an exclusions
   decision and a site-rule decision before it replaces that preset.
6. **The first screens** (the UI track, see below): `plenum web` — an
   HTTP API over the service layer and a React app it serves — with the
   tree, the completeness report and the review queue.
   ✔ 2026-11-03 (`plenum.web`: FastAPI, 20 routes, every one a call into
   `plenum.ops`, dry-run default, anticipated failures as 400 with the
   reason; `ui/`: Tree with provenance per attribute, Completeness with
   gap/population bars and what closes each gap, Review with j/k/a/c/r
   keys and corrections picked from the vocabulary, Onboard a source
   end to end. Build output is not committed; CI builds it.)
7. **Agent panel**: the in-process agent (API path) beside the screens;
   the MCP path keeps working unchanged and the screens show its work too.
   ✔ 2026-11-03 (`plenum.agent`: the MCP server's own tool list run
   in-process through the Anthropic SDK — direct or Bedrock-compatible
   gateway, environment-configured; a plain tool loop streamed as
   server-sent events; `commit: true` refused unless allowed, so the agent
   proposes and the operator commits from the screen. Panel on every page;
   screens refetch when the agent writes. Verified with a scripted model
   in a real browser: the agent's proposals appear in Review mid-turn.)

**Done when:** from a fresh database, an agent in Claude Code onboards the
Archibus buildings and rooms exports end to end through the MCP server
with no hand-written mapping, every fact traceable to a confirmed
proposal, and the completeness report matching the CLI's; and the same
run is visible and decidable in the screens.

## The UI track

Decided 2026-11-03 (correcting the morning's reading): agent-first does
not mean screens last. The modeler is a screen with an agent in it, and every
tier gets its screen when the tier lands:

| phase | screens |
|---|---|
| 1.5 | tree with provenance; completeness; review queue; source onboarding (file → roles and room types as an editable table → build); agent panel |
| 2 | meters: hierarchy and building links; load-run history and diffs |
| 3 | the model-builder canvas: terminals, AHUs, rooms; bind by drag or by selecting two; the queue at volume |
| 4 | Connections: sources by type or by site/building; discover, adopt, test, health |
| 0.8.0 | Mechanical: equipment built top-down by what feeds what (plant → parts → air handlers → terminal units → spaces), *Fed by* / *Feeds* on every node, a Spaces pane to say what an equipment feeds. 0.8.1: Brick's loops and systems (what an equipment is fed with) under the equipment tree, and a space feeding equipment (exhaust and return boxes). 0.8.2: the two lists as tabs, the explaining text moved into a Help button whose text the agent answers from too. 0.8.3: a building on every equipment, loop and system (names repeat across buildings), and Spatial without equipment in its tree. 0.8.4: points dragged from a controller onto equipment or a space, each named from Brick's point classes as it lands, the name remembered per device name; and the logo. 0.8.5: all points are added in Mechanical (a Spaces tab, and rooms under the equipment that feeds them, take points), an equipment's point can say which room it is in, and the agent panel shows only what the agent says. 0.8.6: points listed in the tree under their equipment or space, a point's name, qualifier and unit changed from its own details, and the product named Plenum in the tab and sidebar. 0.9.0: the line diagram — the same equipment and feeds links drawn top-down, generated from the model each time, read-only (React Flow + elkjs). 0.9.1: the product named Plenum GDF where it is shown. 0.9.2: the diagram draws everything in grey, or one chosen loop alone in its colour. 0.10.0: the diagram is editable — feeds links drawn and removed on it, and a moved box stays (saved per picture). 0.11.0: Utilities — meters, submeters and what they measure on the same canvas, meter ID and utility account, virtual mark, owner-added equipment types. 0.11.1: Historian ID on equipment and meters — the record id in the system that holds its history today. 0.11.5: the exhaust side shown from the fan down, a name search over the equipment, and a second click deselects. 0.11.6: agents look the mechanical model up (loops and systems, equipment by name or class, one equipment) instead of reading it whole; Mechanical is worked one building at a time. 0.12.1: the Brick check on the Completeness page, each finding with *Approve deviation* (a reason; an operator's), and the approved deviations listed with who and when. Next: linking by drawing on the diagram, with saved positions; templates; the agent matching points; then Utilities on the same canvas, with computed values (unit conversion, scaling, virtual points and meters) designed there |

Stack (decided 2026-11-03): React + Vite + TypeScript in `ui/`, built to
static files the Python process serves (`plenum web`, FastAPI over
`plenum.ops`). One install for the operator; a Node build for contributors.
Four fronts on one service layer: CLI, MCP server, HTTP API, in-process
agent — all thin.

Diagram library (noted 2026-11-06; in use from 0.9.0, Mechanical):
React Flow (`@xyflow/react`, MIT) with
elkjs (Eclipse Layout Kernel) for automatic layout is the library for the
generated single-line diagrams in Utilities and Mechanical (utility
flow, central chilled-water plant). Not for the tree's drag-a-point pane,
which is plain drag-and-drop.

### First-run findings (2026-11-03, the operator's first install on the pilot host)

Fixed the same day: no way to get a file to the host from the browser
(drop zone + `/api/upload`, `PLENUM_UPLOAD_DIR`); "scope" and "source
system" unexplained, and the source field prefilled with one site's product
(labels, help text, scope from the filename, empty source); the agent panel
telling the *user* to edit server config (now "ask whoever runs Plenum");
`brickschema` an optional extra the runbook forgot (now core); the runbook
missing `pg_createcluster`, the `sh`-login `set -e` trap, and the
no-tunnel case (Caddy on 443).

Also fixed the same day, at the operator's request: the model connection
is set from a Settings screen (provider, model, base URL, keys, "test
connection"), written to an app-owned 0600 secrets file and never echoed
back; server environment values take precedence and show as such. The same
pattern will carry connector credentials in Phase 2.

Later the same day, from using it: the agent now **recommends inline** —
after Propose, the unclassified columns' dropdowns come pre-filled with
the agent's pick and a one-line reason (`/api/agent/recommend-roles`, one
structured model call; the operator still clicks "Propose these"), which
is where the recommendation belongs rather than in the chat panel. The
panel sends **screen context** with each message (page, file, draft name,
the group under the cursor) so "this" means what is on screen. And the
mapping builder places an `attribute` column on the level it is constant
within — an address on a rooms export lands on the building, not on every
room — when the column is filled on a majority of rows; the tool
descriptions now say so, since the agent had to tell the operator it
"hadn't confirmed" where attributes land.

Still open from the same session: no login (proxy auth for the pilot; a
real one later — the Settings screen makes this more pressing); the agent
can only read files on the host (a message attachment in the panel); a
"what to do next" line on the empty Tree; the same inline recommendation
in Review's correct dropdown.

### First-use findings (2026-11-03 evening, the full portfolio loaded)

The operator loaded the real buildings export through the app: 760
locations (518 buildings, 242 sites), the Leaseholds collection,
completeness passes. Then he looked at the Tree. In order:

1. **Sites must be the owner's grouping** (decision above). Rebuild the
   buildings preset: OLA → a site named Leaseholds; drop the `[[collection]]`
   block; keep every building's source site code as an attribute.
2. **Editing in the Tree**: rename a site or building; move a building to
   another site (pick from a list, drag later); new site; merge sites. All
   as proposals-accepted-by-the-operator with `source_system = operator`,
   surviving reloads; the Tree detail pane shows "named by operator;
   Archibus says MC". This is the first edit surface and the pattern
   for every later one (equipment → room, point → equipment).
3. **Tree row cleanup**: no child count beside the name (it read as part of
   "Site 71"); counts go in the detail pane. Site names from the code until
   renamed — so after (2) the first thing an operator does is rename MC to
   Main Campus, and that should feel like one click.
4. **Onboarding state must survive navigation**: going to Review and back
   blanked the page, so section 3 (Build) was unreachable from the screen
   and the operator finished from the CLI. Keep the draft in the URL
   (`/onboard/<scope>`) and restore from the server; Review's "Build the
   mapping" link goes there.
5. **Lead with the preset when one fits**: "this looks like an Archibus
   buildings export — use the preset?" above the column table, not a
   4-of-9 group buried in Review.
6. Readable draft names (`buildings-nov-03`, not the export's timestamp
   string); re-Propose reuses the draft instead of making `-2`.
7. "Set by the server" should name the file that set it; the operator lost
   twenty minutes to a stale `plenum.env` overriding Settings silently.

Order for the next session: 1 → 3 → 2 (rename + move + new site) → 4 → 5
→ 6 → 7, then the rooms export end to end through the screen only.

2026-11-06: items 5–7 were overtaken by the scoped load (decisions
2026-11-06, "loading starts from the tree"): *Load a file…* on a tree node
→ `/load?under=` → one statement and a Load button (`quick_load`). The
long form at /onboard remains for the first-ever load and the agent.

Item 2, the model and operations half, ✔ 2026-11-05: migration 0007
(origin / name_origin / parent_origin, the source's last name and
placement on the identifier row, `operator_edit`, `location_visible`);
`plenum.ops.edit` — rename, move, create, remove, restore, removed — as
MCP tools, `/api/edit`, and `plenum edit`; the loader keeps operator
values on reload and raises `source_name` / `source_parent` proposals
when the source disagrees; `decide` applies them. The screen half ✔ the same day: an edit bar
above the detail pane, scoped to the selection (Rename, Move to… with a
parent picker one tier up, New level/room/building, Remove with the dry
run's descendant count as the confirmation, New site, Removed (n) →
Restore); the detail pane says "named by the operator; archibus says MC"
/ "placed here by the operator; archibus puts it under SOUTH" and lists
the operator's edits. Item 3 with it: the child count is off the tree row
(the detail pane has it). Drag-and-drop stays later.

Added 2026-11-05, ahead of the list: **a class icon on every Tree row**
(and in the detail header). The REC class picks the icon — site, building
and hospital, level, then the room subtypes a hospital export produces
(OR, treatment, radiology, pharmacy, lab, mechanical, electrical, data,
office, conference, corridor, storage ...) — with a fallback by tier for
classes without one. `lucide-react`; the map is `ui/src/icons.tsx`. ✔ same
day. An origin marker (source / operator / operator-removed, decisions
2026-11-04) joins the icon once that state exists.

## Phase 2 — First connector: the existing historian, meters first

Covers R-6 to R-9, R-13, R-17, R-25, R-27.

1. `equipment`, `point`, `meter` subtype tables; `meter_building` junction;
   `parent_meter` hierarchy (migration 0007).
2. A historian connector over the Haystack API: discover meter equips and
   points, `hisRead` with a per-point watermark into a staging table.
3. Cleaning pass, first cut (R-24): unit normalization, duplicate drop,
   stable id attached.
4. Publish step, first cut (R-25–R-27): the model tables of `publish.md`
   (2026-11-16; they supersede the `dim_location` / `dim_meter` named here
   before) and meter time-series to ClickHouse. ClickHouse-specific code
   isolated in one module. Transport for the model: Plenum writes (2026-11-16);
   a pull or a change stream is a mirror, and a person publishes. For
   time-series the options noted 2026-11-06 stand, chosen at that step:
   ClickHouse reading Postgres directly through its built-in PostgreSQL
   table engine (nothing new to run), or PeerDB for streaming
   change-data-capture (AGPL-3.0, run unmodified as a separate service).
5. Parallel run against the existing push for 30 days; comparison script.

**Done when:** every meter at the pilot site is in the model with its
building(s) and hierarchy; meter history flows historian → Postgres →
ClickHouse continuously; row counts and values match the existing path
within tolerance; a consumer can answer "what is downstream of this meter"
from ClickHouse alone.

## Phase 3 — BMS points through the same connector; alias loop

Covers R-19 to R-23.

1. Extend the historian connector to AHUs and terminals; relationships from
   the historian's refs where they exist.
2. Alias dictionary and proposal engine (R-20): exact → normalized → fuzzy;
   confirmation recorded; auto-apply threshold.
3. Relationship proposals (R-21) from naming and the historian's topology.
4. Completeness report (R-23) as a CLI command.
5. Publish `dim_point` and the edge/closure tables.

**Done when:** one building's AHUs and terminals are mapped through the
alias loop with the dictionary visibly improving across buildings; the
completeness report is empty for that building; "what feeds this room"
answers from ClickHouse.

## Phase 4 — Live acquisition: VOLTTRON acquires, Plenum models

Covers R-6, R-10, N-2, N-3, N-6.

Preferred path (decided 2026-11-02, subject to the gate below): Eclipse
VOLTTRON is the acquisition layer. Its platform driver polls controllers
through its maintained BACnet driver plus a small Distech Eclypse REST
driver we write against `volttron-lib-base-driver`; its Postgres historian
lands raw `topics`/`data` rows; Plenum's VOLTTRON connector reads those rows
as its sample source, exactly as the historian connector reads the historian.
Everything above the raw row — model, cleaning, provenance, publish — is
Plenum's and unchanged.

1. **Gate: the acquisition spike**, in three parts.
   (a) Mechanics — install, source read, discovery path, config-store and
   RPC surface. ✔ 2026-11-02 (findings in `decisions.md`; the BACnet
   discovery and adoption contract for the Connections view is settled).
   (b) Live BACnet — directed Who-Is to every controller in one building,
   object lists, a device config and registry in the config store, polling
   on the bus. ✔ 2026-11-03 against the Distech building (every controller
   answered; BatchRead/RPM works) after a small patch to
   `protocol-proxy-bacnet` (bacpypes3 waits for an I-Am that does not
   cross a subnet). The patch is carried as a fork under `plenum-project`,
   pinned on the node, with the upstream PR open (decided 2026-11-06).
   (c) Distech REST driver for VOLTTRON against `volttron-lib-base-driver`
   (REST, no network discovery, the smaller job), run beside (b). Question
   answered by (b)+(c): does going through VOLTTRON lose anything we'd have
   kept calling the APIs directly (status flags, structure, timestamps,
   batching, rate control)?
2. If the gate passes: the acquisition model and VOLTTRON wiring. ✔
   2026-11-06, migration 0011 (decisions.md): node /
   connection / connection_point (0014 folded the network into the
   connection's `bacnet://` address), equipment and point subtypes, the
   historian's tables in schema `volttron` of Plenum's database
   (partitioned by day), `sample` as the one view over them, `plenum conn`
   (import a historian's connector export, learn, bind, export the platform
   driver's configs). The Connections page and the tree's right pane
   (connections → learned points → drag onto equipment or a room), and
   equipment and points in the Tree: ✔ same day (0.2.1, migration 0012).
   First live learn ✔ 2026-11-07 (0.2.3). Data sources page with tuning
   profiles, the workflow dropdown and nodes in Settings ✔ 2026-11-07
   (0.3.0, migration 0013). Agent-window imports — files dropped into the
   agent, built on the operator's go — ✔ 2026-11-07 (0.3.1). Next: the
   historian install on the pilot host (runbook §8), then pilot 1 at scale.
3. If the gate fails: fall back to Plenum's own connectors — Distech REST
   reusing the proven client, BACnet/IP on bacpypes3/BAC0 with per-device
   rate limits and ReadPropertyMultiple batching from the first commit.
4. Connector conformance suite, run in CI against a BACnet simulator,
   either way.
5. Soak: one building, 30 days, compared with the historian.

### The pilot buildings (the operator, 2026-11-05; order swapped 2026-11-06)

Plenum is developed against two buildings in sequence, each taken from
spatial shell to live points before the next starts:

1. **Pilot 1 — all BACnet, with Modbus intermixed, over VOLTTRON's own
   drivers.** Spatial shell through the screens (done 2026-11-06 for both
   pilot buildings), then every controller through the stock BACnet
   driver: one IP network, several MS/TP trunks behind routers, a dozen
   vendors, some Modbus (a VOLTTRON driver exists). Nothing is built for
   it, so it proves Plenum's side — connections, learn, bind, the
   Connections page, the historian-in-our-Postgres design — against the
   hardest mix first. Reach from the pilot host was confirmed 2026-11-06:
   every IP device answers a directed read; the routed trunks are the
   open item.
2. **Pilot 2 — every controller over Distech REST.** One protocol, one
   vendor; the `volttron-lib-distech-driver` (0.1, one controller
   polling) is finished against it. The BACnet spike (gate part (b))
   ran against this building's controllers. Plenum 0.6.0 / driver 0.2.0
   (2026-11-09): v1/v2 detection, Learn, export, logins from the
   credential store, status flags in `sample`; the operator adds the
   controllers.
3. **Pilot 3 — the same, from separate VOLTTRON nodes on separate VMs.**
   Pilots 1 and 2 run on the Plenum host. Pilot 3 moves acquisition to
   nodes of its own and proves the cluster shape: one Plenum, N nodes.

Phase 2's meters come after pilot 1 (leapfrogged 2026-11-06); pilot 1 is
where the connector conformance suite earns its keep; pilot 3 is where
the N-node path is exercised for real. Which buildings these are is
pilot-site context, kept out of the repo.

### Scale: one Plenum, N acquisition nodes (decided 2026-11-05)

The shape is a familiar one, one server for many sites, with a
cluster as the growth path — but without a cluster protocol, because the
nodes only acquire and Plenum is the one system.

- An **acquisition node** is a VOLTTRON instance: a host, a historian
  connection, the stacks it runs. Every connection (a BACnet device, a
  REST controller, a Modbus device) belongs to one node. The first node is
  the Plenum host itself; a node on another VM is one more historian
  connection string and one more watermark. Nodes are independent and
  know nothing of each other; one can be rebuilt from the registry CSV
  Plenum generates.
- A **BACnet network** is one stack: a local IP and port, serving a set
  of routers and devices. The limit is per stack, not per server (one
  invoke-ID space per peer, one process parsing every APDU; any
  single-process BACnet stack has the same ceiling), so a node runs as many stacks as its
  buildings need — one VOLTTRON BACnet proxy per network, on its own
  port or IP alias — and devices are assigned to one. Directed Who-Is and
  reads work from any client port; only broadcast discovery cares about
  47808, and Plenum does not use it.
- **Identity is Plenum's.** A node's topic is a string on that node;
  Plenum maps it to a point entity whose id is unique across the
  portfolio, so nodes never coordinate and samples from every node land
  in one `sample` table on publish.
- **No failover.** A node that is down leaves a gap, visible as a
  watermark that stops advancing. Two nodes never poll the same device.
- The real ceiling is the field side — MS/TP trunks behind the routers
  and the routers' own throughput — which no server-side change moves.
  REST connectors (Distech) sidestep it.

Phase 4 item 2 is written N-node from the first commit (migration 0011):
`acquisition_node`, `connection`; every node's historian writes
to the one database, and `node_status` is the per-node health.

### Systems that publish their data: MQTT (direction 2026-12-11)

A system that already collects its own points, a building automation
station or supervisor for one, is not connected by a module written for
that product. It publishes to an MQTT broker and Plenum subscribes: the
system calls out, nothing connects into it, and the same source serves
every product that can publish. This replaces the placeholder kind for a
station-side JSON module that 0.30.9 removed; nothing was ever built on
it. Plenum as a subscriber to a site's broker is built (0.31.0,
`data-integration.md`, MQTT sources), and so is a broker of Plenum's own
for a site that has none (0.32.0: a standard Mosquitto that Plenum runs;
`data-integration.md`, Plenum's broker).

A station that already runs a Haystack service is a second route
(0.34.0, `data-integration.md`, Haystack sources): Plenum signs in and
reads its stored history, with nothing installed or set up to publish on
the station. It is for sites that have that service today; publishing
stays the route recommended for new setups.

**Done when:** the soak runs 30 days on one building with no controller
degradation and no unplanned restart; values and status match the existing
historian; the acquisition path is documented well enough for a second site
to repeat it.

## Phase 5 — Operations

Covers R-29.

1. Health and lag metrics, in the screens and exportable to the owner's
   monitoring.
2. Runbook: install, service unit, backup, upgrade. ✔ 2026-11-03 first cut
   (`docs/runbook.md`; a tag on GitHub builds the wheel with the UI inside
   and attaches it to the release — `release.yml`).

(Screens are no longer a phase of their own; see "The UI track".)

**Done when:** a site can be onboarded end to end without touching SQL, by
an agent or by hand, and a 10^4-proposal review is done in a session.

## The road to version 1 (the operator, 2026-11-10)

In this order. Each step is the test of the ones before it.

1. **Utilities** on the diagram's canvas — done (0.10.0 the editable
   diagram, 0.11.0 meters, 0.11.1 Historian ID).
2. **One complete building, no points** — the pilot building: floors, rooms,
   equipment, what feeds what, loops, meters. Mechanical and utilities are
   built by two people at once. Built to find what does not work.
3. **Vet it, then publish it.** Publish is by layer (spaces; equipment with
   its links and loops; meters) and by building, with the building's gaps
   shown first, counted against the whole building. What is published
   carries each equipment's Historian ID, so the model joins the time
   series already in the read store. This closes a present gap downstream:
   which air handler feeds which room.
4. **A first pass on the interface**, from what building the pilot building showed.
5. **The rest of the campus**, building by building, each published when
   vetted.
6. **Points, as its own focus**: adding them at scale, and duplication — the
   same point set on two hundred terminal units (templates). Computed values
   are designed here, since they are arithmetic on points: unit conversion,
   scaling, virtual points and virtual meters. A point keeps its earlier
   source and the dates it applied, so a building can move from the
   existing historian to direct acquisition as one continuous series.
   - *Formulas, not programs,* for computed values: a small language that
     can only do arithmetic over points, typed in the browser.
   - *Scripts for the one-offs* (an odd export, a source to reshape) are
     files on the Plenum host, reviewed like code; a page lists them, runs
     the ones an admin chooses and shows their output and history. No
     free-form Python typed into a web page: that is remote code execution
     by design.
7. **The end game**: a final interface pass, the open items, the package
   rename to `plenum-gdf` and the name checks, the security review, then
   the release.

### Security

The operator's requirement, 2026-11-10: best practice, and secure. Two
halves, because they catch different things.

- **On every change, automated** (in CI from 2026-11-10; `SECURITY.md`):
  static analysis (`ruff` `S` rules), `pip-audit`, `npm audit`,
  `detect-secrets`. Every pull request says what it exposes and which test
  covers it.
- **Before release, a review** by someone who did not write the code: a
  threat model; every route checked for the role it requires; sign-in and
  sessions, stored credentials and the master key, the agent's tools, file
  uploads, the SQL layer; the running app probed for injection, cross-site
  scripting and cross-site request forgery. A hospital deployment also gets
  the institution's own scan.
- **The MCP endpoint over HTTP has a sign-in** (0.13.0, 2026-11-13; it had
  none and was kept to the host). It is the web app's `/mcp`: every call
  carries a user's access token, the user's role decides what it may call,
  and a file argument is held to the uploads folder. Still for the review:
  the browser sign-in the MCP standard specifies (OAuth), built on the same
  tokens, which needs a certificate clients trust. Over stdio the caller is
  whoever holds the database URL, builds are off until an admin allows them
  (0.11.2), and file arguments are the paths the person running the client
  can already read.

## Out of scope for 1.0

COV subscription (R-11), controller writes (R-12), virtual points beyond
meter totals (R-18 partial), drawing ASHRAE 223 connections by hand (223 beside Brick is in 0.36.0, and reading a complete 223 file in is in 0.39.0: `ashrae-223.md`).

## Open questions

None open. (The question that stood here, about a connector to the first
owner's existing historian, closed when Phase 4 took live data straight
from the devices.)
