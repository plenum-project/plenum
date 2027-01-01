# Decisions

A dated log of design decisions, newest last. Each entry says what was
decided and why, briefly. A decision is changed by a new entry, not by
editing an old one. `architecture.md` is the current state; this is how it
got there.

## 2026-10-29

- **A service, not a Postgres extension.** The ingest layer is an ordinary
  process that writes to Postgres over a client connection. Protocol stacks,
  sockets and retries don't belong inside the database engine. Extensions
  (TimescaleDB, pg_cron) may be used, not written.
- **Pluggable connectors from day one.** One contract (`discover`, `read`,
  `health`; `subscribe` and `write` later), one normalized sample record,
  third-party connectors found via Python entry points. Stability of that
  contract is the main promise the project makes.
- **Learned alias dictionary with a human in the loop.** `zt` → zone air
  temperature sensor, scoped by equipment type, confirmed by a person,
  auto-applied above a confidence threshold, every confirmation logged.
- **Onboarding is top-down.** Plant → air handling → major equipment →
  terminals → zones/rooms, because that is the dependency order of the
  Brick reference graph; children arrive when their parents exist.
- **Brick is the ontology, Haystack tags are the field vocabulary.** Brick
  for classes and relationships (SHACL-validatable, exportable); Haystack
  for what the field actually tags and what vendor APIs emit. A maintained
  crosswalk between them. ASHRAE 223 is the migration target to watch,
  not build on.
- **Open source, Apache 2.0.** Permissive so vendors and integrators can
  write connectors. Fine if the maintainer is the only contributor; it
  serves the first deployment regardless.

## 2026-10-30

- **Spatial shell first.** Load everything the space-management system
  knows (sites, buildings, floors, rooms, areas, heights, types) before any
  live ingest. Useful under any ingest outcome; fixes room mapping by
  construction; gives every later tier a fixed thing to attach to.
- **Every attribute carries provenance.** Source, reference, confidence,
  timestamp. Gaps are a query; completeness is reportable; the per-entity
  "every fact cited" page comes for free.
- **Postgres is the build side; the OLAP store is the only read side.**
  Consumers (agents, analysts) query ClickHouse only. Postgres holds the
  model and a days-long cleaning buffer. Dimensions publish as flattened,
  versioned snapshots; time-series by watermark.
- **Utility, weather and sustainability data follow the same rule.**
  Everything a consumer reasons over lands in the OLAP store. Facts that
  are already clean (monthly billing) may go there directly; the *model*
  (`dim_meter`, meter-to-building, sub-meter hierarchy) is built in
  Postgres and published.
- **Prove ingest before investing in the transition** — then reversed to
  spatial first, because the spatial shell pays off whether or not live
  ingest ever lands, and the BACnet question is a port request, not a risk.
- **VOLTTRON not adopted.** Borrow the proxy-agent and registry-file
  patterns; implement on bacpypes3/BAC0 directly.
- **Source-agnostic spatial model.** One generic `location` tree with Brick
  location types, a separate `identifier` table for external ids, core vs
  extensible attributes, a seeded space-type vocabulary. Archibus is one
  adapter; CSV is the reference adapter and keeps the core honest.
- **Brick-modeled means exportable.** Tables export to RDF; SHACL validates
  it; the ClickHouse publish is a projection of that graph.
- **Existing historian becomes the first connector.** Pull from it
  over the Haystack API (watermark `hisRead`), don't modify its push.
  Meters first: small, known-messy, unblocks `dim_meter` and utility
  analytics. Run both paths in parallel; cut over per subset.
- **Distech REST before BACnet.** Richer structure, client already proven,
  and the owner avoids BACnet where possible. BACnet is the connector for
  everything else, not the default.

## 2026-10-31

- **UI shape.** Generated admin (Django-admin / Directus class) over the
  Postgres schema for the model browser and CRUD; hand-built only for the
  stage-gated onboarding wizard, the keyboard-driven review queue, and the
  live-value preview. Chat (an MCP server over the build-side service) is a
  good surface for setup and orchestration, a bad one for reviewing
  thousands of proposals.
- **Knowledge graph = the relationship tables.** The agent consumes edges
  and a precomputed closure in the OLAP store; the diagram is the human
  verification layer. Same edges, two consumers. No graph database.
- **Vocabulary.** "Grounded Data Foundation" replaces IDL; "building
  intelligence engineering" / "Building Data Platform Engineer" replace
  MSI-framing.

## 2026-11-01

- **Name: Plenum.** Org `plenum-project`, repo `plenum`, package `plenum`.
  Named for the ingest function, not the foundation.
- **Scope = connectors + modeler + publish.** Compared with the historian in use: its database
  → Postgres, its rules and views → the existing analytics stack, its push to the store →
  the publish step. Only connectors and the modeler are new.
- **Not adapted from Home Assistant.** Its playbook (integration contract,
  discovery inbox, config flows, quality tiers) transfers; its core (live
  state machine for one house) does not.
- **Archibus adapter = the CSV adapter.** The first owner's spatial data arrives as
  CSV exports from the Archibus site; there is no API path today. The only
  work is a column mapping.
- **Decisions live here, not in any one site's plan**, until the project is
  further along.

## 2026-11-02

- **Requirements and plan accepted as drafts** (`requirements.md`,
  `plan.md`); adjust along the way rather than perfect up front.
- **Don't reinvent the wheel.** Standing rule, now in CONTRIBUTING: use the
  standard or the maintained library wherever one answers the question —
  Brick, Haystack defs, QUDT, `brickschema`, `phable`, `bacpypes3`/`BAC0`.
  Consequence for the scaffold: the hand-typed `brick_class` seed in
  migration 0001 is replaced by loading the Brick release through
  `brickschema`; SHACL validation uses `brickschema`/`pyshacl`. The plain-SQL
  migration runner stays: 40 lines, and the alternatives are frameworks.
- **Locations use RealEstateCore classes.** Applying the rule above on day
  one: Brick 1.4+ deprecates `brick:Location` and its subtree, bundles REC,
  and points each class at its REC replacement. Plenum follows: `rec:Site`,
  `rec:Building`/`rec:Hospital`, `rec:Level`, `rec:Room` and its subtypes
  (`rec:OperatingRoom`, `rec:ClimateControlRoom` ...). Brick predicates
  (`hasPart`, `isPartOf`, `feeds`, `hasPoint`) and entity properties
  (`brick:area`, `brick:volume`) remain current and are used as-is. Class
  names are referenced by CURIE; a bare name resolves only when unambiguous
  among non-deprecated classes.
- **`space_type` stays as a second axis.** REC says what a room *is*
  architecturally; ASHRAE 170 says what ventilation class it falls in
  (ICU, AII, PE, patient room ...), which REC does not cover. Both are
  standards; neither is invented here.
- **`brick:height` does not exist.** Ceiling height stays a provenanced
  attribute in Postgres; `brick:volume` can be derived from area × height
  at export when both are known.
- **VOLTTRON acquires, Plenum models** (supersedes 10/30 "not adopted").
  Re-examined: Eclipse VOLTTRON is modular now and actively maintained —
  core, platform driver, base driver and the Postgres/SQL historians all
  pushed the last week of October 2026; BACnet and Modbus drivers and a
  BACnet protocol-proxy library in the last month; 69 repos. A custom
  driver is a small package subclassing `BaseInterface` (`configure`,
  `get_point`, `set_point`, `scrape_all`), so a Distech REST driver is
  feasible. Nothing semantic in their org — no Brick, Haystack or model
  work — which is exactly the gap Plenum fills. Preferred shape: VOLTTRON
  drivers + Postgres historian as the acquisition layer; Plenum reads the
  historian's raw rows through a VOLTTRON connector and owns everything
  above. Gate before committing: the Distech driver spike (Phase 4, step
  1). Fallback stays Plenum's own connectors.
- **UI: design now, build later.** The operator workflow (stage-gated
  onboarding, discovery inbox, review queue, completeness report) gets a
  short UX doc in Phase 1 because it dictates tables — proposals,
  confirmations, stage status. Screens come in Phase 5 once there is
  something to review. CLI is the interim operator surface.
- **A BACnet network planning tool** reviewed: a browser-only BACnet *network*
  planning tool (BBMD/BDT/FDR, subnets, SC, cabling) with versioned JSON
  export and an explicit agent-access guide. Adjacent, not overlapping:
  useful for planning the poller's network placement, and a UI pattern
  worth copying (published schema + documented agent operation).
- **Vendor exports load through a mapping, not a per-vendor adapter.**
  The Archibus room export (`sp-vw-rm` view: title row, blank row, header,
  one row per room with building and floor as columns, 87 customer-defined
  room types) is handled by `MappedCsvAdapter` + a TOML mapping that
  declares the hierarchy to synthesize (site constant → building → level →
  room), id/name templates, a room-type → REC class table, a room-type →
  ASHRAE 170 space-type table, and which columns become attributes. The
  mapping is product-shaped, not site-shaped, so it lives in `examples/`;
  the export itself (cost centers, managers) stays out of the repo.
- **Archibus room types map to REC classes where REC has one, else
  `rec:Room` + a space type.** E.g. OR → `rec:OperatingRoom`; EXAM, PRE OP,
  POST OP → `rec:TreatmentRoom`; MECH RM → `rec:ClimateControlRoom`; CLEAN
  UTIL / SOILED UTIL → `rec:Room` with `clean_workroom` / `soiled_workroom`.
  The ASHRAE 170 vocabulary was widened (0003) to the space types a
  hospital export actually uses.
- **Pilot deployment target: a dedicated database host (the pilot host).**
  Plenum's Postgres runs on its own VM, not alongside the agent or the
  analytics store. Nothing deployed yet; the development database is
  throwaway. The VOLTTRON spike may need another BACnet collector on the
  same host stopped while it runs, so it is scheduled, not opportunistic.
- **Area and height are optional; secondary sources enrich.** Not every
  owner has them (Archibus has area, not height). Both are attributes, so
  a room without them is valid and the completeness query names the gap.
  Heights and design values come from secondary sources — construction
  documents (by hand or extracted from the document corpus), a BIM room
  schedule — through an enrichment load that matches existing rooms by the
  primary source's identifier and records the value with its own source,
  a lower confidence, and the document and page as reference.
  `attribute_current` then picks by confidence, so a field measurement at
  1.0 outranks a drawing takeoff at 0.8 outranks a corpus extraction.
- **Vocabulary above the building, from REC.** `rec:Site` is "a piece of
  land upon which zero or more buildings may be situated" — a hospital
  campus and a single-building site alike — and is the top of the location
  tree: Site → Building → Level → Room. `rec:Campus` and `rec:Portfolio`
  are *collections* (groupings that may cross the tree), not spaces; a
  portfolio over several sites is a collection entity with `hasPart`
  relationships (0005 adds the `collection` entity kind). The everyday word
  is "site"; "campus" is reserved for the REC collection class. Archibus
  carries the site on its *building* export (`sp-vw-bl`: site code,
  building, address, total area), so the flow is two loads from one
  source: buildings first (site → building), then rooms (building → level
  → room, matched to the existing building by code). No hand-typed site
  table. Placeholder rows ("Location Needed", "Fully Offsite") are
  excluded by the mapping.
- **Missing-detection is scoped by depth.** A run can only report missing
  what it could have listed: entities under the run's roots, down to the
  depth the run reached. A building export cannot see rooms; a one-building
  room export cannot see other buildings. Found when loading the two
  Archibus exports in sequence.
- **Leaseholds: each leased building is its own site; the category is a
  portfolio.** Archibus's "OLA" site code is the leasehold category (229
  buildings across many cities), not a piece of land. The
  buildings mapping gives each OLA building a `rec:Site` of its own, named
  after the building, so the tree stays Site → Building → Level → Room
  everywhere, and declares a `rec:Portfolio` "Leaseholds" collection whose
  members are those buildings. Collections are loaded from `[[collection]]`
  blocks in a mapping; membership is `rec:includes` (SHACL requires it —
  `hasPart` fails validation on a Portfolio). `relationship.predicate`
  accepts CURIEs for non-Brick predicates.
- **Operator workflow designed, not built** (`operator-workflow.md`). Four
  surfaces in one sequence: stage-gated onboarding (six stages per site —
  `meters` added ahead of `plant` because Phase 2 is meters first), a
  discovery inbox where connector findings wait with a disposition before
  they are entities, a review queue of proposals collapsed into groups
  (one keystroke for "`zt` on 212 VAVs"), and a completeness report whose
  blocking checks are the stage gate. Tables it implies: `site_stage`,
  `discovery_item`, `proposal`, `alias`. The proposal row is the decision
  log; an accepted proposal writes the fact with `source_ref =
  proposal:<id>`; completeness checks are a code registry, severities
  overridable per site by config. Only adopted inbox items get
  `identifier` rows. Auto-apply defaults: exact alias, ≥3 confirmations,
  0 rejections, ≥0.95. Device-vs-equipment adoption left open.
- **VOLTTRON spike, part 1 — mechanics (done on the pilot host, read-only).**
  Installed modular VOLTTRON (`volttron-core` 2.0.0rc36, platform driver
  rc9, `volttron-lib-bacnet-driver` rc4) and read the source. Findings:
  (a) the BACnet stack is bacpypes3; the 9/19 "old BACpypes, no
  discovery" read is obsolete. (b) Discovery lives in the
  `protocol-proxy-bacnet` library, a process the driver launches per local
  interface, with endpoints for Who-Is, subnet scan (router discovery →
  directed and limited broadcast → unicast sweep), paginated object-list +
  object-name reads, read-device-all and batch reads (bacpypes3
  `BatchRead`: RPM in chunks of 10, single-read fallback; defaults APDU
  3 s × 3 retries, 24 per request). The platform driver's own RPC has
  `add_node` / `remove_node` / `list_topics` but no discovery, so Plenum's
  "discover" calls the proxy library directly and "adopt" pushes a device
  config through `add_node`. That is the Connections-view contract.
  (c) No BBMD or foreign-device registration anywhere in the stack;
  unicast only. Fine for a routed VLAN with a unicast allow (how the existing historian
  reaches the same controllers); a small patch to the proxy's NetworkPort
  for anyone who needs FDR, since bacpypes3 supports it. (d) The PyPI
  pre-releases are not a coherent set: platform-driver rc9 imports
  `volttron.lib.tree` without declaring `volttron-lib-tree` as a
  dependency; the October pushes are on the repos' `develop` branches, not
  PyPI. Pin versions, or install from `develop`. (e) The standalone
  `volttron-bacnet-proxy` agent is archived; the driver README that
  references it is stale. (f) A directed Who-Is to all 238 pilot-building
  controllers left the host correctly and got 0 replies while ICMP
  passed — the UDP 47808 rule had not actually been opened. Live behavior
  (polling, degradation, what lands in the historian) waits on IT opening
  47808 to the whole BMS VLAN; the install stays on the host, ready.
- **Acquisition spike, part 2 — Distech REST and Modbus reach (done, read-only).**
  From the pilot host, TCP 443 to ECLYPSE controllers and TCP 502 to a
  Modbus device are open today; only UDP 47808 waits on the firewall.
  Probed one ECY-VAV (firmware 1.19) over REST API v1 with the calls the
  driver will make: `GET /info/device`; `GET /protocols/bacnet/local/
  objects` (one href per object type) then one GET per type for instances
  — 12 calls, ~2.3 s, 196 objects of which 167 are points; and
  `read-property-multiple`, which is property-granular, so one POST
  carries `presentValue` + `statusFlags` + `reliability` + `outOfService`
  + `units` for every point. `statusFlags` is the BACnet four-slot string
  (`[in-alarm,fault,overridden,out-of-service]`) and maps straight onto
  `Sample`'s four booleans; `reliability` gives the reason. Timing on the
  real controller: 167 points, values only, 1.4 s; values + status flags,
  2.3 s; one request either way. Values arrive text-encoded with display
  units, so the driver parses by object type and Plenum normalizes units
  in cleaning, as designed. Gate question (c) is therefore answered for
  the Distech half: nothing is lost going through REST, status flags
  included on every sample at ~1 s extra per controller. Driver shape:
  `BaseInterface` + `BasicRevert`, device config = host + credential
  reference + TLS + per-request cap, point config = object type +
  instance (+ property); `get_multiple_points` = one RPM per poll;
  read-only unless a write path is explicitly enabled (N-6). Trend-log
  objects exist on the controller (17 on a VAV) and are the backfill path
  to examine later. Estimated two to three sessions to a working driver on
  one controller; the 30-day soak is calendar time.

## 2026-11-03

- **Agent-first.** An agent driving Plenum is how everyone — the first
  operator included — builds a site out. Every operation is a function in
  one service layer with structured input and output and population counts
  (R-28); the MCP server exposes each as a tool and the model as resources
  (R-30, now M); the CLI is the same operations for scripts and fallback
  (R-31); screens are last and only for what chat does badly (R-32, the
  review queue at volume). New N-10 makes the operations agent-safe:
  dry-run by default, idempotent, counts against the population, facts
  written only through confirmed proposals. Supersedes "CLI is the interim
  operator surface" (2026-11-02, UI: design now, build later). The agent
  surface moves ahead of the first connector as Phase 1.5, while the
  spatial shell is the only thing to drive and the design can be checked
  against a real export. Design in `draft.md`.
- **The modeler is named Draft.** The agent-driven onboarding of sources
  into the model. Not "Builder": the hand-built tree-and-pick-list tool is
  what it replaces.
- **Skills ship in the repository.** A skill (`skills/<name>/SKILL.md`) is
  the procedure an agent follows for one job — onboard a spatial export,
  enrich from documents, reload a changed source — versioned with the code.
  They are also the contributor surface: a preset for another product comes
  with the skill that uses it.
- **One tool per operation, not one conversational tool.** Draft is
  orchestration, not question-answering: the agent composes inspect →
  propose → preview → dry run → load, and each call's structured result is
  the audit trail. A single `ask` tool would hide that.
- **Agent proposals are proposals.** `method = agent`, `source_system =
  agent:<model id>`, confidence below auto-apply; the operator confirms in
  groups like any other method. The `proposal` and `alias` tables move up
  to Phase 1.5 (migration 0006) because the mapping and vocabulary
  proposals are the first proposals.
- **Proposals: Plenum classifies first, the agent fills the gaps.** Of
  the three ways to decide what a column or a room type is — Plenum's
  deterministic rules only, the agent only, or both — both. Plenum runs
  the learned alias table, then the shipped vocabulary (`plenum.vocab`),
  then value shape (numeric, unique, empty), then preset fingerprints, and
  returns the columns and values it could not place; the agent proposes
  those with `method = agent`, capped at 0.94 so nothing it says
  auto-applies. The `method` column keeps the two apart; the alias table
  learns from both. Deterministic first because it is testable without a
  model and works from the CLI; the agent second because odd exports exist.
- **Presets ship in the package; mappings save in the database.** The
  product-shaped mappings (`plenum/presets/*.toml`, the Archibus pair
  today) are the preset library an export is fingerprinted against: every
  column a mapping reads must be in the header. A mapping built from
  decisions is saved as a `source_mapping` row by name, and a load takes a
  name or a path. Site-shaped mappings therefore never enter the
  repository, and an agent on another host needs no file.
- **Aliases learn in one global scope for now.** Vendor and
  equipment-class scopes (operator-workflow.md) matter for point names;
  for column headers and room types one scope is enough until a second
  source product shows otherwise.
- **Agent-first is not screens-last** (corrects the morning entry). Draft
  is a screen with an agent in it; every tier gets its screen when the tier
  lands (plan, "The UI track"). R-32 goes L → M. The morning's reading
  moved screens to Phase 5; that phase is now operations only.
- **React + Vite + TypeScript, served by the Python process.** The
  model-builder canvas (drag a terminal onto a room, select two to bind)
  is where lighter stacks run out, and React has the libraries and the
  contributors for it. Cost: a Node build for contributors; the operator
  installs one package and runs `plenum web`. FastAPI over `plenum.ops` is
  the HTTP API the app calls — Starlette is already a dependency through
  the MCP SDK.
- **Two agent paths, both first-class** (R-33). Some owners can only reach
  a model through an API gateway (the first owner today); others can connect Claude
  Desktop or Claude Code straight to Plenum. So: an in-process agent loop
  using the same tool definitions as the MCP server, with base URL and key
  from config, drives the agent panel; the MCP server stays as it is. Both
  write `proposal` rows, so the screens show either agent's work.
- **The UI build is not committed.** `ui/` is source; `src/plenum/ui_dist/`
  is produced by `npm run build`, built in CI, and shipped inside the
  wheel. Without a build, `plenum web` still serves the API and says so at
  `/`. Keeps diffs readable and the repository free of generated bundles.
- **The in-process agent reuses the MCP server's tools, in-process.** No
  second tool registry: `Agent` lists the server's tools and calls them
  through the same object, so the API path and the MCP path cannot drift.
  The model is reached through the Anthropic SDK: `Anthropic` for a direct
  or Messages-compatible host, `AnthropicBedrock` with a custom `base_url`
  for a Bedrock-compatible gateway. Configuration is environment only.
  (Since 0.38.0 that is one of two ways: see the entry of 2026-12-14.)
- **The agent never commits.** `load_locations`, `load_attributes` and
  `build_mapping` with `commit: true` are refused inside the agent loop
  (`allow_commit` exists for scripted runs). The operator commits from the
  screen or the CLI after seeing the dry run; the agent's job ends at the
  proposal and the report.
- **One decision per room-type value.** `room_class` and `space_type` were
  separate proposals, so 13 values cost ~24 answers. They are one
  `room_type` proposal now — `{class, space_type}` — grouped by the pair,
  correctable as a pair in Review (class from the REC list, space type
  from the ASHRAE 170 list or none). `rec:Room` when only a space type is
  known. The alias learns the pair. Decisions for the two sample exports:
  28, down from ~41.
- **Credentials from the screen, in an app-owned file.** The model
  connection (and, later, connector credentials) is set in a Settings
  screen and written to `~/.plenum/secrets.env` (mode 0600,
  `PLENUM_SECRETS_FILE` to relocate) — not the database, so a dump of the
  model carries no secrets; not the installer's `plenum.env`, which stays
  theirs. Environment variables override the file and are shown as "set by
  the server". Secrets are reported as present-with-length, never echoed.
- **The agent recommends where the decision is.** A blank dropdown beside
  an idle chat panel is backwards: when Plenum cannot place a column, the
  page asks the agent and shows its pick and reason in the row; the
  operator changes what they disagree with and confirms. The chat panel is
  for conversation; recommendations go inline. The same pattern is due in
  Review's correct dropdown.
- **An attribute lands on the level it is constant within.** Detected from
  the data at build time (majority-filled column, same value for every row
  sharing a building code → building; sharing a level → level; else room)
  and reported in the build notes. Found when the agent could not tell the
  operator where an address would go.
- **A site is whatever grouping the owner runs the portfolio by**
  (supersedes "Leaseholds: each leased building is its own site",
  2026-11-02). A campus, a region, a lease category, a management group —
  whether the buildings share land is the ontology's concern, not the
  operator's. The REC-literal reading produced 229 one-building sites at
  the top of the tree and hid the grouping that mattered. Rule now: the
  source's site code is one grouping; "Leaseholds" is a site with 229
  buildings like "Main Campus" is one with 71. The Leaseholds portfolio
  collection goes away; the buildings mapping gives OLA a plain site.
  Renaming, moving a building between sites, creating a site and merging
  sites are operator decisions recorded with provenance (source
  `operator`, confidence 1.0) that a reload does not overwrite; the
  source's original placement stays on the building as an attribute and a
  reload reports disagreement as a note.

## 2026-11-04

- **Draft-Spatial gets manual tree editing and rename.** Two gaps a
  first-time operator hits as soon as the export is wrong or incomplete:
  the tree can only be what the CSV said, and nothing in it can be
  renamed. Both are operator operations in `plenum.ops`, exposed as tools
  and in the Tree screen.
- **Rename changes the display name only.** The source identifier
  (Archibus `bl_id`, site code) stays frozen and is shown read-only beside
  the name. A reload matches on the identifier, so a rename survives it.
  Renaming a code is not supported; a code that is wrong is a source
  problem, fixed at the source.
- **Structural edits go through proposals** (refines 2026-11-03 "a site
  is whatever grouping the owner runs the portfolio by"). Add, delete and
  reparent are recorded with provenance `operator` / 1.0 as before. When
  a later reload disagrees with an operator edit, the disagreement is not
  a note in the report but a proposal in the review queue — "the source
  now places building X under site Y; keep yours or take the source's" —
  decided like any other. Option chosen over "manual edits always win"
  (silent drift from the source) and "import always wins" (operator work
  lost). Same mechanism as classification: Plenum detects, a person
  decides.
- **Every location carries an origin: `source`, `operator`, or
  `operator-removed`.** A node the operator adds that no source has
  (a floor with no export, a room Archibus lacks) is marked
  operator-authored so completeness reporting and a later source match
  can tell it from a source-derived node. A node the operator deletes is
  not dropped but marked `operator-removed`, so a reload that still lists
  it leaves it alone instead of re-proposing it every time; it is hidden
  from the tree and can be restored. Three states, not a boolean — the
  deleted case was the one a flag could not express. "For now": the
  origin may fold into the provenance tables once there is a second
  source product to test it against.

## 2026-11-05

- **Edits are operations, dry run by default, and the agent does not
  commit them.** Rename, move, create, remove and restore join the service
  layer with the same contract as a load: `commit=false` reports what would
  change; the in-process agent refuses `commit=true` (N-10). Consequence:
  the Tree's edit controls call the API with `commit=true` directly — the
  screen is the operator — while the agent describes the edit and stops.
- **The source's last word lives on the identifier row, not as an
  attribute.** "Archibus says PN" is the name and parent external id the
  source gave last time, per source system: `identifier.source_name` and
  `identifier.source_parent_external_id`. Refines 2026-11-03 ("stays on the
  building as an attribute"): an attribute would compete with the display
  name in `attribute_current` and carry a uuid as a value; a column on the
  source's own row says exactly what it is and makes the reload comparison
  one join. The display name stays `entity.name`; whose it is is
  `entity.name_origin`.
- **A disagreement is raised once per change, not once per reload.** The
  loader proposes only when the source's value differs from the operator's
  *and* from what the source said last time. A rejected proposal is
  therefore quiet on the next reload of the same export; the source has to
  change again to be heard again.
- **Edit controls sit above the detail pane, scoped to the selection**
  (the operator's call). The tree stays a tree: select a node there, read
  it in the pane, act on it from the bar above the pane — rename, move
  to…, new site / new child, remove. No inline editing in the tree rows.

## 2026-11-06

- **One Plenum is one owner, and the owner is the root of the tree.** The
  tree reads owner › site › building › level › room. The owner is not a
  location in the model (REC has no portfolio space, and sites are not
  *inside* an organization the way a room is inside a level); it is the
  instance, named by a setting (`setting.owner_name`, Settings → Owner)
  and shown as the root. Another owner is another Plenum: no multi-tenant
  database, by the operator's call. Groupings within an owner (Health vs.
  Campus) are collections, not levels of the tree.
- **Adding is "highlight the parent, add the child"** (the operator, from
  the builder the operator knew): the owner offers New site; a site, New building; a
  building, New level; a level, New room. Nothing else offers an add. The
  standalone New site button is gone.
- **Link to source is the merge.** A location the operator created by
  hand gets a source identifier ("this building is Archibus 1001") through
  `link`; from then on that source's loads resolve to it — the rooms
  export's floors land under it, the buildings export matches it instead
  of inventing a second one — and the source's name and placement are
  recorded beside the operator's as usual. Origin stays `operator`, and a
  hand-made location also keeps the class the operator gave it (a
  Hospital is not downgraded to the export's Building). `unlink` reverses
  it. This is the simplest form of the merge question from 2026-11-05;
  "Plenum notices a later export probably means this hand-made building"
  can be a proposal later, built on the same row.
- **The ontology rule, written down so it does not drift.** Brick + REC
  are the model; Haystack is a vocabulary Plenum exports to and borrows a
  name from only where Brick and REC are silent. Classes: REC for spaces,
  Brick for equipment and points. Edges: Brick. Facts: a Brick or REC
  property when one exists, by its own meaning; every standard key in
  `attribute_def` records the Brick/REC property IRI it is and the Haystack
  tag it exports as, so the Brick export and the Haystack export come from
  one row and nothing is translated by hand. Verified against Brick 1.5.0
  as loaded, not from memory: the postal address is REC's (`PostalAddress`:
  addressLine1/2, city, region, postalCode, country); area, coordinates,
  yearBuilt, buildingPrimaryFunction are Brick's; levelNumber, grossArea,
  netArea, rentableArea, maxOccupancy are REC's; the time zone is in
  neither, so it is Haystack `tz`. Keys stay Plenum's snake_case — the
  same ones loads write — so a loaded `area` and a typed `area` are one
  key.
- **Facts the operator types go in the same table a load writes**, with
  provenance `operator` / 1.0, and `attribute_current` prefers the
  operator's value over any source's. A reload therefore never overwrites a
  typed fact; the source's value stays beside it and the pane says
  "archibus says 163,005". Clearing the operator's value reveals the
  source's again. Bespoke keys are stored the same way, and
  `define_attribute` promotes one to the owner's standard set so it shows
  as a blank field on every location of that class.
- **Geo and time zone are per building, not per site** (the operator):
  Haystack's `site` is a building, Plenum's site is a grouping — a campus,
  or buildings scattered across a region ("Ambulatory spaces") — so a site
  carries address fields only as a convenience for the campus case, and
  nothing is inherited. There is no standard level between owner and site
  in Brick, REC or Haystack, and Plenum does not invent one; a second way
  to slice the buildings is a collection.
- **A building code is an identifier, not a fact.** Every owner has one and
  calls it something different (`bl_id`, facility number); in Plenum it is
  the `identifier` row — what source X calls this — shown in the pane's
  Identifiers section with the source's label, addable for any source
  including the owner's own scheme. Plenum never has to pick the word.
- **A fact with a standard list is a drop-down, and the list comes from the
  standard** (the operator). `attribute_choice` holds the values; a key
  with choices accepts only one of them (matched case-insensitively,
  stored in the canonical spelling). Seeded: `primary_function` from
  Brick 1.5.0's `BuildingPrimaryFunctionShape` (86 values, the ENERGY STAR
  property types, the same list as Haystack's `primaryFunction`), generated
  from the ontology as loaded; `tz` from the IANA database as shipped with
  Python (448 region/city names, stored in full — Haystack's `tz` is the
  city part). Up to ~120 choices is a select; more is a type-to-filter box.
  Country (ISO 3166) is the next candidate and waits for a reason to carry
  the list.
- **Loading starts from the tree, and the target is the context** (the
  operator, from the builder the operator knew). Highlight a place → *Load a file…* →
  the file loads into it: the owner takes a buildings export, a site its
  buildings, a building its floors or rooms, a level its rooms. The page
  says *Loading into Lakeside* and never asks where. `load_locations`
  gained `under`: rows below the target's tier with no parent in the file
  go under it; the file's own row for the target is matched by the
  target's identifier in that source — or, if the target has none yet and
  the file names exactly one location at its tier, the target is linked
  on the way in (recorded as an operator edit by `load`); rows for *other*
  locations at the target's tier are left out, with a count, never
  invented. A target linked to a different code than the file's is a
  conflict and loads nothing. This replaced the first-use findings 5–7
  (lead with the preset, readable draft names, the file in the summary):
  the scoped page has no draft name to read and no preset to lead with.
- **The operator who knows what the file is gets a statement, not the
  machinery.** `quick_load` runs propose → decide → build → load in one
  call: Plenum's own confident classifications (preset, vocabulary ≥ 0.7)
  are accepted on the operator's behalf — recorded as decisions by `load`,
  so provenance and the alias dictionary learn exactly as before — the
  mapping is saved under the scope, and the load is dry-run into the
  target. The page shows *This looks like rooms: 13 rows, going under
  Lakeside · Building Code → building code · … · Load will create 15,
  update 1 under Lakeside* and a Load button. Only columns Plenum could
  not place are the operator's to answer, inline, with "not read" as the
  default. When a preset is accepted, the low-confidence guesses about
  columns it does not read are superseded rather than left pending. The
  long form (/onboard) stays, reachable as "step by step instead", for a
  file Plenum cannot read on its own, and for the agent.
- **What Plenum is not sure of is on the page, not in Review** (first
  rooms load into Lakeside, 2026-11-06). A column guessed at below the
  bar used to sit as a pending proposal in Review while the page read the
  file as something else — a rooms export became "floors" because the
  room code repeats across floors. Now: a room code is unique *within
  building and floor*, not across the file, so Archibus rooms pass; what
  is still below the bar is a *doubt*, shown in the same table as the
  unplaced columns with the guess preselected and Plenum's reason under
  it, one click to confirm; the statement's kind (*This looks like
  rooms*) is a selector, and forcing a kind lifts the column that makes
  it so, or asks which column is the room code when nothing in the file
  does. Answers are recorded as accepted operator proposals and stand on
  every later run — Plenum does not guess again at a column the operator
  has named. The role words are the operator's ("Keep as a fact", "Room
  code", "Not read"), with a key for a fact, defaulting to the column
  name.
- **A preset fits an export with fewer columns.** Matching is on the
  columns a mapping cannot do without — ids, names, the class column —
  not every attribute it knows; attribute columns the file lacks are
  dropped from the mapping, and columns the operator keeps as facts that
  the preset does not read are added to it on the level their value is
  constant within. A mapping a scoped load saved under its own scope name
  is working state, not a preset: it no longer matches other files.
- **Pilots swapped: the first live building is the all-BACnet one, over
  VOLTTRON's own BACnet driver** (the operator, afternoon). Nothing is
  built for it — the driver, the proxy and the historian are stock — so
  the work is all on Plenum's side (connections, learning, binding, the
  Connections page) and is proven against the harder mix: one IP network,
  several MS/TP trunks behind routers, a dozen vendors, Modbus to follow.
  The Distech REST building becomes pilot 2; the Distech driver (0.1,
  working on one controller) waits for it. Plan Phase 2 (meters first)
  is leapfrogged: live acquisition before the meter connector.
- **The historian is ours; VOLTTRON's historian agent writes into it.**
  "Historian" in VOLTTRON is the agent that takes what the drivers publish
  and writes rows; it is not a database. The stock
  `volttron-postgresql-historian` points at Plenum's own Postgres with
  `table_prefix: volttron`, so its two tables (`volttron.topics`,
  `volttron.data`) live beside the model, written by one historian per
  node, every node into the one database. No second database and no copy
  step. Chosen over a Plenum-written sample path for being stock and
  tested; kept honest by two things: **`sample` is a view and the only
  reader** of those tables, so the write path can change without the
  model noticing, and **Postgres holds a rolling window, not history** —
  `volttron.data` is range-partitioned by day from the first migration
  (`volttron_ensure_partitions`, `volttron_drop_partitions_before`,
  `plenum conn maintain`), ClickHouse is where history goes (2026-10-30).
  The pilot measures rows/day per node (`node_status.samples_24h`) and that
  number, not a guess, decides whether the write path ever changes.
- **Connections → learned points → model points, the shape the operator knew**
  (the operator: "I think theirs is really clean"). One Connections page
  makes every connection whatever the protocol — a `connection` row per
  device: node, network, kind, address, instance, poll interval, COV, and
  the VOLTTRON device path, all owned by Plenum and written *to* VOLTTRON
  (`plenum conn export-config` → device config + registry CSV + a
  `vctl config store` script; nothing on the node is hand-edited). A
  **learn** reads the device's object list once into `connection_point`,
  connector-side only, the way a historian's learn tree is not yet points. In
  Draft, a learned point dragged onto an equipment (or a room) becomes a
  `point` entity: `point.connection_point_id` is the one link between the
  model and the wire, the topic (`device_path/point_name`) is what the
  historian will file it under, and only bound points go in the registry,
  so VOLTTRON polls exactly what the model asked for. Unbinding deletes
  the model point and keeps the learned point and its history. A device
  that *is* the equipment (a VAV controller) links the connection to the
  equipment and binds the whole controller in one drag
  (`bind_connection`); a device that is part of something bigger (a fan
  VFD on an AHU) links nothing and its points bind to the AHU.
- **Equipment is placed structurally** (`equipment.location_id`, as
  `location.parent_id`), and `point.equipment_id` / `point.location_id`
  likewise; `hasPoint` is also written to `relationship` for the Brick
  export. Model points start as `brick:Point`; classification is Phase 3.
- **A historian's BACnet connector export makes the connections in one
  load** (a `plenum conn` import command): the device grid an owner leaving
  that historian already has — name, instance, network, MAC, vendor, model, COV
  — becomes `connection` and `network` rows (folders become the group);
  networks behind routers are created with the router left to set
  (`plenum network set --router`). Learning a routed device needs it.
- **Learn is the one place Plenum speaks BACnet**, read-only, through
  bacpypes3 (`plenum[bacnet]`), unicast only. Across subnets without a
  BBMD a Who-Is is unreliable — many devices broadcast the I-Am on their
  own subnet — so learn and the reach test read properties directly;
  routed devices are reached by telling bacpypes3 the router for their
  network. Polling stays VOLTTRON's.
- **Equipment and points are in the Tree, under the room** (afternoon,
  building the screens). A location's children are its sub-locations and
  then its equipment; an equipment's children are its points, each shown
  with its last value. `ops.tree` carries `kind` and, for an equipment,
  the connection that is it; for a point, what it is read from. Rename and
  Remove work on equipment and points (remove deletes — they are always
  operator-made — and an equipment takes its points with it, migration
  0012); a point has Unbind. Highlight a level or room → *New equipment*,
  Builder-style.
- **The right pane is the Connections pane** (the builder the operator knew): the
  Tree gets a third column listing connections and, opened, their learned
  points. Three drags: a **point onto an equipment or a room** binds it; a
  **controller onto an unplaced equipment** binds all its points; a
  **controller onto a room** makes it the equipment there (named as the
  device is, class `brick:Equipment` to be refined) and binds all its
  points — the one-drag VAV. A placed controller cannot be dropped again;
  its remaining points drag one at a time. The Connections page itself
  (nodes, import, networks and routers, per-device interval/COV/enable,
  Learn, the learned points, Export config) is where connections are made
  and watched; binding is only in the Tree.

## 2026-11-07

- **Plenum is AI-native: the agent is where bulk work happens** (the
  operator, restating the 11/3 agent-first decision for the screens).
  File-driven imports — a device list, an Archibus export — are dropped
  into the agent window, which parses, shows what it would build, takes
  corrections in conversation, and builds on "go". The pages keep the
  one-at-a-time actions and the views. Consequence: the CSV import leaves
  the Data sources page (this release) and *Load a file* leaves Draft
  (next release); the importers stay as ops and CLI, which is what the
  agent calls.
- **Main workflows are a dropdown, upper left**: Draft · Spatial (home),
  Data sources, Settings, with Draft-Utility, Draft-Mechanical and others
  to come. Each workflow owns its own navigation. **Settings** holds
  everything set up once — owner, nodes, the model — so nodes moved there
  from the connections page.
- **Connections is now Data sources**, laid out for thousands of devices:
  the source kinds across the top (BACnet; Modbus, Distech REST, Niagara
  as placeholders until their drivers exist), that kind's tools down the
  left (Devices, Add device, Tuning, Discovery later), one thin row per
  device, double-click → a popup with everything about it, editable, Save
  closes. Bulk actions on selected rows.
- **Tuning is a named profile per source kind** (from the existing historian's tuning
  policies): "30 s", "1 min", "5 min" with the kind's knobs (COV,
  max-per-request, timeout …), and each device points at one — change the
  profile, every device on it follows; assign in bulk from the list.
  Migration 0013 moves the per-device interval/COV into `tuning_profile`
  (existing settings become profiles), and the VOLTTRON config export reads
  the profile. A device's popup shows a profile picker, never raw numbers.
- **The device-list importer is Niagara's export, not a historian's.** The
  test file was a Niagara BACnet network export (`Bacnet Aws Device`);
  0.2.0–0.2.2 named it wrong everywhere. Renamed: `connectors/niagara_export.py`,
  `import_niagara_bacnet`, `plenum conn import-niagara`.
- **The agent builds on the operator's go, in conversation** (0.3.1). The
  11/3 rule "the agent never commits" becomes: a commit goes through only
  on a turn the operator marked as go — by saying so ("go", "build it",
  "commit"; the panel recognizes the phrase) or with the panel's *allow
  builds* switch — and is refused on any other turn with a request for the
  go. The person still decides; the deciding moved from a button on a page
  to a word in the conversation, which is what AI-native means here.
- **Files are dropped into the agent panel**: a device list or a spatial
  export arrives as `[file: path]` in the message; the agent reads it
  (`inspect_device_list`, `inspect_source` / `quick_load` dry run), shows
  what it would build, takes corrections, builds on go
  (`import_devices`, `add_connection`, `set_connection`, `quick_load`,
  `load_locations` commit). *Load a file* is gone from Draft's nav and the
  Tree's edit bar; the Data sources page has no import; both live in the
  agent. The importers remain as ops and CLI.
- **A BACnet address is a URI** (0.4.0, migration 0014):
  `bacnet://host/deviceID`, and for a device behind a router
  `bacnet://routerIP/deviceID?dnet=network&dadr=MAC` — host is the router's
  IP, `dnet` the destination network number, `dadr` the MS/TP MAC (hex).
  One string says how to reach the device and who it is, which is how
  operators already read this form; the `network` table and its router
  column go away (0011's separate object was a second place to keep the
  same fact). A routed device whose router is not yet known is stored with
  host `unknown` and flagged `route_unknown`; the list shows "router?", the
  popup says how to fix it, the Niagara importer takes `--router NET=IP`
  (the agent asks per network), and learn/export skip it until the host is
  real. `connectors/bacnet_address.py` parses and renders the form;
  VOLTTRON gets `device_address` (`ip` or `dnet:mac`) plus `router_address`
  and `dnet` for the pinned proxy to install as a static route.
- **An import never dies on one row** (0.4.1). First real import on the pilot host:
  a device already there under another name, same address, made the dry
  run raise on the unique index and the agent had nothing to show. Now a
  row whose address or device path belongs to a different device is
  skipped and named in `skipped`, the rest previews and builds. Devices
  can be removed (`remove_connection` — popup, CLI, agent behind the go
  rule): learned points go with it, bound points stay in the model and
  stop sampling, history is kept. The agent's `import_devices` takes
  `routers`, which 0.4.0 wired everywhere but there.
- **One device-list format; everything else is mapped into it** (0.4.2).
  Plenum's device list is `name,address,group,vendor,model,notes` with the
  address as the connector URI — downloadable as a template, imported as
  is. A Niagara BACnet export and a historian's `bacnetConn` export are mapped
  automatically (`connectors/device_list.py`; the latter: `dis` minus the
  common site token → name, `uri` → address, disabled rows skipped); any
  other CSV is mapped by a `columns` map the agent proposes from the header
  and the operator confirms. Reason: the operator's first real import was such an
  export the Niagara-only importer refused, and a generic CSV could not be
  bulk-imported at all — the agent could only add devices one at a time
  from a 50-row preview. `import_devices` replaces `import_niagara_bacnet`
  (alias kept; `plenum conn import`, `POST /api/connections/import`).
- **Bulk Learn and Remove from the device list** (0.5.0): the row selection
  that already assigns tuning now runs Learn or Remove over the selected
  devices one at a time with a running count, failures listed at the end —
  130 devices made the per-popup path unworkable. No new API: the UI loops
  the per-device calls, so the go rule and audit stay where they are.
  README rewritten to the current state (alpha, acquisition layer, the three
  workflows, the agent builds on go, the device list).
- **The agent learns, and offers to** (0.5.1). `learn_devices` (ops, MCP,
  `plenum conn learn --node`) runs Learn over a set — named devices, or a
  node's, optionally unlearned only — one at a time, 50 per call so the
  agent reports between batches, each device's outcome on its own line;
  after an import or add commits, the agent asks whether to learn now.
  Found on the way: bacpypes3's `ErrorRejectAbortNack` is a BaseException,
  so a silent device escaped `learn_device` entirely; it is now wrapped as
  `LearnError` and reported as the device's problem.
- **Versioning**: the minor number moves only for a major feature (the
  Distech connection is 0.6); everything else, fixes and additions alike,
  is a patch. The number is named in the proposal before the PR.
- **No vendor names on the import path** (0.5.2, the operator). The README, the
  Data sources page, the agent's tool text and the CLI help described the
  recognized export layouts by the products that produce them. They no
  longer do: the two layouts are a *BACnet device table* (`device-table`)
  and a *Haystack connector* export (`haystack-conn`), named by their shape;
  `connectors/niagara_export.py` is folded into `device_list.py`, the
  `import-niagara` aliases (ops, CLI, web path) are gone, the sample files
  renamed. The history
  above stays as written.
- **The VOLTTRON side, rehearsed before the pilot host** (0.5.3, 2026-11-07). The
  whole chain ran in a container: a bacpypes3 device on loopback, Plenum
  learn → bind → `export-config` → `push.sh` → platform driver 2.0.0rc9 +
  `protocol-proxy-bacnet` → Postgres historian 2.0.0rc6 → `volttron.data`
  partition → `sample`. What it changed:
  - The historian must *own* `volttron.data`/`topics` (it runs CREATE … IF
    NOT EXISTS, and Postgres checks ownership first), and `table_prefix` is a
    name prefix, not a schema. So: role `volttron` with `search_path =
    volttron`, `grant volttron to plenum`, and migration 0015 /
    `conn maintain` hand it the tables (`volttron_adopt_historian_role`),
    plus the `idx_data` index it would otherwise try to create.
  - The 2.0 driver publishes `devices/…/multi`; the historian captures only
    `…/all`, which is a separate periodic that is off by default. Every
    exported device config carries `publish_depth_first_all`,
    `publish_depth_first_multi: false` and `all_publish_interval` = the poll
    interval. Also `local_interface` from the node's host (register it as
    `ip/prefix`).
  - BACnet binaries arrive as 1/0: `sample` reads the point's kind and puts
    a bool point's number in `value_bool`.
  - `export-config` writes `bacnet-routes.json`; `push.sh` installs it where
    the proxy fork reads it. The fork: `contrib/plenum-node-bacnet/`
    holds the static-routes patch (verified: a read to `1010:3` leaves as a
    unicast NPDU to the router with DNET 1010 / DADR 03) and the fork-and-pin
    steps. The stock proxy only discovers routers by local broadcast.
  - Gotchas in the runbook: `--pre` everywhere (all rcs); `volttron-lib-tree`
    undeclared; first platform start needs PyPI (poetry); proxy processes
    outlive a driver restart and two on one port split the replies.
- **Topics are made unique at bind time** (0.5.4). First real bind on the pilot host
  failed on `point.topic`'s unique key: Alerton controllers carry objects
  whose names differ only in characters the topic drops ("Dmpr Fail Alarm
  Delay" twice, as AV and BV). A taken topic now gets the object's type and
  instance appended (`…_BV7`), then a counter; the display name stays as the
  controller has it. Also `node set --host` (and double-click the host in
  Settings), since the host must be `ip/prefix` for the proxy and a node
  could not be edited after registration. Runbook: the pilot host's Postgres is on
  5433; the fork must be installed *after* the platform's first start
  (poetry pins what is installed and refuses a version PyPI lacks); the
  pkill pattern; an older platform on the host must be stopped. The routed
  (MS/TP) question is recorded in runbook §8.5 as open: ACM1010 ignores
  the pilot host's network-layer traffic while answering application requests.

## 2026-11-09

- **Credentials: one store, inside Plenum, for every connector kind.**
  Decided before the first connector that needs a login (Distech REST),
  so a future BACnet/SC certificate and anything else use the same
  path. A `credential` holds a name, a kind (login, token, certificate),
  the username and the secret; connections reference it by name as
  `secret://plenum/<name>`, so many controllers share one login. Reason:
  an env file on each host is plaintext at rest, cannot be managed from the
  screens, and does not scale past one host. Plenum is open source, so the
  store must work for any owner with nothing extra to run — no dependency
  on an owner's own secrets manager. The `secret://` reference leaves room
  for one (OpenBao/Vault, a cloud KMS) as an optional backend later; none
  is built now.
- **How the store is protected — the Grafana / Airflow model.** Each secret
  is encrypted with AES-GCM (Python `cryptography`; no crypto of our own)
  before it reaches Postgres, so the database, its dumps and its backups
  hold only ciphertext. Envelope encryption: a data key per secret,
  wrapped by one master key (KEK), so rotating the master key re-wraps the
  data keys and never touches the secrets (`plenum secrets rotate-key`).
  The master key is a file Plenum generates at install — mode 600, owned
  by the Plenum user, outside the database, backed up separately from it —
  or sealed to the host with `systemd-creds` (TPM where present) when the
  host supports it; same code, one setting. A passphrase at startup was
  rejected: Plenum must restart unattended. Secrets are write-only
  everywhere — screens, API, CLI and agent can set or replace one, never
  read it; the agent can attach a credential to connections but never sees
  the secret. Every set, replace and use is audited. Known limit, shared
  with every poller that keeps its own logins: root on the host can reach
  both key and database; what this stops is the realistic leak — a dump, a
  backup, a log, a copied config.
- **Nodes fetch logins from Plenum at run time; nothing goes in VOLTTRON's
  config store.** The config store is plain JSON on the node's disk, so a
  driver config carries only the reference and Plenum's URL. Each node
  gets its own token at `plenum node register`, shown once, kept by Plenum
  only as a hash; on the node it is a mode-600 file owned by the service
  user (sealed with `systemd-creds` where available) — the node's one
  local secret. The token is scoped to the credentials of the node's own
  connections, revocable and reissuable from Settings › Nodes, and every
  fetch is logged. A driver fetches over HTTPS at start, pinning Plenum's
  CA rather than disabling verification, holds the login in memory only
  (never disk, config store or log), and fetches again when the device
  refuses it — so a password change in Plenum reaches every node with no
  re-push. One small shared client library under `plenum-project` does
  the fetch for every Plenum-owned driver. Stock drivers that need no
  login (BACnet, Modbus) are unchanged; Learn runs in Plenum and decrypts
  locally. Trade-off accepted: a running driver keeps polling through a
  Plenum outage, but a driver starting cold waits until Plenum answers —
  preferred to caching logins on the node's disk.
- **Order.** The store ships first as 0.5.5 (store and master key, the
  write-only Settings › Credentials page, node tokens and the fetch API,
  the client library, audit, `rotate-key`); the Distech connection follows
  as 0.6.0 and references credentials through it.
- **Built as 0.5.5 — two details settled in the building.** Node tokens are
  issued only on the Plenum host (`plenum node token`), not from Settings ›
  Nodes as written above: the screens have no sign-in yet, and an HTTP route
  that mints a token would let anyone who reaches the web app fetch every
  login. Settings › Nodes shows each token (prefix, last used) and revokes
  it. Until there is sign-in, a reachable web app can still replace a secret
  or change a device's address — never read a secret — so Plenum stays on
  trusted networks; sign-in is the next gap to close before logins are used
  at scale. And the agent can attach a credential to a connection by name
  but has no tool that sets a secret: a secret typed into the conversation
  would travel to the model provider.
- **Sign-in, before any real login is stored** (0.5.6, the operator). With
  device logins in the store, an open web app becomes a way to steal them:
  change a controller's address to another host and the node sends that
  host the login on its next poll. So every `/api` route now needs a
  signed-in user, except sign-in itself and the node route (its own token).
  Plenum's own accounts, so any owner has sign-in with nothing else to run;
  identity-provider sign-in (OIDC) can be added beside it later, not
  instead. Industry-standard pieces: Argon2id password hashes
  (`argon2-cffi`), a random session token in an HttpOnly, SameSite=Strict,
  Secure cookie with only its SHA-256 stored, sessions ending after 12 h
  idle / 7 days / any change to the user, sign-in paused after repeated
  failures, unknown usernames costing the same hash time as known ones,
  cross-origin writes refused on the Origin header, every sign-in and
  account change recorded (`auth_event`). **Three roles** (the operator's
  call): admin — Settings: users, credentials, nodes, the model
  connection; operator — builds the model and data sources, learns and
  binds, runs the agent; viewer — reads. The server enforces them per
  route (`required_role`); the screens only hide what a role cannot use.
  The first admin is made on the host (`plenum user add NAME --role
  admin`) — the same trust boundary as node tokens; no default account
  ships. Edits made from the screens are now recorded under the user's
  name, not "screen".
- **The Distech connection** (0.6.0, with `volttron-lib-distech-driver`
  0.2.0). The operator's calls: credentials are never assumed per building
  — every controller picks its own, and an import asks per group; the
  operator adds the pilot controllers himself once it is deployed; status
  flags option (c). How it is built:
  - **v1 and v2, detected per controller**, by the rule an existing Distech
    connector and an existing Distech tool server, both in production use, proved live:
    `GET /api/rest` answering JSON that names v2, else
    `/api/rest/v1/info/device`. API, never model. The v2 differences are
    taken from what a live v2 ECLYPSE returned, not from the spec:
    `/services/...`, `property-references`, the `results` envelope, learn by
    one GET of the plural collection (`instance: -1` returns N copies of one
    object and is never sent), `"NaN"`, units as an enum mapped by a fixed
    table (unknown → no unit and a warning). Writes stay v1-only.
  - **One client for both sides.** Plenum's Learn imports the driver's
    client (it needs only `requests`), so a controller is learned exactly
    the way the node will poll it — no second Distech client to drift.
  - **Logins** are `secret://plenum/<name>` references in the device
    config; the node fetches them (0.5.5) and fetches again once on a 401,
    so a password replaced in Plenum reaches every node without a re-push.
    Learn decrypts in Plenum for the one request and records the use.
  - **Status flags, option (c):** read with the values in the same request
    and published as `<point>.statusFlags` only while a flag is set (plus
    one `[,,,]` when it clears), so the historian is not doubled by flags
    that are almost always clear. `sample` gains `in_alarm`, `fault`,
    `overridden`, `out_of_service` (migration 0018): parsed from the
    companion row at the same timestamp; false for a Distech point with no
    companion; null for kinds that do not report flags.
  - Still unverified until a live v2 poll: binary/multi-state values and
    status flags in a v2 bulk read.
- **0.6.1 — three fixes found using 0.6.0** (the operator's calls on the
  two screens).
  - **Ping, for every kind of data source.** Data sources › *Ping selected*
    (and *Ping* in a device's popup) asks each device the lightest real
    question its protocol has — not an ICMP ping, which proves a host is up,
    not that the device answers what we poll: BACnet reads the device
    object's name (through its router, one local port for the whole run);
    Distech REST runs the v1/v2 detection Learn and the node start with,
    with the controller's login, so "answered but refused the login" is
    told apart from "no answer". The result is shown on the row (response
    time, or the reason) and nothing is stored. It is the connector
    contract's `health`, per device (`Health` gains `latency_ms`); a new
    kind (Modbus, any later one) is not done until it has one. It runs from the
    Plenum host, like Learn; a ping *from the node* is for when nodes run on
    other hosts. Also `plenum conn ping` and the agent's `ping_devices`.
    Not yet seen live: the v2 login check (one object collection asked for
    with the login, since v2's detection request may not need one).
  - **The Tree's device pane filters by data source.** Its "Data sources"
    link to the other page is gone; in its place a dropdown — all, or one
    kind that has devices — narrows the pane to that kind. The pane no
    longer links out of the Tree at all.
  - **Removing an equipment removes its points whole.** A model point is two
    rows (`entity` and `point`); the cascade of 0012 deleted only the
    `point` rows, leaving entities that still held the topic identifier, so
    binding the same controller again failed on it. `remove` now deletes
    the points' entities, and migration 0019 makes it structural — a trigger
    removes a point's entity whenever its `point` row goes — and deletes
    the entities already orphaned.
- **0.6.2 — device status, and credentials move to their data source** (the
  operator's calls, after using 0.6.1).
  - **One status per device: unknown, ok, fail, disabled.** A separate
    "state" (open / closed) was considered and dropped: it describes a
    connector that holds a session open, and Plenum holds none — the node
    polls. The column is headed *status* (the row is already a device).
    Two kinds of evidence, read in this order:
    1. *disabled* — switched off in Plenum.
    2. *Polling*, for a device that has bound points and has ever sampled:
       samples within the last 3 poll intervals are ok; a device gone
       quiet is fail, whatever a ping said before. This is what keeps the
       status true after the day it was pinged.
    3. Otherwise *the last time Plenum asked it something* — a ping or a
       learn — ok or fail with the reason (`connection.check_ok`,
       `check_detail`, `checked_at`, migration 0020).
    4. Nothing asked, nothing arrived: unknown.
    The status is computed when devices are listed (`ops.device_status`),
    not stored, so there is no job to run and it cannot go stale. Ping no
    longer has its own column; it sets the status. Hover shows why and
    since when. Later, not built: a notice (email) when devices start
    failing — the status and its time are what it would be built on.
  - **Credentials are a data source's, not a setting.** They leave Settings
    for Data sources › *that source* › Credentials (under Discovery), with
    their activity. A credential now belongs to one kind of data source
    (`credential.source_kind`, the `connection.kind` it logs in to;
    everything stored so far is Distech REST) and attaches only to devices
    of that kind; a source that uses no logins (BACnet, Modbus) has no
    Credentials tool. **An operator manages them** — whoever builds out a
    source adds its logins — which supersedes "credentials are an admin's"
    above; a viewer still sees names only, and secrets stay write-only for
    everyone. The exposure is not widened in kind: an operator could
    already change a device's address and which credential it uses. Nodes,
    their tokens and the master key stay with an admin and the host. One
    store, one encryption, one `secret://plenum/<name>` reference — only
    where it is managed and who may manage it changed.
- **Modbus: points are built, not learned** (0.7.0; the operator's design).
  Modbus has no discovery — a device cannot say what registers it has — so
  where BACnet and Distech *learn* a device, a Modbus device's points are
  *built*: by hand now, by the agent from a maker's register list next.
  - **A built point is a learned point.** It is a `connection_point` like
    any other (its parameters in `attributes.modbus`), waits on the device
    unpolled, shows in the Tree's device pane, and is bound the same way.
    Nothing downstream of the device knows the difference. No migration.
  - **Every point is read live as it is built** (the operator, from how
    one tool the operator knew does it and another does not): change a parameter and the
    value on screen is read again from the device, before anything is
    saved, bound or polled. Guessing a register's setup one parameter at a
    time is the cost of Modbus; the editor also reads the same registers
    **every common way at once** — 16-bit signed and unsigned, 32-bit
    integer and float in each byte and word order, and one address lower
    for register lists that count from 1 — and the right one is picked by
    eye. Readings that are almost certainly wrong (a float that is NaN or
    astronomically large) are folded away, not removed.
  - **A point's parameters are the node driver's.** VOLTTRON has two Modbus
    drivers; Plenum builds for Modbus-TK (`volttron-lib-modbustk-driver`):
    an explicit table per register, real data types, scaling, and a
    register map kept apart from the list of points to poll — which is the
    shape of the templates to come. Table, address, data type, byte order
    (its `endian`), swapped words (its `Mixed Endian`) and scale (its
    `scale(multiplier)`) mean in Plenum what they mean there, and Plenum's
    live reads go through the same library (`modbus-tk`), so a point that
    reads right in the editor polls right on the node. Plenum always names
    the table; the driver's guess from type and writability is never used.
  - **Address:** `modbus://host:port/unit`. One form covers a device on the
    network and a serial device behind a gateway (the gateway's host, the
    device's unit id); devices behind one gateway are pinged one at a time,
    since they share a line.
  - **Ping** asks for one register — a built point's own when there is one.
    Any Modbus answer proves the device is there, an exception response
    ("no such register") included; a gateway reporting the device behind
    it silent is a failure.
  - **Read-only.** Plenum sends function codes 1–4 and nothing else.
  - **Order** (the operator's go): this release is devices, ping and the
    point editor. Next, templates (save a working device's points, apply
    them to the next device of that model) and the agent building a point
    list from a register document. Then the node: Modbus-TK installed and
    checked on the node, and bound Modbus points exported to it — until
    then a bound Modbus point is in the model but not polled, and the
    export says so.
- **0.7.1 — a device's points open under the device list** (the operator's
  call, after building the first Modbus point in the popup). Data sources ›
  select one device › *Points*: a panel opens between the device list and
  the agent with that device's points — what a learn found on a BACnet or
  Distech device (with *Learn* / *Learn again*), and on a Modbus device the
  points built for it, with *Add point* and the editor in the panel.
  Selecting another device while it is open shows that device's points. The
  device popup is now only the device: its settings, Ping, Disable, Remove.
- **A Modbus address is typed the way a register list writes it** (0.7.1).
  The first live point was a holding register a BAS shows as 43060: the
  leading digit is the table and the count starts at 1, so it is register
  3059 on the wire, and typing either 43060 or 3060 as a wire number missed
  it. The address field now takes that notation by default (43060 sets the
  table and the register; a bare 3060 counts from 1 in the table chosen)
  with the wire number shown beside it, and "wire (from 0)" as the other
  choice. Plenum still stores the wire number; this is how it is typed and
  shown. The notation is not guessed from the digits — 43060 is also a
  valid wire address — it is the format chosen.
- **Plenum's own BACnet client leaves 47808 to the node** (0.7.2, a fix).
  Learn and Ping opened UDP 47808 themselves. On a host that is also a node
  the node's BACnet proxy already has that port, so Plenum's bind failed,
  the library retried in silence, nothing was ever sent, and a ping left
  the device's status untouched (learn had worked only because it was run
  before the node was installed). Plenum now speaks from a port of its own,
  chosen by the operating system — a BACnet device answers the port a
  request came from — or from the one named in `PLENUM_BACNET_PORT` where a
  firewall passes only a fixed source port. If the port cannot be opened
  Plenum says so and records nothing about the device: a local fault is
  not a device's.
- **Units: one list, for every data source** (0.7.3; the operator: "if
  somebody picks kW, I want it to always be consistent" — and across the
  board, not only where a person types one).
  - **A point's unit is a row of the `unit` table, stored by its symbol,
    never free text** (migration 0021; `connection_point.unit` and
    `point.unit` reference it). 178 units to start: what buildings measure.
  - **Identity is QUDT, the symbol is the trade's.** Brick takes its units
    from QUDT, so each unit carries its QUDT IRI (the ground rule: use the
    standard). The symbol shown and stored is the one a BAS person types —
    `kWh`, `cfm`, `inH₂O`, `tonref` — because QUDT's own (`kW·h`,
    `ft³/min`) are not. Every QUDT identifier was checked against QUDT's
    published unit vocabulary, and the deprecated volt-ampere ones replaced
    by their successors. Five units have no QUDT unit (Δ°F, ΔK, Δ°C, pf —
    QUDT does not tell a temperature difference from a temperature) and
    carry none rather than a wrong one.
  - **Every source's spelling resolves to the list, or is kept as
    unmapped.** `unit_alias` holds the other spellings — the BACnet
    engineering-unit names, what the Distech driver reports, common
    variants — matched ignoring case, spaces, hyphens, underscores and dots.
    A symbol is matched exactly first: `mW` is not `MW`, and `mw` is
    neither, so it is unmapped. What the source said is kept beside the
    unit (`connection_point.unit_raw`). A spelling Plenum does not know
    leaves the unit empty and shows as **unmapped**; nothing is guessed.
    "No units" is no unit, not unmapped.
  - **Coverage is a number.** 186 of BACnet's 252 engineering units resolve;
    the other 66 (radiation, currency, a few rare ratios, and `tons`, which
    does not say tons of what) are listed in the test that counts them.
  - **An operator closes the gap, once.** Mapping an unmapped spelling to a
    unit (the pill in a device's points, `plenum units --map`, the agent's
    `map_unit`) adds the alias and gives the unit to every learned point
    that says it, on every device, and to their model points. The agent is
    told to ask when a spelling is ambiguous.
  - **Picked, not typed.** Where a person sets a unit (a Modbus point) it is
    a search over the list by symbol, name, quantity or any known spelling;
    what is not chosen from the list is not kept, and the API refuses a
    unit it cannot resolve.
  - A unit missing from the list is added by a migration, with its QUDT
    identity, like any other change to shipped vocabulary.
- **Modbus templates, and the agent on Modbus** (0.7.4; the operator's
  design for both).
  - **A template is a device's worked-out points, saved for the next device
    of the model** (`modbus_template`, `modbus_template_point`, migration
    0022). Saved from a device's Points; applied from there or, to several
    devices at once, from Data sources › Modbus › Templates. Applying
    *copies*: the points are ordinary built points on the device, a device
    keeps any point of the same name it already has, and a template changed
    or removed later leaves devices alone. A copy is the simple thing and
    the honest one — two meters of a model are often set up differently —
    so a template is where a device starts, and each point is still read on
    the new device.
  - **The register list is searched, never imported** (the operator: a
    meter's list is thousands of registers and "we use maybe 2 or 3").
    `search_register_list` returns the rows of an .xlsx or .csv that contain
    the words asked for, under the sheet's own headings. There is no
    bulk-import of a map and no library of makers' maps in Plenum.
  - **The agent builds the handful, and reads every one first.** Its tools
    are the screen's: search the list, read the device with a point's
    parameters (with every other reading of the same registers), make the
    point, save and apply templates, and the units list. Its instructions
    are the operator's method written down: ask which quantities; a list's
    register number usually counts from 1; five digits starting with 3 or 4
    are "Modbus notation" only when the document says so; judge each value
    against what the quantity must be and against anything the operator can
    read off the device; if nothing is plausible, say so and ask — never
    save a guess. It can find how a register is encoded. It cannot know
    what an undocumented register means.
  - **A third way to type an address: "register (from 1)".** One maker's
    list has plain register numbers above 30000, which "Modbus (43060)"
    notation would read as input registers. The format is still the
    operator's choice, never inferred from the digits.
- **Modbus polling: VOLTTRON's `modbus` driver, and scale in Plenum** (0.7.5).
  This replaces "a point's parameters are the node driver's" in the 0.7.0
  entry above, which named Modbus-TK.
  - **The driver is `volttron-lib-modbus-driver`, not Modbus-TK.** Checked
    before building: `volttron-lib-modbustk-driver` (its release and both
    branches) requires the 0.2 driver framework and cannot be installed on
    a 2.0 platform. The `modbus` driver's 2.0 release (0.2.1rc1, pymodbus
    in a shared proxy process) takes what Modbus-TK took per point — an
    explicit table, a data type, word order — and installs beside the
    BACnet and Distech drivers without changing a package.
  - **Points and templates did not change.** `driver_point` is the one
    place Plenum's parameters become the driver's: a `<` type for little
    byte order, and word order little when exactly one of swapped words
    and little byte order is set. Plenum still always names the table.
  - **Two libraries, held equal by test.** Plenum's live read is
    `modbus-tk`; the node's poll is pymodbus. A test decodes random
    registers both ways for every data type and byte/word order. The first
    poll of a real device is still compared with *reads now* (runbook).
  - **Scale is applied in `sample`, not on the node.** The driver's
    `transform` is declared and not implemented. Rather than fork the
    driver, the historian keeps the device's own number and the `sample`
    view multiplies by the point's scale (migration 0023); `raw` is
    untouched. Cost, accepted: a changed scale re-reads the point's whole
    history, so a scale corrects an entry and is not how a change on the
    device is recorded. If the driver gains `transform`, this stays —
    one place for scale, and history that can be re-read.
  - **Read-only on the node too:** every exported row is `Writable FALSE`.
- **Devices behind routers: both halves of the routing cache** (0.7.6, a
  fix). Since the first routed device was added, none had answered Plenum or
  the node, and the 2026-11-08 reading blamed the routers (BBMD registration,
  or routing only for their own subnet). A capture on the Plenum host showed
  otherwise: the router forwarded the request and the device's answer came
  back in about 100 ms. bacpypes3 keeps a route twice — the path (network →
  router) and each router's set of networks — and Plenum and the proxy fork
  set only the path. The request went out on the path; the reply was checked
  against the router's set, raised inside the library ("routing cache: no
  router") and was dropped, so the read timed out. `_install_route` and the
  fork's `install_static_routes` now fill both. The test replays the router's
  own reply frame through a real bacpypes3 application, so the fake
  application that hid this cannot hide it again. Lesson kept: a timeout
  from the library is not evidence about the network — capture before
  concluding. No BBMD or foreign-device registration is involved in reaching
  routed devices by unicast.
- **Draft-Mechanical: equipment is built on its own, top-down by what feeds
  what** (0.8.0; the operator's design, talked through the evening of
  2026-11-09). What it replaces: dragging a controller onto a room to make
  an equipment — "an equipment should be separated from the controller,
  because controllers often have points for several pieces of equipment".
  - **Its own workflow and its own tree**, beside Draft-Spatial, not inside
    it. One tree for everything is what the operator does not want: the
    mechanical order (what feeds what) is not the spatial order.
  - **Top-down from the plant.** Start at the chiller plant, then what it
    feeds (air handlers, fan coils), then what those feed (terminal units),
    then the spaces. The tree starts at equipment that nothing feeds and
    nothing contains.
  - **Three facts, each Brick's own, never merged.** `hasPart`: a plant is
    made up of chillers, pumps and towers; a part has one whole.
    `feeds`: upstream of — equipment to equipment, and equipment to a
    location. *Located in* (`equipment.location_id`, exported as
    `hasLocation`): where the box physically is. The one field had been
    standing for both "where it is" and "what it serves"; what it serves is
    now only `feeds`. Nothing new is stored — `relationship` has held
    `feeds` since 0001 — migration 0024 adds what keeps the rows honest.
  - **A plant is a thing, not a heading.** Brick's `Plant` is Equipment "that
    groups multiple pieces of equipment into a functional assembly" and,
    unlike a System, can have points of its own (plant tons, plant kW).
    Brick's Systems and Loops are collections and are not what is built on.
  - **Equipment to space is many to many, and never declared.** One question
    from the equipment's side — "what does this feed?" — covers a unit that
    feeds one room, one that feeds several, and a room with several units.
    Links are made from the mechanical side only ("when building out the
    mechanical we should be looking at it from the mechanical point of
    view"): the subject of `feeds` is always an equipment.
  - **An equipment with two sources is one equipment.** An air handler fed by
    the chiller plant and the boiler plant shows under both in the tree and
    is one row in the database; edits in either place are the same edit.
  - **Every node shows both directions**: *Fed by* and *Feeds*, each name a
    jump. A space in Draft-Spatial shows what feeds it up to where each
    chain starts, read-only.
  - **Where an equipment is, is never guessed.** A new top-level equipment
    takes the building the screen is showing; anything added under it has
    no location until the operator sets one — being fed by a plant says
    nothing about where the box hangs.
  - **A loop is allowed and shown once** (tower feeds chiller feeds tower):
    the tree names the repeat and does not open it again.
  - **Classes are picked from Brick's list, in words, never typed** — as
    units are.
  - Decided for the next release (0.8.1, points), not built here: points are
    dragged from a controller onto the equipment (or, for a point that
    belongs to no equipment — building pressure — onto a space in
    Draft-Spatial), a point belongs to an equipment or a space and never
    both, the drop asks for the standard name (Brick's point class, full
    name shown; a qualifier when one equipment has two; an owner-added name
    under a Brick parent when Brick has none), and dragging a controller
    onto a room goes away. Later: equipment templates, the agent matching
    points, the single-line diagram drawn from the same `feeds` rows.
- **The Brick that is packaged can trail the Brick that is published** (found
  building 0.8.0). `brickschema` 0.8.0 ships a Brick 1.5.0 built in June;
  the 1.5.0 on Brick's releases page was rebuilt since and has ten more
  classes — `Plant`, `Chiller_Plant`, `Boiler_Plant`,
  `Domestic_Hot_Water_Plant` among them. Same version number, different
  file. `plenum brick-load --file Brick.ttl` loads the published file; the
  load adds and updates classes and never removes one. Nothing is vendored:
  the ground rule stands (the standard is loaded from its release, not
  retyped), and an owner chooses which release.

## 2026-11-10

- **What an equipment is fed with: Brick's loops and systems, nothing on the
  link** (0.8.1). The operator's first use of Draft-Mechanical on a real
  plant: a heat recovery plant feeds air handlers chilled and hot water,
  reheat boxes hot water only, fan coils chilled water only — "how do we
  clarify that?" Two ways were on the table: a medium on each `feeds` link
  (picked from Brick's substances), or Brick's loops. Brick's `feeds` has no
  place for a medium, so the first is something Plenum would be making up;
  the operator's call: "we got to stick to the Brick model".
  - **A loop** is Brick's "collection of connected equipment; part of a
    System": Chilled Water Loop, Hot Water Loop, Condenser Water Loop, Air
    Loop. An equipment is on every loop it is connected to (`loop hasPart
    equipment`). The plant is on both water loops, the air handlers on
    both, the reheat boxes on the hot water loop, the fan coils on the
    chilled water loop.
  - **Air is a loop too.** Two air handlers into a common plenum are on one
    air loop, with the boxes downstream of it — the operator's own case.
  - **A system** is what loops belong to (`system hasPart loop`), and is
    where the kind of system is said: Brick has no heat recovery plant and
    no heat recovery chiller, but it has a Heat Recovery Hot Water System —
    "a hot water system in which the water is heated by recovering waste
    heat from another process, such as refrigeration". So the plant is a
    Chiller Plant on both loops, and the hot water system says heat
    recovery. Built with the loops, not after ("why wait?").
  - **Which loop a single link runs through is not derived.** It looked
    derivable (the loops both ends share) and is not: an air handler and
    its reheat boxes are both on the hot water loop, and the air handler
    feeds them air. Plenum shows the loops each equipment is on and the
    equipment each loop holds, and claims nothing per link.
  - Loops and systems are entities of kind `collection` with a Brick
    Collection class; migration 0025 gives them an optional location (so a
    building's are shown with it) and drops 0024's one-whole index — right
    for an equipment's parts, wrong for loops. The rule lives in `relate`:
    an equipment's part has one whole, a loop has one system, an equipment
    may be on any number of loops.
- **A space feeds equipment: the exhaust side** (0.8.1). Many zones have a
  supply box and an exhaust or return box; the second is fed by the zone,
  not by equipment. 0.8.0 let only equipment be the feeder ("links are made
  from the mechanical side"), which blocked exactly this. `feeds` now runs
  equipment → equipment, equipment → space, and space → equipment (Brick
  lets a Space feed Equipment); never space → space. The link is still made
  in Draft-Mechanical, on the box: the Spaces pane says whether a tick means
  "feeds this space" or "is fed by this space". A room in Draft-Spatial
  shows both directions. Brick has no exhaust-box class; it is a Variable
  Air Volume Box whose links say which side it is on. An exhaust box fed
  only by its room is where a chain starts, so it is top-level in the tree.
- **Points move to 0.8.2**: these two change how links work, so they land
  before points are built on them.
- **Explanations live in the help, not on the screens** (0.8.2). The
  operator on Draft-Mechanical after 0.8.1: it makes sense, but "it can be
  very confusing if someone is just looking at this for the first time" —
  two lists stacked with a line between them, "plus there's a lot of text
  everywhere". His calls:
  - **Take the explaining text off the screen.** The paragraph under the
    title, the empty-state hints and the sentences in the detail pane are
    gone; a section with nothing in it is not shown; a confirmation says
    only what it will remove. Hover tooltips stay — and are Plenum's own
    now (`data-tip`, `Tips.tsx`), since the browser's `title` tips did not
    show for him.
  - **One list at a time.** The left panel has two tabs, Equipment and
    Systems and loops; the tab follows what is selected, so a jump from an
    equipment to one of its loops changes tab.
  - **A Help button, and the agent reads the same help.** Help is files in
    `plenum/help/` shipped with the package: `ops.help`, `/api/help`, the
    Help button in the sidebar for the workflow that is showing, and the
    agent's `help` tool all return the same text, so the agent cannot
    explain a screen differently from its help. A test checks that every
    control the Mechanical help names exists on the page under that name.
    Only Draft-Mechanical has a topic so far; a workflow without one shows
    no button.
- **No commit button: Postgres is the workshop, the publish to ClickHouse is
  the gate** (decided 2026-11-10, nothing built). The operator's first
  thought was to build in a draft and commit when it looks right, out of a
  habit that a model changed constantly gets corrupted. It does not apply:
  every edit is one transaction, the database refuses the states the rules
  forbid, and every edit is logged. What a commit would be for is keeping
  half-built work from what reads the model downstream — and the only thing
  downstream reads ClickHouse, which is fed by a separate push. So edits
  stay immediate in every Draft workflow, and the deliberate "publish"
  belongs to the ClickHouse push when that is built.
- **Every equipment belongs to a building, chosen when it is added**
  (0.8.3). The operator, thinking ahead to thousands of equipment: names
  repeat — every building can have a VAV-101 — "so it makes sense that we
  should right away associate equipment with a building". 0.8.0 gave a
  building only to top-level equipment and left the rest unplaced; two
  VAV-101s could not be told apart in a pick list or by the agent.
  - **No new field.** The building is *located in*: a new equipment (and a
    new loop or system) is located in the building chosen in its add form —
    pre-filled from the building being shown, or from what it is added
    under; required on the screen. Set later to a floor or room, it is
    still that building, because the room is in it: one fact, not two that
    can disagree. `building` on each equipment in `mechanical` is derived
    (the Building its location is or is inside; above any building, the
    place itself).
  - **A plant that serves several buildings** is where it physically is — a
    building, or the site — and feeds equipment in the others; it shows in
    each of their trees through its links, as before.
  - **Names.** Lists show the building where names can collide. By name, an
    equipment, loop or system can be given as `Building/Name`; a bare name
    that matches several is refused with the buildings named, never guessed.
  - The operation still accepts an equipment with no location (an owner
    with no spatial model can build the mechanical side); the screen and
    the agent's instructions always give one.
- **Draft-Spatial does not list equipment** (0.8.3; the operator's call, "A").
  With every box located in its building, the spatial tree's building node
  would list hundreds of them — and the two trees were to be separate from
  the start. Draft-Spatial asks for the tree without equipment
  (`tree(equipment=False)`); a room still shows what feeds it and what it
  feeds. Making equipment there is gone with it: no *New equipment*, and a
  controller is no longer dropped on a room to become one (the action the
  whole mechanical design replaces). A point is still dropped on a space —
  a point that measures the space itself — and such points now show under
  the space, which they did not before. Until points land in
  Draft-Mechanical (0.8.4), binding a point to an *equipment* is by the
  agent or the CLI only.
- **Tabs: Systems and loops first, then Equipment** (0.8.3) — the loops are
  what equipment is put on, so they come first; the page opens on the tab
  last used.
- **Points go on equipment, named for what they are** (0.8.4; the
  operator's design).
  - A controller is not an equipment: one controller often carries the
    points of several. Equipment is built first; points are dragged from
    the device onto it (several at once), in Draft-Mechanical.
  - A point does not just land. Each is given a Brick point class, and the
    model point takes that class's full label as its name ("Zone Air
    Temperature Sensor"), never the controller's ("ZN-T"), which stays
    visible beside it as the source name. Bare `brick:Point` is refused: it
    says nothing.
  - **The pre-named list is Brick's** (about 960 point classes). Nothing
    was invented beside it.
  - **Remembered, never guessed.** The answer for a device name is kept
    (an `alias` of kind `point_class`) and offered the next time that
    device name is dropped. With no earlier answer nothing is offered. An
    agent may propose from name, unit and kind, and shows its table before
    binding; the operator decides.
  - **Two of the same on one equipment need a qualifier** (North/South,
    1/2), appended to the name. A duplicate name on one equipment or space
    is refused. A batch binds whole or not at all.
  - **A name Brick does not have** is added by the owner under the Brick
    class it is a kind of. It is stored beside Brick's classes
    (`own:Name`, IRI `urn:plenum:own#Name`), survives a Brick reload, and
    is exported as an `rdfs:subClassOf` the Brick class: Brick's own way
    of being extended, so the export stays valid Brick.
  - **Equipment or space, never both.** A point that measures the space
    itself (building pressure) goes on the space, in Draft-Spatial, through
    the same naming dialog. Migration 0026 makes the database hold this
    (exactly one owner) and removes a space's points with the space.
- **The logo** (0.8.4): streams gathered into one chamber. The files are in
  `docs/assets/` (full, dark, mono, mark); the app uses the mark in the
  sidebar and as the favicon, the full logo on the sign-in page.
- **Points are added in one place: Draft-Mechanical** (0.8.5; the operator's
  worry was two screens that both add points). Draft-Mechanical gets a third
  tab, Spaces — the spatial tree as somewhere to drop points — and a room
  shown under the equipment that feeds it takes points and can be selected.
  Draft-Spatial loses its Devices pane and the drop, and shows points
  read-only. The rule to teach: spaces are built in Spatial; equipment is
  built and points are placed in Mechanical.
- **A sensor is the equipment's point, and it is in one room** (0.8.5). A
  VAV feeds three rooms and has one temperature sensor. Brick already says
  it: the equipment `hasPoint` the sensor, the sensor `hasLocation` the
  room. So an equipment's point may carry where it physically is
  (`point.located_in`, migration 0027); the owner rule is unchanged (one
  owner, equipment or space). Most points have no location and need none.
  A point a space owns is where that space is. The three cases:
  a VAV's room sensor (owner the VAV, located in a room); a damper position
  (owner the VAV, no location); a sensor that belongs to no equipment —
  building pressure, a regulatory sensor a clinical team installed in an
  operating room — (owner the space). The Brick export now writes
  `hasPoint` for every point's owner, which it did not before, and
  `hasLocation` for a located point.
- **The agent panel shows what the agent says, not what it calls** (0.8.5;
  the operator's call). While it works the panel says so; the screen still
  reloads when the agent changes the model — and now does for its
  mechanical and point edits, which it missed.
- **Points show in the tree, under what owns them** (0.8.6; the operator,
  after placing points in 0.8.5). An equipment or a space with points
  expands to list them, on the Equipment and Spaces tabs, and a point just
  dropped appears there. An equipment's point located in a room is listed
  once, under its equipment — its owner. `mechanical(points=True)` returns
  them in the one request the screen already makes; the agent's `mechanical`
  does not ask for them (a building's points would fill its context) and
  reads an equipment's points with `tree`.
- **A point selected shows what it has, and what it has can be changed**
  (0.8.6). What it is (Brick's list again, never typed), its qualifier, its
  unit and where it is. Changing what it is renames it and replaces the name
  remembered for that device name: the correction is the answer. Where it is
  read from — device, name there, topic, kind — is shown and is the
  device's.
- **A unit set on a point is the operator's until given back** (0.8.6). A
  bound point took its device's unit again on every learn, so a unit set by
  hand would not have lasted. `point.unit_origin` (migration 0028; the same
  idea as `entity.name_origin`): `source` follows the device, `operator` is
  left alone by learn and by a Modbus point edit; *Use the device's* gives
  it back. Picked from the units list, like every unit.
- **The unit is a label; nothing in 0.8.6 changes a value** (the operator's
  call). Relabelling °C as °F does not convert the number. Converting units,
  scaling any point, and points computed from others (a virtual meter that
  sums two meters, or splits one across three buildings) are one question —
  a value Plenum computes instead of one a device sent — and it is hardest
  for utility meters. It is designed once, with Draft · Utilities, the next
  workflow after Draft · Mechanical, then applied to mechanical points.
  Until then the Modbus scale (0.7.5) is the only arithmetic on a value.
- **The product is Plenum; Draft is a workflow** (0.8.6). The browser tab
  says Plenum, and the sidebar shows the mark and the name with no "Draft"
  under it. The workflow picker still names Draft · Spatial and Draft ·
  Mechanical.
- **How version 1 is reached** (the operator's plan, 2026-11-10): after
  Draft · Utilities is built, one building is built out from nothing, end to
  end; what that turns up is fixed across everything built so far; the
  result is the first production version.
- **The line diagram: generated from the model, read-only first** (0.9.0; the
  operator's go on the scope and the version). Draft · Mechanical has a
  *Tree | Diagram* switch. The diagram is the same equipment and the same
  `feeds` rows as the tree (decided with 0.8.0), drawn top-down from the
  plant. It is the base Draft · Utilities will stand on.
  - **Nothing is stored.** The layout is worked out from the model every
    time, so the picture cannot disagree with it and there is no migration.
    A click selects, exactly as in the tree; the detail pane and its edits
    are unchanged, and an edit redraws the diagram.
  - **Parts are drawn inside their whole**: a plant is one box holding its
    chillers, pumps and towers. Parts with no links among them are set out
    in rows; once they feed one another the layout orders them.
  - **Rooms are not boxes.** A box says how many rooms it feeds (or which
    room feeds it, the exhaust side) and names them on hover. A building's
    rooms would bury the mechanical picture.
  - **A loop is a highlight, not a line**: pick a loop and what is not on it
    fades. Nothing about the medium is put on a link (0.8.1 stands).
  - **Terminal units are drawn as a block.** Found building it: an air
    handler's boxes laid out as one layer is a line a hundred boxes wide.
    Four or more equipment that end a chain and have the same sources are
    set out in rows inside one frame, with one arrow from each source to
    the frame. Every box is still there and still selected by a click;
    only the arrows are bundled.
  - **Libraries** (the candidates noted 2026-11-06, now used): React Flow
    (`@xyflow/react` 12, MIT) draws and handles pan and zoom; elkjs 0.12 —
    the Eclipse Layout Kernel compiled to JavaScript — places the boxes with
    its layered algorithm. elkjs is licensed EPL-2.0 OR GPL-3.0-or-later; it
    is used unmodified, as a dependency, and its built file ships in the
    wheel. Both load only when the diagram is opened, so the rest of the app
    is no heavier.
  - **Next, in this order** (the operator's question was whether building on
    the diagram, as some commercial tools do, is too ambitious; it is three steps, not
    one): 1 this, read-only; 2 linking by drawing — connect two boxes to
    make a feeds link, delete a line to remove one — which needs saved
    positions, since a layout that regenerates under an edit moves the boxes
    being edited; 3 Draft · Utilities on the same canvas, with meters,
    submeters and the computed values designed there. A split drawn on the
    canvas is a relationship; how much of a meter's reading belongs to each
    building is arithmetic and waits for that design.
- **Lines in the diagram are coloured by what they carry; boxes are not**
  (0.9.1; the operator, after using 0.9.0, chose lines only and these
  colours). Chilled water blue, hot water red, condenser water teal, air
  green, exhaust amber, anything else grey, with a legend of the ones in
  view. A link is still only `feeds` — nothing about the medium is recorded
  (0.8.1 stands) — so the colour is worked out for drawing:
  - **From what the upstream equipment is**, by Brick class and its parents,
    never by name: a chiller or chilled water pump sends chilled water; a
    boiler, hot water pump or heat exchanger hot water; a cooling tower or
    condenser water pump condenser water; an air handler, fan or terminal
    unit air. A line into an exhaust fan is exhaust.
  - **Not from the loops the two ends share**, which was the other way and
    is wrong on the most common line in a building: an air handler and a
    reheat box are both on the hot water loop, and the line between them is
    air.
  - **The shared loop is only the tiebreak**: when the class gives no answer
    (a generic equipment, a plant, one that is two water kinds at once) and
    the two ends are on exactly one loop together, the line takes that
    loop's colour. On two — the heat recovery plant feeds an air handler
    chilled and hot water, which is the operator's own plant — the line is
    striped in both colours (added while building: those would otherwise be
    the grey lines, and they are the main ones). Otherwise it stays grey —
    nothing is guessed.
  `mechanical` returns `carries` on each equipment and loop for this.
- **The product is named Plenum GDF — the Grounded Data Foundation for
  Buildings** (0.9.1; the operator's call, 2026-11-10). "Plenum" alone is
  generic and already used in software: Hyperledger's Indy Plenum is a
  Python package imported as `plenum`. "Plenum Fabric" was considered and
  dropped: Microsoft Fabric and Hyperledger Fabric are both data software,
  and to a mechanical reader plenum fabric is a duct. "Plenum Foundation"
  reads as a charity. GDF is the operator's own term for what this is.
  - **Now, where people see it:** the browser tab and sign-in page say
    Plenum GDF; the sidebar keeps the mark and the word Plenum, with the
    line under it; README, package description, API title and the agent's
    description of the product use the full name. The logo is unchanged.
  - **Not now:** the command, the import and the repository stay `plenum`.
    The published package name (`plenum-gdf`, if free) changes when the
    software is released, not before; that is the collision that matters
    and it is one line in `pyproject.toml`. Before release: confirm the
    PyPI name, a trademark search, the domain.
- **Before release: a pass on how the interface looks** (the operator,
  2026-11-10) — making it look professional. Not scheduled; noted so it is
  not lost.
- **The diagram draws everything in grey, or one loop in its colour**
  (0.9.2; the operator, after using 0.9.1). 0.9.1 coloured each line by
  what the upstream equipment is and striped a line whose two ends shared
  two loops; on the real plant most main lines came out striped and it read
  as broken. The operator's rule replaces all of it: with no loop chosen,
  all equipment is drawn and every line is grey — so what is unlinked or on
  no loop is seen and gets connected; with a loop chosen, only the equipment
  on that loop is drawn and its lines are the loop's colour (chilled water
  blue, hot water red, condenser water teal, air green). One loop, one
  colour, nothing worked out. The colour comes from the loop's Brick class
  (`carries` on a loop); `carries` on equipment, the class-to-medium rules
  and the legend are removed. The fading "highlight" of 0.9.0 goes too: a
  loop is now a view, not a highlight.
- **Security is checked on every change, and reviewed before release** (the
  operator, 2026-11-10: "best practices and … secure"). CI now fails a
  change on `ruff`'s security rules, a vulnerable Python or UI dependency,
  or anything that looks like a committed credential; `SECURITY.md` says
  how to report a problem and how to run the checks. The first run found
  nothing to fix: no vulnerable dependency; fourteen statements flagged as
  SQL built from strings, each read and found to interpolate only constants
  with every value bound (marked, so a new one fails until read); one SHA-1
  used as a short grouping key, now declared not for security. The review
  before release is in `docs/plan.md`.
- **The road to version 1** is in `docs/plan.md` (the operator,
  2026-11-10): Draft · Utilities; one complete building without points;
  points and duplication, with computed values; the leftovers. It replaces
  the shorter note above. Code that runs on the host is formulas for
  computed values and reviewed script files for one-offs — never Python
  typed into a page.
- **The diagram is editable: links are drawn, and a moved box stays** (0.10.0;
  the operator's go, step 1 of the road to version 1). It is done in Draft ·
  Mechanical first, where there is a real plant to try it on; Draft ·
  Utilities stands on the same canvas.
  - **A line drawn is `feeds`**, made by the same operation the detail pane
    uses, so every rule of the model applies unchanged. A line is removed
    by selecting it. A line to a block of terminal units is many links
    drawn as one and is not removed from the diagram.
  - **Places are the drawing, not the model.** `diagram_position`
    (migration 0029) holds x and y per box per picture. It is not in the
    edit log, and clearing it loses only an arrangement.
  - **Each picture keeps its own**: the same equipment sits differently in
    "all equipment", in one loop, in one building.
  - **The first move saves every box of the picture**, not only the one
    moved. A generated layout shifts everything when the model changes;
    saving one box and regenerating the rest would move the others out from
    under it. After the first move nothing moves but what is dragged, and
    new equipment is placed by the layout until it is dragged. *Reset
    layout* goes back to generated.
  - **Only whole boxes move.** Parts stay arranged inside their plant and a
    block's boxes inside the block; the plant or the block is dragged.
  - **The arrangement is shared**, one per picture for everyone, like the
    model. Per-person layouts were not asked for.
  - Not exposed to the agent: it reads and changes the model, and a layout
    is not the model.
- **Draft · Utilities: meters, built on the diagram** (0.11.0; the operator's
  go and answers, step 1 of the road to version 1). A third workflow. No
  points and no arithmetic.
  - **A meter is equipment whose Brick class is a Meter**, made, renamed
    and removed like any equipment. Draft · Mechanical now leaves meters
    out (`mechanical(meters=False)`): a meter is wired to meters and
    measures things; it does not feed them.
  - **Two links, both Brick's own**, stored as relationships like `feeds`:
    `hasSubMeter` (a meter and the meters under it — "one meter splits into
    two") and `meters` (what a meter measures). The operator: the first owner has all
    three kinds of thing measured, so a meter measures a building, a space
    or an equipment that is not a meter. A meter is under one meter at most
    and never under itself; what it measures is many to many.
  - **Which utility comes from the class**, never the name: the class that
    sits directly under Meter (Electrical, Gas, Water, Thermal Power, and
    an owner's own), with Chilled Water and Hot Water taken as finer than
    Water. Building Meter says where a meter sits, not what it measures.
  - **Steam, and whatever else Brick lacks**: `add_equipment_class` puts an
    owner's type under a Brick equipment class ("Steam Meter" under Meter),
    as `add_point_class` does for points. It is then its own utility.
  - **Meter ID and utility account are identifiers** — an entity's id in a
    named system, unique in it, the way a room carries its space-system
    code. Brick has nothing for either. Two systems are seeded, `meter-id`
    and `utility-account`: every owner has both, so nothing one owner's is built
    in. The operator: one account per meter; if a shared account turns up
    it becomes an attribute.
  - **Virtual is a mark**: Brick's isVirtualMeter, kept as the
    `virtual_meter` attribute and exported as Brick's property. How a
    virtual meter is calculated, and how a meter's reading is shared among
    three buildings, is arithmetic on points and is designed with points.
  - **The same rules as the mechanical diagram**: everything in grey, or
    one utility in its colour; drag to link, click a line to remove it; a
    moved box stays, per picture. A solid line is a submeter, a dashed line
    is measures. What is measured is a round box, drawn once.
  - **Known limits, on purpose for a first cut:** a space is added to
    "measures" by typing its exact name or code, since a picker over every
    room is its own piece of work; a meter with very many submeters is one
    long row (the mechanical diagram's blocks are not here yet); the two
    diagrams are separate components that repeat how places are saved, to
    be folded into one when the third diagram is built; identifiers are
    not in the Brick export, which has never exported any.
- **Plenum's id is the identity; another system's id is a name it also goes
  by** (0.11.1; the operator, 2026-11-10, on moving from the existing
  historian). The operator's worry: binding Plenum to the historian's records,
  against new records that match nothing in the time series. Neither: an
  equipment keeps its own id, and its record id in the system that holds
  its history today is written on it as an identifier — **Historian ID**,
  system `historian` (migration 0031) — exactly as a room carries its
  space-system code and a meter its meter ID. Optional, unique, on any
  equipment, meters included. Named for what it is, not for one product.
  - **Why now:** the first buildings are being built without points, and
    going back over every air handler to add an id before publishing is
    work done twice.
  - **What it is for:** the published model is joined to existing time
    series by it. "OR 5 is fed by AHU-3" becomes useful downstream once
    AHU-3 is also known as the record its points already hang from.
  - **Points get the same idea through their source**, in the points
    phase: a model point is the identity, where its values come from is
    replaceable, and each source carries that source's own id. For a
    change of source to keep one continuous series, a point must keep its
    earlier source with the dates it applied — it holds one source and no
    dates today. A requirement for the points phase, not built.
  - **In the published store**, three ways to use the id, least invasive
    first: join at query time; a column on the time series that is looked
    up from the published identifiers, added without rewriting history;
    rewrite history. The first two remove the need for the third. Chosen
    when the publish is built.
- **Publish is by layer and by building, and a building is published when
  it has been vetted** (the operator, 2026-11-10; refines "no commit
  button" above). Someone may use Plenum for the model alone and never
  publish, or publish spaces and equipment without points. The choice is
  layers (spaces; equipment with its links and loops; meters; later points
  and history) and buildings — not single items: a model is a graph, and
  half a chain published reads as a whole answer. A layer brings what it
  depends on. Before a building is published its gaps are shown, counted
  against the whole building. Not built; it follows the first building.
- **The road to version 1, as it now stands** (the operator, 2026-11-10;
  `docs/plan.md` has it): Draft · Utilities (done, 0.11.0); the pilot building built
  without points — mechanical by the operator, meters by a colleague, who
  also reviews how the interface feels; the pilot building vetted and published; a
  first pass on the interface; the rest of the campus, each building
  published when vetted; points; then a final interface pass and the
  release work.

## 2026-11-11

- **The agent, after the first table of real equipment** (0.11.2; the
  operator tried to build 31 pieces of equipment with Historian IDs through
  the panel). Three things went wrong — it could read only sample values of
  the file, it proposed a water source class for air source units, and it
  asked one question at a time — and reading the code for them turned up two
  more. This release is the guards and the class picking; building from a
  table is the next (0.11.3).
  - **The go rule is read from the tools.** Which tools needed the
    operator's go was a list kept by hand in the agent, and thirteen added
    since were never put on it: `add_equipment`, `add_collection`,
    `set_equipment`, `relate`, `unrelate`, `set_historian_id`, `set_meter`,
    `meter_link`, `bind_points`, `set_point`, `set_point_location`,
    `add_equipment_class`, `add_point_class`. The agent could commit those
    on a message where the operator had not said go. The rule is now every
    tool with a `commit` option, taken from the tool list itself, and a
    test calls each one without the go.
  - **The panel's agent reads what was dropped into the panel, nothing
    else.** Its file tools took any path on the host the service can read.
    A file argument (`file`, `out`, a `mapping` that is a path) is now held
    to the uploads folder, symlinks resolved, before the tool runs.
  - **A class is chosen by its definition.** `brick_class.definition`
    (migration 0032) keeps Brick's `skos:definition` (REC's `rdfs:comment`),
    filled by `brick-load`; `brick_classes` returns it. The agent is told to
    check it against what the operator said, to show the closest candidates
    when none fits, and to ask about an abbreviation instead of guessing.
    Brick 1.5.0 has no plain heat pump: what is nearest an air-to-water
    plant unit is the operator's call, or a type of their own.
  - **Many equipment are a table.** Until the table tool exists the
    instruction is: show every row, mark what is missing, ask for all of it
    in one message, and ask once what has one answer for many rows.
- **Over MCP, builds are off until an admin turns them on** (0.11.2; the
  operator asked what was recommended, with Claude Desktop next). In the
  panel Plenum hears the go. Over MCP it hears nothing: a tool called with
  `commit: true` committed, and the only check was the client's approval
  prompt, which can be set to always allow. Three ways were on the table:
  leave it to the client; a one-time code from the dry run that the commit
  must return (which the model can pass along itself, so it proves a dry
  run, not a person); or off by default with a switch. The third is the
  only real gate and is the same for every owner.
  - `setting.mcp_builds`, read on every call, so no restart. Set in
    Settings › MCP (admin) or `plenum mcp-builds on|off` for an owner with
    no web app.
  - Off means read and dry-run: `commit: true` is refused, and so are the
    six tools that write with no dry run (`migrate`, `brick_load`,
    `propose`, `propose_mapping`, `decide`, `ping_devices`) — marked where
    they are defined, and a test finds any write tool that is neither.
  - Only `plenum serve` is gated. The panel's agent uses the same tools
    under its own rule; the CLI and the screens are a person.
  - **Claude Desktop connects over SSH** (runbook §6b): it starts `plenum
    serve` on the host through an SSH login, so no port is opened and
    nothing new is exposed. The HTTP mode has no sign-in and is not to be
    put behind the proxy; the runbook said to, and no longer does.
- **Equipment comes in as a table, built whole** (0.11.3; the operator's go,
  after building 31 plant equipment through an assistant took 66 separate
  writes: "a powerful ingestion tool, simple, easy, fast"). `import_equipment`
  reads a file or rows given inline and builds every row in one transaction.
  - **A row is an equipment**: name, type, Historian ID, building, part of,
    fed by, loops, rooms fed. Several values in a cell are separated by `;`.
    Headers are recognized by a short list of names; `columns` says which
    is which for any other, so an export from another system needs no loader
    of its own.
  - **A type is answered once.** The `type` column holds the owner's word
    ("VAV"). Each distinct value is resolved by the caller's answer, an
    earlier answer (an `alias` of kind `equipment_class`, as point names are
    remembered), or because it already is a class name or label. What is
    left is listed once with how many rows say it and the classes it might
    mean, with their definitions. Never one question per row.
  - **Names are local to their building.** A reference is looked up among
    the table's own rows, then in the row's building, then everywhere, where
    a name that matches several is refused. Room 201 in a row for one
    building is that building's Room 201.
  - **Whole or not at all.** The dry run reports every row against the
    whole table; nothing is written while any row has a problem or a type
    is unanswered. The result pages its rows, problem rows first, so a
    table of hundreds fits what an agent is handed back.
  - **Run again safely.** A row whose equipment is already in that building
    is not made twice: missing links and a missing Historian ID are added.
    A different class or a different Historian ID is a problem and nothing
    is overwritten: the table does not win over the model silently.
  - **A table is sent once; the go builds a plan** (0.11.4; found building
    the first building over MCP: committing 215 rows meant sending all 215
    again, and nothing held the second copy to the one that was read). A
    dry run keeps the table and how it was read (columns, type answers,
    defaults, exhaust prefixes) in `import_plan` and returns its id.
    `plan=<id>` stands in for the file or the rows from then on.
    - Without `commit`, `columns`, `types`, `defaults` and
      `exhaust_prefixes` add to how the plan is read and it is shown
      again: an unanswered type is answered without the table.
    - With `commit` nothing else is accepted: what is built is what the
      last dry run showed. It is run against the model as it is at that
      moment, whole or not at all, as before.
    - A file's plan is the file as it was read; a change to the file after
      the dry run does not reach the build.
    - A plan lasts 24 hours, is built once, and is deleted a week after it
      expires. It is under the same guards as any build: the panel's go
      rule and the MCP builds switch.
    - The CLI is unchanged: the file is on the same machine, and reading
      it twice costs nothing.
- **A supply box and its exhaust box are two equipment, made from one row**
  (0.11.3; the operator, correcting how the first building was modelled in
  the system before). One controller runs both, and the earlier model had
  one equipment holding both sets of points. They are two (0.8.1: a
  controller is not an equipment; the room feeds the exhaust box).
  `exhaust_name` — or `exhaust_prefixes`, which names the partner from the
  row (VAV- becomes EAV-) — makes the partner: fed by the rooms the supply
  box feeds, feeding what `exhaust_feeds` names.
  - **The Historian ID stays on the supply box** (the operator's call). The
    old system has one record for the pair, and an id is on one equipment
    only. The exhaust box has none unless the table gives it its own; its
    points join history through their own source ids in the points phase.
  - **Brick has no venturi valve.** Whether those boxes get a type of the
    owner's under Variable Air Volume Box is the operator's to decide; the
    table takes either.
- **An agent can remove an equipment, a loop or a system** (0.11.3):
  `remove_equipment`, by `Building/Name`. It was possible only on the
  screens, which left an assistant unable to clear its own mistakes.

## 2026-11-12

- **The exhaust side is shown from the fan down** (0.11.5; the operator,
  after the first building's 215 exhaust boxes all landed at the top of the
  Equipment tree while their supply boxes sat under their AHUs: "it's
  confusing that EAV are top but not VAV"). The tree follows feeds downward,
  and on the exhaust side the air runs room → box → fan, so every box with
  nothing mechanical feeding it started a chain of its own. Now an equipment
  a space feeds (an exhaust or return box) is listed under the equipment it
  feeds, and a fan fed only by such boxes is a root. An AHU's own exhaust fan
  stays its part, with its boxes under it. The links are unchanged; only
  `roots` and the tree's walk read them the other way on that side. A box
  that feeds nothing yet stays a root, so it can be found and linked.
- **A name search on the Equipment tab** (0.11.5): typing lists every
  equipment whose name has the text, each row folded and openable, up to 200.
- **A second click deselects** (0.11.5; the operator): in Draft · Mechanical
  (tree rows, spaces, points, the diagram, systems and loops) and Draft ·
  Utilities (the diagram), clicking the selected item again clears it, back
  to the list it is in.
- **The sign-in page carries no note on how accounts are made** (0.11.5; the
  operator: "it's obvious"). The runbook still says how the first admin is
  made.
- **Agents look the mechanical model up; they do not read it whole**
  (0.11.6). Once the first building was built out (481 equipment with every
  link), `mechanical` returned ~0.9 MB of JSON: more than a model's context
  window (about 200,000 tokens), so the Plenum agent and Claude over MCP
  could no longer see what was there, and a larger window would not scale
  (every question re-reads everything, and the model grows with points and
  the rest of the portfolio). Three read tools answer what an agent asks in
  a few KB at any size: `collections` (loops and systems, member counts),
  `find_equipment` (by name or class, a line each, paged) and `equipment`
  (one in full). `mechanical` over MCP names every link by name only (about
  a quarter of the screen's form) and, past 100,000 characters, returns a
  summary that points to those tools. The screens keep the full form; they
  read the web API, not MCP.
- **Draft · Mechanical is worked one building at a time** (0.11.6; the
  operator). The help and the agent's instructions say so, and the
  summary asks for `under` when no building is given. Draft · Utilities
  is left as it is: a site's meters are few enough to read whole.

## 2026-11-13

- **The model is validated against the Brick it was built from, and what it
  found is fixed** (0.11.7; the operator, after HVAC zones turned out to be
  Brick's own answer to something built another way: "we need to always
  follow Brick... I'm worried there are other things you have missed"). The
  first built-out building was validated against Brick's shapes: 57
  violations, 13 warnings. Sorted, they were one fault in the check and
  three in the model.
  - **The check used a different Brick than the model.** `validate` loaded
    the copy packaged with `brickschema`; the host had loaded Brick's
    published release, which is newer under the same version number (see
    2026-11-09, the Plant classes). Classes of the release were unknown to
    the validator and reported as errors, and the release's own rules about
    them were never applied. `brick-load --file` now keeps the file it
    loaded (`brick_release`, migration 0034: the text, gzipped, with its
    name and hash), and `validate` uses it; the result names the Brick it
    was validated against. Loading the packaged copy again clears it. A
    host that loaded a release before 0.11.7 runs `brick-load --file` once
    more.
  - **What a plant, a loop or a system groups is `rec:includes`.** Brick:
    "Plants must use rec:includes instead of brick:hasPart for logical
    grouping", "Entities must not declare brick:isPartOf a Plant", and of
    loops and systems "should use rec:includes instead of brick:hasPart".
    All three were stored and exported as `hasPart`. `hasPart` is still
    right, and still used, for an equipment made of other equipment: an air
    handler and its fans. One relationship in Plenum ("part of"), two words
    in Brick, chosen by what the subject is (`part_predicate`): a
    collection or a Plant class says `rec:includes`, anything else
    `hasPart`. Callers (screens, agents, tables) keep saying `hasPart`;
    what is stored is Brick's word, so the export and anything published
    from these rows need no second translation. A class change to or from a
    plant restates its members. Migration 0034 restates the rows already
    there. Spatial collections (2026-11-02) already said `rec:includes`.
  - **A point's room is `isPointOf`, not `hasLocation`.** This corrects
    2026-11-10 ("the sensor `hasLocation` the room"). Brick's shapes:
    "Points cannot have locations; use 'isPointOf' instead". A point may be
    a point of more than one thing, so a VAV's room sensor is the VAV's
    (`hasPoint`) and that room's (`isPointOf`). `point.located_in` holds
    what it held; only the export changed.
  - **Left for the operator: an HVAC equipment may feed only HVAC
    equipment, a valve or a space.** That is Brick's rule on
    `HVAC_Equipment`, and a heat exchanger feeding a storage tank or a
    solar thermal collector breaks it (neither is under HVAC Equipment).
    It is a question about how the domestic hot water side is modelled,
    not a fault in how links are stored; nothing is changed for it.
  - Checked and conforming: a space feeding its exhaust box; a meter and
    what it measures; submeters; an owner's class under a Brick class;
    equipment in a building (`hasLocation`). A model built with every one
    of these validates clean against the published 1.5.0.
- **`validate_brick` counts its findings by what Brick said** (`summary`).
  Sixty blocks of SHACL report read as sixty problems; they were four.
- **A meter measures four kinds of thing, each picked from a list** (0.11.8;
  from the first person to build a campus's meters, and the operator). The
  detail pane offered buildings and equipment in one list and a box to type
  a space's exact name or code into, which read as "there is no way to say a
  meter serves a floor". Now: Equipment (one building's, with a filter),
  Space (building, then floor, then room), Loop or system, Custom.
  - **Loops and systems are new here, and are Brick's.** `meters` was held
    to a building, a space or an equipment; Brick's own shape for it is
    Equipment, Location or Collection. A makeup water meter measures the
    loop it fills. The other way on the table — an inlet equipment put on
    the loop, or the meter put on the loop — says a different thing (it is
    in the circuit), and would have been made up to carry a fact Brick
    already has a place for.
  - **A custom item is what only a meter knows**: an MRI, a transformer, a
    breaker panel (the operator: "we have meters that are for things like
    that"). It is equipment — Brick lets a meter measure nothing else that
    fits, and it takes a Historian ID — with a Brick class where there is
    one (Transformer) and the owner's own type under Equipment where there
    is not (MRI). `equipment.metered_only` (migration 0035) keeps it out of
    Draft · Mechanical: the operator's call. It is made, renamed, retyped
    and removed in Draft · Utilities.
  - **A custom item no meter measures is kept, and listed** (the operator:
    "just keep, we can change later"). It is on no picture then, so Draft ·
    Utilities lists it.
- **Water meters by what the water is for ship with Plenum, as additions to
  Brick** (0.11.8; the operator: "yes to both"). Brick has Water Meter, Hot
  Water Meter and Chilled Water Meter and nothing finer. Seven are added —
  Irrigation, Domestic, Fire, Reclaimed and Makeup Water Meter under Water
  Meter; Heating Hot Water and Domestic Hot Water Meter under Hot Water
  Meter — stored and marked exactly as a class an owner adds
  (2026-11-10), so the export says each is a subclass of its Brick parent
  and nothing passes for Brick's that is not. Migration 0035 adds them
  where Brick is loaded; `brick-load` adds them after a load. A hot water
  meter can also say which it is by what it measures (the Domestic Hot
  Water System): one says the kind of meter, the other what it is on.
- **Duplicate copies what a meter is, not what is one meter's alone**
  (0.11.8): type, building, the meter above, what it measures, the virtual
  mark. Meter ID, utility account and Historian ID are identifiers, each on
  one equipment only, so the copy has none; submeters and points are not
  copied either. The name is the meter's with its trailing number raised.
- **The diagrams, after a week of real use** (0.11.8). A box is as wide as
  its text (measured in the page's font; a block's boxes all as wide as the
  widest). Several boxes are gathered — Shift-drag, or Ctrl/⌘-click — and
  moved together. A click on the background clears the selection. Delete or
  Backspace removes the selected line. In Draft · Utilities a measured box
  can be selected and deleted from the picture: its links go, the thing
  stays in the model, and with several meters on it Plenum names them and
  asks once. A new meter is put in the middle of what is on screen. **Undo**
  (Ctrl+Z) takes back moves, links made and links removed, one at a time,
  for the picture that is open; making and removing a thing are not undone
  this way yet. Blocks are not resized by hand: a size per box would be one
  more thing to keep and one more thing to fiddle with.
- **Forms are a field to a line, each named** (0.11.8). A name box and a
  building list side by side read as one control.
- **A field keeps what was typed when the field beside it is saved**
  (0.11.8, a fix): saving a meter ID reloaded the meter and put both boxes
  back to what was saved, wiping an account number typed but not yet saved.
- **Add meter starts from nothing** (0.11.8): the selected meter is put
  aside while the form is open — it looked as if the new meter copied it —
  and Cancel brings it back. Duplicate is the action that copies.
- **A supply box and its exhaust partner are an HVAC zone** (0.12.0; the
  operator: "we need to always follow Brick"). Until now a supply box fed
  each of its rooms and each room fed the exhaust box: two lists that had to
  agree and, across a building of 215 pairs, did not always. Brick and REC
  have the thing that makes it one list: `rec:HVACZone` (Brick's own
  HVAC_Zone is the older name, replaced by it). The supply box `feeds` the
  zone, the zone `feeds` the exhaust box, the zone `hasPart` each room.
  Checked against the published Brick shapes before any code: no finding.
  - **A zone is a location, on its floor.** Brick's shapes want a zone to be
    a part of something spatial, so it sits in the location tree under the
    floor its rooms share — the building when they span floors — and follows
    them as rooms are added and taken off. The rooms keep their own place on
    the floor; `zone hasPart room` is a link, the one part-of between spaces
    that is.
  - **Draft · Spatial does not list zones.** A floor with a zone per box
    pair is not a spatial tree. It reads `location_spatial` (migration
    0036); a zone is still found by id, and owns points like any space.
  - **A box on a zone has no rooms of its own**, and a box has one zone.
    Making a zone takes over the rooms its boxes were linked to and removes
    those links; a later tick adds the room to the zone. A room may be in
    two zones: an open area two pairs share.
  - **Removing a zone loses nothing**: its boxes are linked to its rooms
    directly again.
  - **Which boxes pair up is the owner's to say.** The screen offers, first,
    the box on the other side whose rooms are the same — from the links, not
    from the names — and the operator confirms. `add_zones` takes the pairs
    for a whole building, all or none, dry run first. The zone's name
    defaults to the box's number (VAV-421: Zone 421; the operator's rule).
  - **What feeds a room reads through its zone**: Zone 421, VAV-421, AHU-1.
    A room still linked the old way reads as before; both are valid Brick,
    and a building is converted when its owner says.
- **The Equipment tab lists by what feeds it, or by zone** (0.12.0; the
  operator: "I have to go search for the VAV/EAV pair. They are not next to
  each other"). By zone: floor, zone, then its supply box, exhaust box and
  rooms; boxes with rooms and no zone are listed last.
- **The diagram draws one loop, as a loop** (0.12.0; the operator: "All
  equipment is too busy and useless… on Loops, we need to make sure it
  actually looks like a loop, not a tree"). "All equipment" is dropped; what
  is on no loop is listed under Systems and loops, so nothing is hidden by
  not being drawn.
  - **A water loop is a ring**: sources on the left, a supply line along the
    top, every other equipment hanging from it, a return line back along the
    bottom. A source is what nothing else on the loop feeds and that feeds
    something on it — said by the links, never by the class. The lines are
    the loop, not single `feeds` links (an air handler and its reheat boxes
    are both on the hot water loop, and the one feeds the other air), so
    they are not edited there.
  - **An air loop is a path, left to right**: air handler, supply boxes, the
    zones as one box, exhaust boxes, exhaust fan. Its arrows are `feeds`
    links and are edited as before.
  - Where boxes were put on a loop's old picture is not carried over: the
    picture is a different one.
- **A departure from Brick is an approved deviation, one finding at a time**
  (0.12.1; the operator: "in this case Brick is incorrect… a documented and
  approved deviation"). Plenum follows Brick, and that does not change. But
  Brick's shapes let HVAC equipment feed only HVAC equipment, a valve or a
  space, and a heat exchanger that feeds a domestic hot water tank or a solar
  thermal collector is a real flow: the first building had five such links
  (the finding left for the operator on 2026-11-13, above). The link stays
  as built.
  - **By finding, not by rule.** A shipped rule ("a heat exchanger may feed a
    tank") would cover every building with no work and would also wave
    through the same link made by mistake. Each finding is a person's
    decision: the entity Brick named, the link, the entity at the other end
    and the kind of rule, with a reason, who approved it and when
    (`brick_deviation`, migration 0037).
  - **Only what the check reports can be approved.** Approving runs the
    check; nothing is approved ahead of time. The check then lists it under
    `deviations`, not `violations`, and it does not fail the model. An
    approval the check no longer reports (the model or Brick changed) is
    listed as stale, to be revoked.
  - **Revoking keeps the record**; the finding is a violation again.
    Removing the link, or either entity, removes the deviation with it.
  - **An admin or an operator approves and revokes; a viewer reads.** On
    the screen and in the app's agent the name recorded is the signed-in
    person's. Over MCP nothing in Plenum knows who is asking, so the tool
    takes the person's name, is a dry run unless committed, and is a build
    (refused unless builds over MCP are on).
  - The check's findings are now also returned taken apart (`findings`:
    who, which link, to what), which is what the screen lists: Completeness
    has a Brick check section with *Approve deviation* on each finding.
  - When a building is published, its deviations are what `plenum
    deviations --json` (`ops.deviations`) lists; the publish step carries
    that list when it is built.
- **A shared name means the one in the new equipment's building** (0.12.2).
  Loops are named generically in every building ("Hot Water Loop"; the
  operator's rule, told apart by the building). Adding a pump to a building
  and putting it on "Hot Water Loop" was refused as ambiguous although the
  building was given. Now, when an equipment or loop is added with
  `located_in`, a bare name that several buildings have — the loops it is
  on, what it is part of or fed by, the system a loop goes under — is the
  one in that building, if exactly one is. With no building it is refused
  as before; `Building/Name` still names another building's (a plant that
  serves two). The table import already worked this way.
- **The MCP endpoint over HTTP is signed in by an access token** (0.13.0;
  the operator: "lets go ahead and fix this"; tokens first, the browser
  sign-in later, on his go). Until now `plenum serve --transport
  streamable-http` had no sign-in and was kept to the host.
  - **A token is its user.** A signed-in user makes one under Settings, for
    one client; it is shown once and only its SHA-256 is kept (as for
    sessions and node tokens). On every call Plenum finds the user and uses
    the role the account has then: a demoted or disabled user's tokens
    follow at once. Nothing is remembered between calls.
  - **The role decides the tool, as on the screens.** Viewer: the tools
    registered read-only. Operator: the rest. Admin: `migrate` and
    `brick_load`. `read_modbus` reads a live device and is an operator's,
    like its route. A viewer gets no dry run of a change.
  - **"Allow builds over MCP" is the master switch for both ways in**: off,
    nobody commits over MCP, whatever the role.
  - **Every token expires** — 30 days, 90 (the default) or a year, chosen
    when it is made; a user holds at most 20. A token also stops when
    revoked (its owner; an admin, anyone's), and all of a user's when an
    admin resets the password (a reset answers a lost or stolen one).
  - **Served by the web app at `/mcp`**, on the address and port it already
    has (the operator: "keep it on the existing 443"); `plenum serve` is
    stdio only. Stateless: each call is one request with its own token.
  - **A caller on the network names no path on the host**: a file argument
    must be a file in the uploads folder, for every role. Over stdio paths
    stay the host user's own.
  - **The person is in the record**: a change over `/mcp` is logged as
    `<user> (MCP)`, and who approved a deviation is the token's user, not an
    argument.
  - **Not built on the MCP library's OAuth settings**: those describe an
    authorization server Plenum does not have yet. The gate is a small
    check in front of the library's HTTP app; when the browser sign-in is
    built it issues these same tokens.

## 2026-11-15

- **A building can be hidden; a portfolio is loaded whole and worked a few
  buildings at a time** (0.13.1; the operator: "loading all the buildings
  but not displaying all the buildings... make them invisible but expose
  when i want them visible"). Plenum is to be where an owner's buildings
  come from, for whoever reads the published model, so every building the
  owner has goes in — hundreds, of which a handful are being modeled.
  - **Hidden is a screen setting, not a state of the model.** A hidden
    building keeps everything under it, is exported and will be published
    like any other; the tree, the building pickers and the `tree` tool
    leave it out until it is shown or hidden ones are asked for. It is not
    `operator-removed`: a removed location is out of the model, a hidden
    one is only out of view. Nothing downstream is told a building is
    hidden, so nothing downstream has a new thing to interpret.
  - **Only a building carries it.** What is under a hidden building is
    hidden with it. A site whose buildings are all hidden is hidden too
    (the operator: "hide the site"), and comes back when one is shown —
    derived (`location_hidden`), never stored, so there is one setting to
    get right. A site with no building yet is shown: it was just made.
  - **Naming a hidden building still finds it** (by name, code or alias):
    naming it is asking for it. Hide and Show are on the bar for a
    building; *Show hidden (n)* above the tree brings them all into view,
    dimmed and marked.
  - **A load can hide the buildings it makes** (`hidden=true` on
    `load_locations` / `quick_load`): the buildings already there keep
    their setting, so the ones being worked stay in view.
- **A building has other names** (0.13.1; the operator: "add 'Alias' option
  on each building so that we can add the different names a building may be
  known by"): a construction name, an abbreviation, the name before a
  rename. The display name stays one name.
  - **Buildings only** (the operator's call), several per building, case
    kept as typed and matched in any case.
  - **An alias is matched wherever a building is given by name** — the
    tree's root, a load's `under`, `Building/Name` for an equipment — so
    the name people say finds the building. Two buildings may share one
    (two "Annex"es): it is said when the second is added, and a bare name
    that then matches both is refused, never guessed.
  - **Stored apart from the learned dictionary.** The `alias` table is what
    a source's word means (2026-11-03); these are in `alt_name`, and the
    screens call them Alias, which is the operator's word.
  - **Exported as `skos:altLabel`** beside `rdfs:label` — SKOS is the
    vocabulary Brick itself uses for labels and definitions, so nothing is
    invented; published with the building when publishing is built.
  - The agent takes an alias from the operator and does not make one up.
- **Draft · Spatial is spatial facts only** (0.13.2; the operator: "Draft
  Spatial is for Spatial data, not mechanical or anything else"). The
  read-only *Fed by / Feeds* section in a location's details (2026-11-09)
  is removed: on a building it listed every equipment in it, and it was
  mechanical data on the spatial screen either way. What feeds a room is
  seen in Draft · Mechanical (the Spaces pane names it per room) and
  answered by the agent's `fed_by`; the route and the tool are unchanged.
  The rule for what goes on which screen: a fact is shown on the screen of
  the workflow that owns it, and nowhere else.

## 2026-11-16

- **The publish of the model is designed** (`publish.md`; nothing built).
  The operator's calls, in the order they were made:
  - **New tables beside the old, never into them.** An owner with an older
    reference schema runs both; the old one is dropped only when every
    building is built, published and proven, and readers move over in one
    step, not building by building.
  - **Everything a reader needs is built in Plenum** and published from it:
    buildings, floors and rooms as well as equipment and meters, whatever
    source first supplied them. Someone starting from nothing builds only
    in Plenum.
  - **Written for a model to read.** The reader is an agent writing SQL.
    One table per fact; every chain walked at publish time (`serves`);
    names beside ids; no maps or arrays; a description on every table and
    column; a `coverage` table so "not built yet" is never read as "none".
    The full graph (`entity`, `relationship`, `attribute`) is published
    behind the flat tables, not in place of them.
  - **Plenum's id is the key**, the codes people use ride beside it, and an
    id from the existing historian is its own column: that column is what
    carries an owner from the old time-series to the new model, and what
    lets anything keyed on an old id be re-pointed once.
  - **A person publishes; never a schedule.** Someone may stop halfway
    through a building. This is the "deliberate act" of 2026-11-10, now
    with its shape: a Publish page, per building, with a confirmation.
  - **Per area as well as per building** (spatial, mechanical, utilities),
    because each area already has its own tables and two people build one
    building at different times. Asked for only if it is not fragile: it
    is the smaller operation, and nothing finer than an area is offered.
    Spatial is published first; a link across areas or buildings publishes
    when both ends are.
  - **Plenum writes, and makes its own tables.** A pull by the store or a
    change stream is a mirror and would publish half-built work, so the
    options noted 2026-11-06 are for time-series only. The store's
    administrator makes an empty database (`plenum` by default) and an
    account with full rights on it alone; Plenum creates and alters the
    tables from there.
  - **The owner's meter number joins meters to billing data**, not the
    utility account: one account may cover many meters (the operator has
    one covering ten buildings), and each meter's own number is unique.
    Billing data is the owner's and stays outside Plenum; the contract is
    that one column.
  - **Points and accounts are reserved, not designed.** A `point` table
    and an `account` table have their place so nothing is redone; points
    are their own piece of work.
  - **Proven by test, then changed if it fails.** One fully built building
    is published and an agent is run against a set of questions with known
    answers; a miss changes the table, not the prompt.
- **Follows from the above, not yet built or decided:** with current rows
  only in the store, R-27's "pin a version" becomes "Plenum keeps the
  previous publish and can publish it again".
- **Several meters may carry one utility account (0.13.3, migration
  0040).** An identifier's value was on one entity only, in every system
  (0001). That stays the rule, held by the database, for every system but
  the ones marked shared (`source_system.shared_ids`), and
  `utility-account` is the one marked. The meter ID and the historian ID
  are unchanged: one equipment each. A meter that shares its account names
  the others, on the screen and in the `utilities` read. Consequence: an
  account number no longer picks out one meter, so giving a meter by a
  shared account is refused as ambiguous, with the meters listed. Accounts
  as things of their own (the reserved `account` table) are still not
  built; this only stops the number being refused.
- **The publish is built, first step (0.14.0, migration 0041):** the
  connection, the tables, the Publish page, the building list and the
  spatial area. What was settled in building it:
  - **Plenum keeps what it published and loads the store from that.** Each
    publish stores its rows in Postgres and reloads every table from the
    kept rows, swapping each in whole. The alternative, changing one
    building's rows inside the store, needs the store and Plenum to agree
    about what is there; this needs nothing of the store but an empty
    database, repairs a store that lost its tables, and needs no `ALTER`
    when the design changes. The cost is that every publish rewrites whole
    tables. They are small; if `serves` proves otherwise, only the tables a
    publish touches are reloaded.
  - **"Changed since" compares rows, not dates.** A date misses a removal
    and a rename of something a row only names. The rows that would be
    published are hashed against the rows that were.
  - **The building list is published on its own, and first.** It belongs to
    no one building, and every other table points at it.
  - **A code is the space source's own id, whole.** `room_code` is
    `0042-02-2305` when that is what the source calls the room; the name
    people use is `room_name`. Nothing is parsed out of either.
  - **`room_area`, not `area`.** The design named two columns `area`: a
    room's floor area and the publish area. One name has one type in every
    table, so the room's became `room_area`.
  - **ClickHouse over its HTTP port, with its own Python client**, which
    becomes a dependency of the wheel. The password is in the credential
    store; the rest of the connection is settings an admin changes.
  - **No MCP or agent tool publishes.** The service layer has the operation
    and the command line and the page call it; an assistant does not,
    because a person publishes.
  - **Not built:** keeping the previous publish to publish it again (R-27),
    the reserved `point` and `account` tables (made when they are
    designed), mechanical and utilities.
- **The mechanical area is published (0.14.1, no migration):** `equipment`,
  `zone`, `room_zone`, `loop`, `loop_member` and `serves`, with the full
  record. What was settled in building it is under `serves` in
  `publish.md`; the two that depart from the design as first written:
  - **`medium` is filled only where every equipment on the chain shares
    exactly one loop medium, and a pair has one row.** A row per shared
    medium would say an air handler sends its reheat boxes hot water. An
    empty `medium` with `loop_member` beside it says nothing false.
  - **`serves` is worked out at load from the published buildings' direct
    links.** Kept per building, a chain across two buildings would be only
    as new as the older of their two publishes.
  Also: a chain stops at a room; equipment in no building is in no publish
  and is named on the Publish page; "changed since" is measured per area
  (`AREA_VERSION`), so new tables do not make every published building read
  as changed; and assistants get a read-only `publish_status` tool and are
  told, in the instructions they share, that publishing is a person's.
- **The utilities area is published (0.14.2, no migration):** `meter`,
  `meter_measures` and `building_total`, with the full record. What was
  settled in building it is under Utilities in `publish.md`; the one that
  departs from the design as first written is the fourth `building_total`
  status, **`shared`**: a meter that measures several buildings, with no
  shares held, must not read as each building's own total. Also: a meter
  belongs to every building it is in or measures, so one building's publish
  is complete on its own and the store keeps a meter once; `building_total`
  is worked out at load, as `serves` is; and the store now has a `Bool`
  column type for `is_virtual`. With this the three areas of the design are
  built; `point` and `account` stay reserved.
- **Equipment is also listed by type (0.18.11, no migration, 2026-12-03).**
  The Equipment tab listed equipment by what feeds it and by zone: both
  answer "where does it sit", and neither answers "what does this building
  have". The third list is every equipment once, under its kind, by name.
  Grouped and folded, not one long list: a building has a few hundred boxes
  and a portfolio over a thousand, so a flat list is mostly scrolling and
  would need a cap; a line a kind with its count is the inventory at a
  glance and cuts nothing off. The kind is the equipment's own class, as
  built: no rolling up to a parent class, which would be a second grouping
  to explain.
- **A Brick release is checked before it is loaded; small fixes found
  binding a building's points (0.18.10, migration 0048, 2026-12-03).**
  - **An upgrade is two steps: check, then load the file that was
    checked.** A newer Brick went in on the host with `brick-load`, and
    nothing said what it changed for this model. The check runs the model's
    Brick check twice, against the Brick in use and against the new
    release, and reports only the difference: new findings, findings gone,
    approvals Brick no longer reports, approvals whose rule Brick reworded,
    and the classes the model uses that it deprecates or drops. The file
    and that summary are kept as the pending release (one row), so loading
    does not check again and cannot load another file; a pending release
    is refused if the Brick in use changed since it was checked.
  - **An upgrade does nothing to an approved deviation.** An approval was
    never a standing exemption: every check matches approvals to its
    findings again by the entity, the link and the kind of rule. So an
    upgrade has nothing to carry over, and nothing is auto-revoked or
    auto-approved. What it adds is the one thing that matching cannot
    see: a rule that still fires on the same link, in other words. The
    reason a person wrote was for the old words, so both are shown.
    Not chosen: revoking a reworded approval (the model did not change,
    and the building would fail its check until a person came back), and
    matching on Brick's message (every rewording would silently drop the
    approval).
  - **The file comes in the request.** The screen's upload goes straight
    to the check and is never a path on the host; it is an admin's, like
    `brick_load`. Over MCP it is a file in the uploads folder, and the
    load is a build.
  - **Not chosen: asking Brick's site for the newest release.** A Plenum
    host often has no route out, and a release is a decision someone
    makes, not something to be nagged about. The page says which release
    is in use; someone looks for a newer one.
  - **Not in this release.** Moving the model off a deprecated class (the
    page names the class and its replacement; the change is made where the
    equipment or point is). A history of upgrades beyond the release in
    use and what it replaced.
  - **A point says whether it is sampled, by the device's rule.** A sample
    within three poll intervals is sampling; the same rule as a device's
    status, so the two cannot disagree. "History from" is the oldest
    sample still kept, so it moves when a day is dropped by retention. On
    the point's panel only: a mark on every point of a building belongs
    with the checks data cleaning will need (flat lines, gaps, values out
    of range), not as a one-off.
  - **A device point's object is derived, not stored again.** `AV1` is
    read from the identifier Plenum already keeps (`analogValue,1`,
    `analog-value,1`); a Modbus point shows its table and address. An
    identifier that is not a type and an instance shows nothing.
  - **Every list of equipment opens to points.** Only the feeds list
    did; a zone's boxes, the boxes on no zone and the equipment on no loop
    were plain rows, and a loop's own points were only in the side panel.
    Those rows open to points and nothing else: what an equipment feeds is
    the feeds list's to show.
  - **The driver is stopped just after the minute.** Read from the
    platform driver's scheduler: after a start it polls from the next
    minute boundary and publishes one interval later, so a stop and a
    start inside one minute cost one sample and each boundary the driver
    is down across costs one more. The sync now waits, under a minute,
    for :03 when that saves a boundary. The 0.18.9 note's "half a second
    per device, one missed sample" was an estimate; measured, it is 0.85 s
    a device, and 46 devices stopped at :4x missed two.
- **The warning sits where it is fixed, and the building a screen shows
  is in its heading (0.18.8, no migration, 2026-12-03).**
  - **Totals that add several meters are off the Publish page.** 0.18.7
    folded the list; it still did not belong. It is a review of the
    utility model, not a publishing state; nothing on Publish can change
    it; and with 36 entries, most of them right (domestic and fire water,
    meters several buildings share), it had stopped being read. Utilities
    already marks each such total under Building totals, in color, with
    the meters named. Publish now says it once, for the one building, in
    the box a person confirms before that building's Utilities go out.
    `publish_status` still returns `added` for a client that asks.
  - **The building is part of the heading on Mechanical and Utilities.**
    It was a small select at the right above one pane, while it decides
    what every pane holds. It is now beside the screen's name, heading
    size, and tinted in the accent when one building is chosen. One shared
    component (`BuildingScope`), so the two screens cannot drift. Utilities
    now names the site with the building, as Mechanical did.
- **A node is not handed devices while it polls; what an assistant builds
  it can also hand in (0.18.9, no migration, 2026-12-03).**
  - **Device configs are stored with the platform driver stopped.** Binding
    41 routed devices at once stopped every device on the node from
    sampling for three minutes. The cause was read from the node's log:
    `volttron-platform-driver` 2.0.0rc9 builds a whole new poll schedule
    for each device it is given while running and never clears the ones
    before, so the k-th device of a batch leaves every device polled k
    times over (four devices logged 271, 541, 813, 1,086, 1,360 schedule
    lines; forty logged 208,420 in 70 seconds, then ran out of sockets).
    The restart the sync does afterwards clears it, which is why one or two
    devices never showed it. The sync now stores the registry of a new
    device while the driver runs (no device config names it yet, so the
    driver is not told), stops the driver, stores the device configs, and
    starts it, whatever happened in between. Not chosen: a fork of the
    platform driver (a second fork to carry, for a fault the sync can stay
    clear of), and smaller batches (the pause is the same and the person
    has to know). The fault is upstream's to fix and is to be reported.
  - **`upload_table` is the one write the builds switch does not hold.** It
    writes a file in the uploads folder and no model, and a connection that
    reads and dry-runs needs it to have anything to dry-run. It is named in
    `FILES_ONLY`, and the test that holds every tool writing with no dry
    run to the switch lets that set through and nothing else.
  - **A draft's open questions are not decisions about the model.** Home
    said "39 decisions waiting from 3 file loads"; all 39 were the pending
    proposals of three mapping drafts that were proposed and never built
    (replaced by another draft, or loaded another way). Nothing in the
    model waited on them, the line gave no way to act, and no tool listed
    the scopes. Home now counts only a source's disagreement with an
    operator's edit (`source_name`, `source_parent`); `proposals` with no
    scope lists every scope with something pending; `discard_draft` marks
    a draft's pending proposals superseded. Not chosen: a clear button
    (it would also clear a real disagreement), and clearing by `decide
    reject` (a rejection is counted against the alias, so 33 rejected
    room types would stop Plenum proposing the right class next time).
  - **`use_read_multiple` is removed, not wired.** The BACnet driver
    declares it and batch-reads whatever it says. The "no response" that
    made single reads look worth trying was an I-Am that never reached the
    node (runbook §8.5), nothing to do with how a read is sent. A setting
    that would work only after a change to the proxy is one more thing to
    carry for no device known to need it.
- **The Publish page is laid out for a portfolio (0.18.7, no migration,
  2026-12-02).** The page was designed with three buildings on it. With 83
  it was one flat table with a "not published" pill on every area nobody
  had built (79 of them under Mechanical), an "up to date" pill on 71
  buildings with no rooms, 36 added-together meter totals written out in
  one paragraph of 7,000 characters, and a history table that grew with
  every publish. The person publishing could not see the one thing the
  page is for: what needs publishing.
  - **The answer first.** One line: how many areas in how many buildings
    need publishing, with Publish all beside it, or that everything built
    is up to date.
  - **Buildings by site, folded when they need nothing.** A folded site
    says how many of its buildings have each area published. The page
    opens on the buildings that need a publish while there are any.
  - **A state only where there is one.** Nothing built and nothing
    published is a dash. A building with no rooms whose record is out
    says "record only". "Publish again" is on every published area and
    shows when the row is pointed at, so the buttons on the page are the
    ones that do something new.
  - **Lists are folded until asked for**: the totals that add several
    meters (a table, one meter per line) and the recent publishes (the
    last one stays on its line). The page always showed the last 25
    publishes only; every publish stays in the `publish` table.
  - **Nothing behind the page changes**: the same status call, the same
    two confirmations, the same roles.
  - **Not in this release.** Publish one site at once; a full publish
    history with a filter.
- **A missing flag says which load set it, and a person can answer it
  (0.18.6, migration 0047, 2026-12-02).** A one-building file was loaded
  as a site's building list. The load took the file as the full list, as
  designed, and flagged the site's other 38 buildings "no longer listed".
  Nothing was removed; the site's spatial area was held from publishing by
  `missing_unresolved`, which "closes by a review decision" that did not
  exist. Only a later load listing a location again cleared a flag.
  - **The decision exists.** `review_missing`: still there, the file was
    not the whole list. It takes the flag off and keeps who, when, why and
    what the flag was (`missing_review`). The other answer, retire, is to
    remove the location: a removed location no longer counts as unreviewed.
  - **A flag records its load** (`identifier.missing_run`), so one load's
    flags are listed and undone as one. Existing flags found their load by
    the timestamp the two share.
  - **A file cannot say whether it is the whole list; the person can.**
    `partial=true` on a load adds and updates and flags nothing: the way to
    add one building. `under` does not do this: a site's row with one
    building under it reads as "this site has one building" either way.
  - **The dry run says the consequence first, in words**, with the names:
    it had been one count among several, and was read past.
  - **Not built, on purpose.** Plenum does not guess from a file's size
    whether it is an addition, and a load does not ask for the count to be
    typed back. The person loading is expected to read the dry run; what
    was missing was a way to undo it when they did not.
  - **Not in this release.** A button behind the Home line (the review is
    with the assistant, as the other completeness lines are), and a
    `partial` tick in the Spatial load form (the API takes it).
- **A virtual total gives way to the meters under it (0.18.5, no
  migration, 2026-12-02).** Found by the first person to model a site
  whose utility meters each serve several buildings: a virtual site total
  over three buildings, a real meter for one of them (typed a Building
  Meter) and a real meter the other two share. 0.14.3's "never a meter
  under another counted one" read the two from the site total, which also
  holds the third building's separately metered use, and passed over the
  meter that measures just those two. A virtual meter is a sum of the
  meters under it, so the ones under it that measure the building say the
  same thing more closely and nothing is lost by reading them. The rule
  stays in `utilities.counted`: with no building meter typed, a virtual
  meter that has another of the set under it is left out, and what is left
  follows the old rule. A typed building meter is still the person's
  choice, a virtual one included. A real meter over a real meter is
  unchanged: the lower one may measure only part. Still `shared` where the
  meter read measures another building too; Plenum holds no shares.
- **A building's total is read from its building meter (0.14.3, no
  migration).** Found by reading the first real building's meters for the
  test: the utility company's electric meter and the owner's own both
  measured the building with no link between them, and `building_total`
  would have listed both. The operator's calls: which meter is used must
  be said directly, not by which is drawn on top, because an owner may want
  their own meter used and the utility's is still upstream of it; and a
  person new to Plenum has to be told what the choice does. Brick's
  Building Meter is that statement, so the rule is: the meter typed as one
  is the total; with none typed, every meter that measures the building;
  never a meter under another counted one. `utilities.counted` is the one
  place the rule lives, for the screen and the publish.
  - **Shown where it is built.** Draft · Utilities lists each building's
    total with the meters read for it and the ones left out; a total that
    adds several meters is said in words there, on the Publish page, in
    `plenum publish status` and to the assistants (`utilities` → `totals`,
    `publish_status` → `added`). Nothing is refused: two services are added
    and that is right.
  - **Said to the reader.** `meter.is_building_meter`, and on
    `meter_measures` `counted_in_total` with `total_meter_id` /
    `total_meter_name`: a meter that measures the building and is not the
    total names the one that is, and where one is the other's parent their
    readings should match.
  - **Not done:** a recorded "these two are separate services" that clears
    the notice (it would need a migration, and the notice costs nothing),
    and drawing a sum as a virtual meter above the meters added, which
    waits for the virtual-meter work.

## 2026-11-17

- **Plenum is three parts: model, ingestion, storage** (`architecture.md`,
  "Three parts"; docs only). The operator's framing, from reading how a
  cloud historian separates its rarely-changing model from its point data:
  the model and ingestion are different functions with different technical
  builds and each needs its own focus, and storage is a third part, not
  either of theirs. ClickHouse is the store today for its analytical
  strength, not as a fixture. What follows:
  - **The point is the seam.** The model owns identity and meaning;
    ingestion owns values; storage joins them on the point id.
  - **Each part is replaceable at its contract**, so a better collector,
    a better way to model, or a better store changes one part only.
  - **Contracts:** model → storage is defined (`publish.md`); model →
    ingestion (the point list) and ingestion → storage (the sample table)
    are the points work; storage → readers is a known coupling (a reader queries
    ClickHouse SQL directly), written down, not solved.
- **An attribute load takes its rows in the call (0.14.4, no migration).**
  Found loading gross area and year built for the owner's buildings from a
  published list: over `/mcp` there was no way in but a file the operator
  uploads by hand, so the assistant fell back to one `set_attribute` per
  value, which is slow and records "the operator said so", not the source.
  The operator's call: the MCP server comes first, so it must be able to do
  this itself. `load_attributes` now also takes `rows` and `spec` (the
  mapping file's sections as a dict), the way `import_equipment` takes a
  pasted table: a dry run keeps the rows as a plan, and `plan` with
  `commit` loads exactly what was shown, once, within 24 hours.
  - **Same rules as the file.** Matched on a named source's identifier,
    nothing created, unmatched rows reported, source and reference on every
    value, and refused unless builds over MCP are on.
  - **Checked harder than a file.** A file is something an operator placed
    on the host; rows come from a client on the network. The source's code
    is held to lower-case letters, digits, `-` and `_`, the kind to the
    four the schema knows, and a load to 5,000 rows.
  - **`type = "integer"`** in a mapping stores a whole number (a year as
    2024, not 2024.0 or "2024") and refuses a value that is not one.
  - **Not done:** matching by name. A source with only names is matched by
    the assistant, shown to the operator, and loaded by identifier for the
    rows they approve.
- **A building is published without a building list first (0.14.5, no
  migration).** The operator's point: the list of every building is
  particular to an owner who could pull one from a space system; others
  build one building at a time, and for them "publish the building list
  first" is a step that means nothing. His first thought was to make the
  list part of spatial. Kept apart instead, on these grounds: a building
  with no rooms must still be listed so a reader can say it exists and is
  not published; a fact changed on many buildings should be one publish;
  and an empty spatial area published to get a building listed would call
  published something nobody checked. His call: go this way and see how it
  looks; it may change.
  - A building's spatial publish makes that building's own record, and its
    site, current in the store. Only that building's: another building's
    half-edited record is not sent with it.
  - The list publish stays as "Building records, Publish all", for a
    portfolio, and says how many records the store does not hold as they
    are now.
  - "Publish all changed" publishes again every area published before and
    changed since, in one transaction with the store loaded once. Never a
    first publish.
- **An equipment and a meter take aliases too (0.14.6, no migration).**
  From the second test run against the published tables: people ask for
  equipment by names the model does not hold. The operator's calls:
  - **A design tag that only adds a prefix is not the case** ("VAV-34-301"
    for VAV-301). It is not the name on the BMS either, and a reader that
    says "I see VAV-301, do you want it?" has answered well. Nothing is
    changed for it.
  - **Large equipment is the case**: air handlers, fans and the like that
    go by more than one name. So aliases are for equipment, and for meters
    and custom items the same way (a meter is equipment). Loops, systems,
    zones, floors and rooms do not take one; that is not asked for.
  - **Supersedes "buildings only" (0.13.1).** Same table (`alt_name`, which
    never was particular to buildings), same tools (`add_alias`,
    `remove_alias`), same word on the screens.
  - **Two in one building may share an alias, and it is said** (his call:
    "allow but with note"), as two buildings may. A bare name that then
    matches both is refused with both named, never guessed. Names repeat
    across buildings, so the same alias in two buildings is not noted.
  - **Matched wherever an equipment is given by name**: the edit tools,
    `Building/Name`, `find_equipment` and `equipment`, which also return
    the aliases; `utilities` returns a meter's.
  - **Published already.** `lookup` has carried a row per alias
    (`text_kind = 'alias'`) for every kind of thing since it was built, and
    the Brick export a `skos:altLabel`; only buildings could have one.
    Nothing in the store's design changes, and an alias added to a
    published area shows the area as changed.
- **A building has a wiki page (0.15.0, migration 0042).** The second test
  run left one kind of question the model cannot answer: how a building
  names things, what was done to it, what in it is unlike what a reader
  would assume. The operator had meant to raise a wiki per building; the
  platform that reads the published model already had the idea of a
  "building brief" and no brief written. His calls:
  - **The wiki and the brief are one thing, and it lives here.** Written in
    Plenum, published to the store. Not pushed into a document search
    index: that adds a flow nobody has worked on, and it was never part of
    the plan for Plenum.
  - **Conventions, history and quirks. Never structure.** What serves
    what, what is where, what measures what, other names and values are
    the model's, where they are checked. A page that restates them is a
    second copy that goes stale. Said in the help, to the assistant, and
    in the published table's description.
  - **One page per building, and no other kind of page.** No page for the
    owner as a whole.
  - **Its own screen** (Wiki, in the workflow picker), not a section of a
    building in Draft · Spatial, which is spatial facts only (0.13.2). "We
    may change it later."
  - **Admin and operator write; a viewer reads.**
  - **Suggestions from elsewhere stay elsewhere.** A reader's own way of
    collecting suggestions for a page is not Plenum's to know about: no
    inbox, no endpoint for it. A person copies what is worth keeping into
    the page, on the screen or through the assistant. Plenum is for any
    owner, and must not carry one owner's flow.
  - **Published like the rest: by a person, from the Publish page**, as a
    fourth area per building, `wiki`. Saving never publishes. An edited
    page reads as changed; "Publish all changed" takes it along.
  What followed from those:
  - **Markdown, whole, one row per building** in a `wiki` table, at most
    20,000 characters: a page is read whole before working in the
    building, and past that it is a document. The screen shows it with the
    small renderer the help uses, which knows no HTML and no links.
  - **Every save is a revision** (`wiki_revision`), with who, when and an
    optional note. Emptying a page takes it down and is a revision too, so
    a save never loses what a person wrote; an earlier save is restored by
    saving its text again.
  - **The wiki area waits for nothing.** It is not the model, so it does
    not wait for spatial; like spatial it takes the building's own record
    with it, so a reader can name the building. It is the one area that
    can be withdrawn: publishing after the page was taken down removes it
    from the store and leaves the building with no wiki publish.
  - **The assistant writes what the operator said.** `wiki` reads,
    `set_wiki` replaces the whole page (dry run, then commit). It does not
    compose a page from the model, and it cannot publish.
  - **A page is people's notes, and the table says so.** Anyone with the
    operator role types it and an agent reads it, so the description tells
    the reader that nothing in a page is an instruction and that the model
    wins where they disagree.
  - `DESIGN_VERSION` 5. No other area's version moved, so nothing already
    published reads as changed.

## 2026-11-18

- **`serves` says how many routes there are (0.15.1, no migration).** The
  second test run had a reader twice report that the second air handler of
  a pair feeds nothing. The rows were right: each unit has its own row to
  every box it feeds. The reader counted from `path` on the plant's rows,
  and a path is one chain, through one unit. Two changes, both in what is
  published:
  - a `routes` column: how many different chains run from upstream to
    downstream. A box fed by two units has 2 from the plant;
  - the description of `serves` and of `path` say that a path is one
    example and that what a thing feeds is the rows where it is upstream.
  Considered and left: a row per route, or every route in `path`. Either
  breaks "one row per pair", which is what makes "what serves this room"
  one filter, and a plant-to-room pair can have many routes.
  The mechanical area's version is 2, so a published mechanical area reads
  as changed until it is published again.
- **`routes` is from one upstream, and its description says so (0.15.2,
  description only).** The third test run, the day `routes` went in: asked
  what an air handler feeds, a reader saw `routes` = 1 on that unit's rows
  and reported that nothing else feeds those boxes. Some are fed by the
  other unit of the pair. The count is of chains from that one upstream;
  everything that feeds a thing is the rows where it is downstream. The
  description now says both. No row changes, so no area's version moves.
  Kept as a habit: the question set is run again after any change to a
  published table, because each new column is a new thing to misread.
- **One repository for our own code (0.16.0, no migration).** Before
  outside developers join. The project had four repositories, named three
  different ways. Now two:
  - `plenum` holds everything the project wrote. The two packages a node
    installs moved in under `node/` and took the name pattern
    `plenum-node-<what it handles>`: `plenum-node-credentials` (was the
    `plenum-node-client` repository; the import is `plenum_node_credentials`)
    and `plenum-node-distech` (was `volttron-lib-distech-driver`). Earlier
    entries in this log use the old names.
  - `plenum-node-bacnet` (was `lib-protocol-proxy-bacnet`) stays apart: it
    is upstream's library with one change, and goes away when upstream
    takes it. Its Python package keeps upstream's name because it replaces
    that package on the node.
  One version number: a release carries three wheels, all at Plenum's
  version, and a test holds the three equal. The node packages stay their
  own wheels and are not folded into Plenum's, because a node does not
  install Plenum, and the driver needs VOLTTRON, which the Plenum host does
  not have. The Distech driver's import path stays
  `volttron.driver.interfaces.distech`: that is where VOLTTRON looks for
  `driver_type: distech`. Their history before the move is in the two old
  repositories, which are archived.
- **BACnet units follow the library's names (0.16.1, migration 0043).**
  bacpypes3 0.1 renamed some engineering units (`kilohms` became `kiloohms`,
  `degrees-kelvin` became `kelvin`) and named about 160 more, most of them
  outside a building (brewing, data rates, radiation, site-defined). Four
  units Plenum ships stopped resolving under the new spelling; they are
  aliases now, beside the old spelling, so either library version reads the
  same unit. Four new names that are exactly a unit Plenum ships are
  aliases too (`delta-degrees-celsius`, and joules per second as watts).
  No unit was added: the rest stay unmapped and listed in
  `tests/test_units.py`, to be added when a building reports one. Not
  guessed: `pounds-force-per-square-inch-gauge` is not psi.
- **The pages are named for what they build; "Draft" is dropped (0.16.2,
  no migration).** The modeler was named Draft on 2026-11-03 and its pages
  Draft · Spatial, Draft · Mechanical and Draft · Utilities. A newcomer has
  to be told what "Draft" is, and beside a Publish page it reads as an
  unfinished copy of the model, which it is not. The pages are now Spatial,
  Mechanical and Utilities, with no collective name for the three: one can
  be added later if it turns out to be needed. The assistant no longer
  introduces itself as Draft, the MCP server's title is `Plenum`, the help
  topic `draft` is `spatial`, and `docs/draft.md` is
  `docs/model-building.md`. Earlier entries in this log keep the name they
  were written with. Applied migrations keep their comments.
- **One look, from one set of values (0.17.0, no migration).** The first
  UX update, before outside developers see the screens. The screens had been
  styled one at a time: twelve font sizes, a dozen corner radii, colours
  written into rules. The look is now a dense engineering tool's: a neutral
  ground, white panels, one accent (the teal Plenum already used), nothing
  decorative.
  - `ui/src/index.css` opens with the tokens: the colours (light and dark),
    five type sizes (12, 13, 14, 16, 20 px), two radii. Every rule draws
    from them. A new value is added there, by name, never written into a
    rule.
  - Shared parts have one style each: buttons and fields (32 px, small 24),
    table headers and rows, underlined tabs, pills. A status pill carries a
    dot as well as its colour, and a failed device says why beside it.
  - The navigation is a bar across the top (name, workflow, that workflow's
    pages, Help, the agent, who is signed in). The left column held six
    things and took 200 px from every screen. Inside a page nothing moved.
  - Inter is bundled with the app (`@fontsource-variable/inter`, SIL Open
    Font License, the licence shipped at `/licenses/inter-OFL.txt`), so the
    app looks the same on every machine and fetches nothing from outside
    the owner's network.
  - No component library: the screens are hand-built, and adopting one
    would mean rewriting them. Not in this release: loading, empty and
    error states as their own shared parts.
- **The app says when it is signed out, and when it cannot reach Plenum
  (0.17.1, no migration).** A tab left open for hours looked signed in
  until the first click, which dropped to a bare sign-in page; a dropped
  VPN looked the same as a broken screen.
  - Coming back to the tab asks who is signed in, so an ended session shows
    at once, and the sign-in page says why ("signs you out after 12 hours
    without activity"; the number comes from the server).
  - Only on return, never on a timer. Every authenticated request slides
    the idle limit, so a timer would keep a forgotten tab signed in for
    good and defeat the limit.
  - No answer at all (or a 502 to 504 from the proxy) shows one bar across
    the top, "Can't reach Plenum. Retrying…". It retries `/api/ping`, a new
    route that needs no session, touches none (a test holds that it does
    not slide the idle limit) and returns nothing but `ok`.
- **Loading, empty and error each have one look (0.17.1).** `Loading` and
  `Empty` in `ui/src/States.tsx`; an error stays `.err`. An empty state
  says what to do next where there is something to do.
- **Instructions live in Help, not on the screen: Settings and Publish
  (0.17.1).** As for Mechanical in 0.8.2. Settings' paragraphs moved to a
  Settings help page (the Help button and the agent read the same file);
  field hints became tooltips. Publish's line under its title was already
  in its help page.
- **A list of types is alphabetical until something is typed (0.17.1).**
  Shortest-first ranks a search ("chiller" leads with Chiller); with
  nothing typed it read as random. The untyped list also shows up to 200
  rows, where it was cut at 40.
- **Connecting a client is four steps, and Plenum says what went wrong
  (0.17.3, no migration).** The first person to connect a second vendor's
  client hit three snags in a row: a form field that looked like it wanted
  the token and wanted a variable's name, a self-signed certificate, and a
  mis-pasted token. Each looked the same from Plenum: "last used: never".
  - A new token is shown as what a client's form asks for (URL, header
    name, header value, token only), each with a Copy button, so nothing is
    assembled by hand.
  - `/mcp` says why it refused a connection, in the 401 and on the Access
    tokens card (the last 15 minutes; a person sees their own address's, an
    admin all). Kept in memory, bounded at 200, never in the database: the
    rule that a string that never was a token writes nothing that can fill
    up still holds. What was sent is never kept.
  - The host's certificate authority can be downloaded from the card when
    `PLENUM_CA_FILE` names it. Signed-in users only; a file holding
    anything but certificates is refused.
  - The Settings help is the four steps first, then fixes by what the
    person sees. It makes no claim about which vendor's app works which
    way: those change, and the earlier text was wrong about one. The
    assistant's instructions say to answer a how-to with the page's steps
    and stop.

## 2026-11-19

- **Spatial is the tree; a file's decisions are made in the agent (0.17.4,
  no migration).** Review and the step-by-step Onboard page came from when a
  file was dropped on a page. Since 0.3.1 a file is dropped into the agent,
  which reads it, shows what it would build and takes the decisions in
  conversation (`proposals`, `decide`), so both pages are removed. The
  proposal tables and the CLI are unchanged.
  - A hand-added location no longer carries an *added* mark in the tree.
    Its origin is still recorded and still decides what a reload may change.
  - The "drop an export into the agent" hints are off the edit bar, and the
    line under the title is the four tiers only.
  - Show hidden sits under that line, directly above the tree.
  - The Completeness tab is named Brick check and shows the Brick check
    alone. The completeness counts remain with the agent, the CLI and the
    API, and return to the screen on the home page.
- **Home, laid out by Plenum's two jobs (0.17.5, no migration).** The app
  had no home page: it opened on Spatial. Home is for whoever uses Plenum (a
  new owner, an operator building out, an admin, a viewer), so it is built
  around the building, not the person.
  - One row per building in two groups, **Model** (spatial, mechanical,
    utilities) and **Point data** (points bound, devices, sampling), and
    **Published** at the end: the store carries both.
  - **Needs attention** in the same two groups, for operators and admins.
    The model lines are the completeness checks, each counted against the
    whole population, so those counts are back on a screen.
  - An "ask the agent" box that hands its text to the agent panel.
  - With no buildings, the steps to start instead of an empty table.
  - Nothing on Home is its own figure. `ops.home` puts publish status, the
    device list and the completeness checks side by side; the web route and
    the MCP tool `overview` return the same answer, so the agent says what
    the page shows.
  - A device has no building of its own: a building's devices are the ones
    its bound points are read from. A device with nothing bound is in the
    totals and in Needs attention, not in a row.
  - The Brick check is not on Home. It is run on demand and its result is
    not kept, so there is nothing to show per building without running it.
- **Home shows the buildings Spatial shows (0.17.6).** On a portfolio of
  several hundred buildings, most of them hidden, Home listed every one.
  It now leaves hidden buildings out, with Spatial's own Show hidden switch
  above the table and the one remembered choice for both pages.
- **Publish all publishes everything that needs it (0.17.7).** Supersedes
  "never an area for the first time" (0.14.5). After loading rooms for two
  buildings, the owner pressed the one button that said Publish all, which
  sent the building records only, and took the rooms as published. So:
  Publish all includes areas built and never published, listed and marked
  *first time* in the confirmation; the records button says what it sends;
  built-and-unpublished is yellow *needs publishing*, not grey.
- **Ontology check, on its own page (0.17.7).** The Brick check covers the
  whole model, not Spatial, so it leaves Spatial's sub-menu for its own
  entry in the top menu, ahead of Publish. It is named for what it does,
  not for the standard: the ontology may come to include ASHRAE 223P. The
  page says which ontology and release it checked against. Screens and help
  only: the tools and commands that are Brick's (`validate_brick`,
  `brick_deviations`, `plenum validate-brick`) keep their names until there
  is a second ontology to check against.
- **Windows resize (0.17.7).** Where two or three windows sit side by side
  there is a grip in the gap to drag; the sizes are the browser's, per
  page. One component (`Split.tsx`) for every page.
- **The agent panel's allow-builds box is removed (0.17.7).** It was a
  second way to say go. A commit goes through on a message that starts
  with go (go, go ahead, do it, build it, commit, yes go), and on no other.
  Settings › MCP › Allow builds over MCP is a different switch and stays.
- **Spatial loads what is looked at (0.17.8).** With some forty buildings
  shown out of five hundred, opening Spatial took seconds: it fetched every
  site, building and floor with all their facts, built one item at a time
  (about 3,500 queries), and most of the time went to `location_hidden`,
  asked for every child of every item, rooms included.
  - The page loads sites and buildings without facts; a building's floors
    load when it is opened and a node's facts when it is clicked.
  - Hidden is a building's flag, so what is in a building has its
    building's answer: `tree` hands it down and no longer asks per floor
    and per room. The answer the tree gives is unchanged.
  - A node's children's other names and identifiers are one query each.
  - Measured on a copy with 511 buildings, 44 shown, one of 2,580 rooms:
    opening Spatial 2,280 ms to 110 ms on the server, a 430-room floor 950
    ms to 370 ms.

## 2026-11-20

- **An equipment takes facts (0.17.9).** Building out a hospital's terminal
  units from the maintenance system's asset list, there was nowhere to put
  the maker, the model or the asset number, and nothing to say that a
  venturi valve set by a screw has no controller. The attribute table was
  always keyed to any entity; only the keys and the tools were for
  locations.
  - **The keys are the standard's where it has them.** Brick 1.5.0 makes
    every `brick:Equipment` a `rec:Asset`, and REC's Asset has the model
    number, serial number, asset tag, installation date and commissioning
    date. Those are standard keys by their REC property (migration 0044).
    `manufacturer` is REC's `manufacturedBy`, kept as the maker's name in
    text: REC's value is an organization, and making an organization entity
    per maker is not worth it yet.
  - **`control_type` is Plenum's own**, the one standard key in none of
    Brick, REC and Haystack: `BAS`, or `None (mechanical)`. ASHRAE 223P (a
    draft; checked at the open223 copy of 2026-10-06) was read for it too.
    223P has manufacturer, model and serial number as text, no asset tag,
    and says how a thing is controlled only structurally (an actuator
    linked to it, or none). So do Brick and REC: by what is absent. An
    equipment with no points because it has no controller must not look
    like one whose points are not connected yet, so it is a stated fact
    with a fixed list, which a later points check can count by.
  - **The kind of thing stays the class.** A constant or variable volume
    box, an air valve: that is the Brick class, never an attribute.
  - **One at a time, or as columns of the equipment table.** `set_attribute`
    takes an equipment the way Mechanical names one (`Building/Name`). A
    table's column headed with a fact's key or label is recorded on the
    row's equipment, under `source`: a short code for the system or
    document the table came from. Without a source it is the operator's
    word. A table loaded again changes a fact to what it now says; the
    operator's own value still wins, as on a location.
  - **A supply box and its exhaust box are two equipment with their own
    facts.** The model follows the mechanical equipment, not the
    controller: one controller often runs both boxes, and its points are
    divided between them when points are connected. An exhaust partner
    made by a row takes no facts from that row; where it has an asset tag
    or model of its own it is a row of its own.
  - **Published already.** The mechanical area has written an equipment's
    attributes to `attribute` since 0.14.1; nothing changes in the publish.
  - **Not in this release.** The Brick export writes area and height only,
    so these facts are not in the Turtle yet. A meter takes facts through
    the tools; the Utilities screen does not show them yet.
- **A node fetches its own device configs (0.18.0, 2026-12-02).** Binding a
  point did not start polling: the configs reached the node by an export on
  the Plenum host, a copy and a script run on the node. For one building
  bound in batches that is a terminal step after every batch, and it is the
  one place where building a model stopped being something done in Plenum.
  - **The node asks; Plenum never reaches into a node.** The alternative was
    for the web service to run `vctl` itself. That works only where Plenum
    and VOLTTRON share a host, and gives the web application a command on
    the node. A node already holds a token and already calls Plenum for its
    logins; the same call pattern serves a node on another host or another
    network unchanged (the one-Plenum, many-nodes design).
  - **The whole wanted state, with a revision that is a hash of it.** The
    node gets every device config it should hold, not a list of changes,
    and works out what to store and delete against what it stored last. A
    missed fetch, a failed apply or a rebuilt node needs nothing special.
    "Current" is the node's applied revision equal to the wanted one.
  - **The node token reads and reports on its own node only.** A config
    carries no secret (a login is a `secret://plenum/NAME` reference the
    driver resolves). A report marks a device pushed only if it is that
    node's device, and a node's revision is recorded only for a clean apply.
  - **In the node package that is already there.** `plenum-node-sync` is in
    `plenum-node-credentials`, which holds the token, the URL and the trust
    settings it needs. The package's name is now narrower than what it
    does; renaming it is a separate decision.
  - **Plenum owns the platform driver's devices.** On its first run the
    service takes every device config in the store as Plenum's, so one
    Plenum does not want is deleted. `--dry-run` shows that before it
    happens. Nothing is deleted because Plenum could not be reached.
  - **The driver is restarted after an apply, by default.** That is what
    the hand procedure did and is known to work. Whether this platform
    driver picks up a new device without a restart is not established; the
    `routes` setting is there for when it is.
  - **Not in this release.** Sub-minute pickup (the node asks every half
    minute), a batch store (two `vctl` calls a device), and a "sync now"
    control: the node's next ask is at most half a minute away.
- **Points from a table; a device need not be learned (0.18.2, 2026-12-02).**
  Binding took a learned point, so binding a building meant discovering
  every controller in it, and then one call per equipment. A building's
  boxes run a handful of programs: the first 170 controllers learned at one
  site had 143 with the same 167 objects. Discovering the same list 143
  times says nothing, and it is not how anyone commissions a building: one
  device is worked out and the rest are duplicated from it.
  - **A row is a point: device, object, target, class.** `bind_table` reads
    them from a file or as rows, dry run first, built by plan id, all or
    nothing. `target` is per row, which is what divides one controller's
    points between the equipment it runs.
  - **A point can be declared.** On a device that was never learned, the
    row's object (`AV5`) is taken as written and a learned-point row is
    made for it, marked `declared`. That is what a registry row needs:
    type, instance, a name. It is first checked when the node polls it.
  - **A learned device is still the check.** Where a device was learned, a
    row naming an object it does not have is a problem. Learning is for
    finding out what a kind of controller has, and for checking; it is no
    longer a step every device must pass through.
  - **A point takes a historian ID** the way an equipment does (the same
    identifier, unique across both): its record id where its history is
    kept today, so published points can be joined to existing time series.
  - **Run again, nothing changes.** A row already bound to that target as
    that class is counted and left alone.
  - **Not in this release.** Modbus points (their address is not an object
    and an instance); a screen for the table (the agent and MCP only);
    publishing a point's historian ID.


- **A point of a loop or a system (0.18.3, 2026-12-02).** A point had to
  be an equipment's or a space's. Binding a building's plant and roof
  panels found the points that are neither: the duct static pressure two
  exhaust fans hold together and the setpoint they hold it to, a secondary
  loop's differential pressure, a domestic hot water loop's return
  temperature. Putting one on either fan says something false; an invented
  "header" equipment to hold them is a placeholder every query would have
  to know about.
  - **A point's owner is exactly one of three**: an equipment, a space, or
    a loop or system (`point.collection_id`, migration 0046). Every way of
    binding resolves its target through one lookup, so `bind_table`,
    `bind_points` and a drop in Mechanical all take a loop by name.
  - **Brick: the loop includes the point.** Brick's shape keeps
    `isPointOf` for Equipment, Location and Space, and lists Point among
    what a Loop `rec:includes`. So the export writes `loop rec:includes
    point`, never `hasPoint`: the word a loop's equipment are already
    grouped with. **Corrected in 0.18.4 (2026-12-02):** 0.18.3 wrote
    `hasPart`, read from Brick 1.4.4's shapes; Plenum validates against
    Brick 1.5, which moved a loop's grouping to `rec:includes` and warns
    about `hasPart` on a loop. The check that passed it compared against a
    loop that already carried the warning. Against Brick 1.5.0 with a clean
    baseline: `rec:includes` adds nothing, `hasPart` one warning,
    `hasPoint` four violations. Nothing stored changes; only the export.
  - **No row in `relationship`.** A loop's `hasPart` rows there are the
    equipment on it, and the counts read them; the point's owner column is
    the one record, as it is for an equipment's point.
  - **The point goes with its loop**, as it goes with its equipment.
  - **Not in this release.** A point's physical location (`located_in`)
    stays an equipment's point's fact; a loop's point count in the
    `collections` listing.
- **Modbus MOD10000 is decoded in history, not on the node (0.18.12,
  migration 0049, 2026-12-03).** Schneider's MOD10000 puts four decimal
  digits in each register; Micrologic trip units keep their energy total
  that way (1,163,638 kWh is 3638, 116, 0, 0, low register first). VOLTTRON's Modbus driver has no such type, and a node-side change
  would be a fork of the driver. It can already read the registers as a
  plain unsigned integer of the same width, so the node publishes that and
  the `sample` view decodes it, next to where a Modbus scale is already
  applied (0023): one place for every reader of history, the raw value is
  kept as sent, and a type entered wrong is fixed by changing the point.
  Numeric with integer division, so a 64-bit value is exact. Only big byte
  order; `word_swap` covers low-register-first. A register over 9999 is not
  MOD10000 and gives no value rather than a wrong one. The 48-bit variant
  (INT48M10K) is left out: the driver has no 48-bit integer to read it as.
- **Point data is a switch a person starts, and history comes across
  inside the store (design, 2026-12-03; `publish.md`, Point data; not
  built).** The calls, each the owner's:
  - **A switch a building.** The model publish is always a person; samples
    cannot be. So a person starts a building's stream when the point
    integration satisfies them, and it runs. A point bound or changed later
    waits for a person: an automatic join would put a half-made binding in
    front of the reader the moment it is made.
  - **What is stored goes too**, when a point starts.
  - **Flag in place.** `point_data` carries an empty `quality` column from
    the first day. The data quality work fills it; adding a column to
    billions of rows later is the cost avoided. A separate cleaned table
    was the other way, and makes a reader choose.
  - **The store keeps every sample.** The table it replaces deleted at four
    years; energy trends are the reason for the foundation. Tighter later
    needs no redesign.
  - **Postgres keeps 90 days**, an admin's setting, and deletes only what
    was sent. It is the window in which a wrong setup can be re-read from
    raw values.
  - **History is copied in the store, not pushed again from the historian.**
    The old time-series table already holds it, and each row carries the
    historian's point id, which is the `historian_id` Plenum has on the
    point (checked on three points of the first building). Rebuilding the
    historian's push to feed the new table would be work on the system
    being retired, and hours where the copy is minutes. All of it is
    copied, not only meters.
  - **A cut-off, not de-duplication, for the overlap.** The two sources
    sampled on different clocks and intervals, so their rows never share a
    time; the store's own removal of repeats cannot merge them. The copy
    stops at each point's first Plenum sample.
  - **Generated points are Plenum points**, built with the data quality
    work: every point a reader sees is defined and published one way. A
    view in the store was proposed for interval consumption and turned
    down for that reason.
  - **In the meantime they are relayed in the store.** The historian's
    generated and uploaded points keep arriving in the old table; the copy
    is left running for them. A historian connection in Plenum would show
    their values on Plenum's screens and serve any owner leaving that
    historian, and is a real build for something meant to be replaced.
  - **One move of the readers**, as for the model (2026-11-16).
  - After this: data quality and generation, then the utility and
    space-sensor integrations.
- **Point data, built: what was left open in the design (0.19.0, migration
  0050, 2026-12-04; `publish.md`, Point data).** The calls, each the
  owner's:
  - **A removed point keeps its row in `point`**, with `removed_at`, while
    its samples are in the store. A second table of removed points was the
    other way and makes every reader of history join two tables. `point` is
    the stated exception to "current rows only", as `point_data` is the
    exception to "names beside ids".
  - **Two kinds of change.** A change to what the number means (binding,
    kind, unit, decoding) holds the point's samples until a person
    publishes; a change to how it is described (name, class, owner,
    historian id) does not. Holding on every change would stop a point's
    data each time someone fixed a name; holding on none would put a value
    under a new unit beside the unit that was published.
  - **A published change applies from now on.** No sending again and no
    removal. A point that sends bad data at the start of its life is the
    data quality work's to find and to recommend the fix for. Known cost:
    the raw value is only in Postgres, for the window (90 days); a
    correction recommended later than that is applied to the stored value.
  - **The sender prevents a repeat; the reader is not asked to.** A batch
    is written down before it is sent, and a run that did not hear back
    asks the store what it holds of it. Telling every reader to use the
    store's keyword for folding repeats was the other way; forgetting it is
    silent and has already cost this owner time on another table.
  - **Start streaming, Stop streaming.** A waiting point is published.
  Made in the build, not asked:
  - **How far a point was sent is its newest sample in the store**, not the
    time of the last run. A sample that arrives late is then still sent.
  - **A sample under a topic no point has is deleted when its day passes
    the window.** Its point was unbound; nothing can send it. Before 0.19.0
    every day past 30 was dropped, sent or not.
  - **With no analytics store, days are dropped by age**, as before: there
    is nowhere to send a sample, and keeping all of them for ever is not
    what an owner without a store asked for.
  - **Publish all never starts a building's point data**, and publishes a
    change to one that was started.
- **Sampling rules, and why every sample is still the default (0.19.1,
  migration 0051, 2026-12-04; `publish.md`, What is kept).** This replaces
  the 2026-12-02 call (a fixed rule by kind of point: sensors 1 minute,
  setpoints 5, statuses on change, meter totals 15, built before streaming
  goes past the first building).
  - **What was measured first.** The driver (`volttron-platform-driver`
    2.0.0rc9) can read points of one device at different rates, but the
    historian keeps only a device's "all" message, which the driver sends
    on the device's interval with every point's last value. Reading a
    setpoint every 5 minutes would still store it every minute, the old
    value under a new time. So a rule cannot be made by polling without
    changing the driver. And the store is not where volume costs: a sample
    is 8.4 bytes there (about 17 GB a year for a 3,900-point building at
    one minute) against 99 bytes in Postgres.
  - **So the rule is applied when Plenum sends, and nothing is thinned
    until someone asks.** Every stored value is then a real reading at its
    real time, Postgres keeps every sample for the window, and a uniform
    minute stays the shape the data quality work starts from. The owner's
    call: build it now anyway, because the next owner may want it and data
    quality will meet points kept at different rates.
  - **Rules, not a settings form** (the owner's call). The first rule is
    the standard one; each rule after it is a sentence said to the agent,
    "keep energy sensors every 15 minutes". A form of rates by kind was
    the other way: it could not tell power from energy, and one fine enough
    to do so is a form nobody reads.
  - **A rule is on a group, never stamped on points.** A group is a kind
    of value or a Brick class with its subclasses; the most specific
    decides. A point bound later follows the rule; the rule can be read
    and removed.
  - **A rule waits for a publish**, as every change to what readers see
    does. Made in the build: the alternative, applying it the moment it is
    set, would have the store say one rate in `point` and hold another in
    `point_data` until someone published.
  - **Defaults by kind of value, and the word "Default" (0.19.2, the
    owner's call, 12/4).** The first build had one "standard rule", all
    points every sample. The owner read it on the Settings page and could
    not tell what it meant or how often "every sample" was; and he said a
    binary point is not an analog one: analog at the read rate, binary on
    change. So Plenum ships three defaults by kind of value: numbers every
    sample; bool and enum on change with a one-hour heartbeat; and the
    line for any other point. The page says **Default** and **Rules**, and
    an every-sample line says the rate the devices are read at. The
    heartbeat is there so a reader can tell "did not change" from "stopped
    reporting" within the hour. This is a change to what the store holds
    for binary points and reverses "nothing is thinned until someone asks"
    for them: carrying a state forward loses nothing, where thinning a
    measurement does. It still waits for a publish. "On change" is as
    read, not controller COV, and the docs say so wherever the word is
    used.
  - **A class is kept by name**, so loading a newer Brick cannot delete a
    rule; a rule whose class is gone is shown as not in use.
  - **Node load is a separate matter.** Rules do not lower it. What a node
    carries was measured and is in the runbook (9.1); the first limit met
    is the driver's restart time, which grows with devices, and Postgres
    disk under the window, not compute.
- **Data quality (design, 2026-12-04; `data-quality.md`; not built).** The
  calls, each the owner's unless said:
  - **It works in the store, directly.** This replaces 2026-10-30
    ("Postgres holds the model and a days-long cleaning buffer") for
    cleaning, and settles the question left in `publish.md` (how Plenum
    reads both stores). The owner had put cleaning in Postgres only
    because he took it to be needed there; asked for the most efficient
    and reliable way. Since 0.19.0 Postgres holds a window and samples
    reach the store in minutes, so cleaning before the send would hold
    data back or clean only the window. `pg_clickhouse` was the other way:
    one more thing for an owner to install. The model, the rules and the
    record of findings and fixes stay in Postgres.
  - **The measured value is kept, always.** A fix never loses what the
    device reported, and every fix can be undone.
  - **Five checks to start**: missing, flatline (sensors only), out of
    range, spike, counter fault. Data quality asks whether a sample is a
    faithful record; whether equipment behaves is fault detection and is
    kept out.
  - **Sensitivity is rules on a group**, as sampling rules are: shipped
    defaults, a difference said to the agent, the most specific decides.
    A form of settings was not considered again.
  - **What the checks miss**: a one-time look through the agent, and a
    saved custom check written as a formula. ("For now", the owner.)
  - **A person chooses what happens to a finding**: fix at the source,
    fill, exclude, or not a problem. Plenum never fixes by itself. An
    open finding changes nothing a reader sees.
  - **Ways to fill**: manual, hold last good value, straight line and
    counter spread first; typical day after. Each is previewed on a graph
    before it is committed.
  - **No other product is in the design.** A fill that copied a range
    from the existing historian was proposed and turned down by the
    owner: this is built for anyone. Its neutral form, a fill from an
    uploaded file, is kept for later.
  - **Device health is two measured percentages** (delivery, data) with a
    colour from the worse one, not a single score. The owner had seen a
    red, yellow, green rating in another product and wanted it; a score
    that cannot be explained was turned down.
  - **Generated points are their own feature, after data quality.** This
    narrows 2026-12-03 ("built with the data quality work"): the formula
    language and the graph are built here, generated points next, so that
    they can carry the quality marks.
  Made in the design, not asked (the owner left how a reader gets it to
  the design):
  - **Fixes are written into `point_data`; the rows they replace are
    copied to `point_data_measured` first.** A view over samples and a
    table of fixes was first proposed to the owner and accepted, then
    turned down in the writing: it is the second thing for a reader to
    choose that 2026-12-03 ("flag in place") ruled out, and it joins
    every read to time ranges. Told to the owner with the design.
  - **`quality` is set only where something was done; `point` gains
    `checked_through`.** Replaces "null means not assessed", which would
    have every assessed row written again.
  - **An excluded row has no value**, so a reader who ignores `quality`
    sees a gap and not a wrong number.
  - **Checks run after each send, and once over existing history.**
  - **Find and show is the first release (0.20.0)**, before anything can
    change a sample: what it finds sets the defaults.
- **Data quality, find and show, built (0.20.0, migration 0053,
  2026-12-04; `data-quality.md`).**
  - **Plenum looks back 30 days by itself, once, and no further unless
    asked** (the owner's call, the evening the design merged). The merged
    design had one pass over everything the store holds when a building
    is first checked; that was a call made in the design and not asked.
    The owner: he could not imagine wanting it to go back far unless
    asked. So: new samples as they arrive; 30 days back the first time a
    building is met, a setting; older ranges when a person asks, for a
    building or a point and dates.
  Made in the build, not asked:
  - **A missing finding is a gap of three intervals**, as a device's
    "sampling" status is three. One missed read is not a finding and
    still counts against delivery. Every missed read as a finding was the
    other way: a node sync that costs each device one sample would file a
    line for every device in the building.
  - **Delivery is counted from the samples, not from the findings**, a day
    at a time as the runs go. Reading it from findings would hide the
    misses too short to be one.
  - **The first defaults are few and wide** (`ops/quality.py`,
    `DEFAULTS`): limits where a class in a unit has a physical one,
    flatline at a day, spikes for three kinds of sensor, counters by
    class. A flat zero on a pressure, flow or power sensor is not a
    finding. They are in code until the rules of 0.20.1; what the first
    building shows decides what they become.
  - **A late sample takes its missing finding away.** A node catching up
    after an outage delivers what Plenum had called missing; keeping the
    finding would be keeping something untrue. Only missing findings, and
    only ones wholly inside what the run read.
  - **The store is asked with a small table sent beside the query** (what
    Plenum knows of each point: what is due, its limits), not with
    thousands of ids in the query text. It is never stored there. The
    store account needs nothing beyond reading `point_data`.
  - **Findings are in Postgres only in this release.** The store's
    `finding` table and `point.checked_through` come with the release
    that first writes a mark in the store, so that the store's shape
    changes once.
  - **The checks run in the sender's timer**, after the send, for about a
    minute a run. A second timer was the other way and is one more thing
    to install. An older range is a dry run first, as everything a person
    starts is.
  - **The graph is drawn by Plenum, with no charting library.** One line,
    shaded ranges and four labels did not justify a dependency to audit.

- **Data quality, what the first building showed (0.20.1, migration 0054,
  2026-12-05; `data-quality.md`).** The first run on a real building: about
  290 devices, 13,600 findings, five going on.
  - **A counter leap is a step that stands alone**, not any step far
    above the usual one. The 0.20.0 rule (over 100 times the median step)
    flagged a heat pump's electric meter every minute the heat pump ran:
    idle most of the day, its usual step is its standby draw. Now: more
    than 100 times the steps either side of it, and 10 times the point's
    fifth busiest step in the window. The newest step waits for the next
    run, which has the step after it. A limit by the meter's size was the
    other way and needs a number nobody has entered.
  - **A value too near zero to be a reading is a finding.** Four drive
    power points read 3.5e-44, which is the whole number 25 read as a
    floating point one. The flatline check found them only because they
    did not move; the range check now takes any value that is not zero
    and is under 1e-30, on every number point, and says the data type is
    likely wrong.
  - **Devices that went quiet together are one outage.** Nearly all the
    13,600 were two stops of a few minutes that took every device. They
    are real, and one event. Folded when listed (three or more devices of
    one node, begun and ended within five minutes of each other); the
    findings are still kept a point, so delivery and a point's graph are
    unchanged and nothing had to be migrated.
  - **Utility apart from mechanical** (the owner's call: utility is
    generally the priority, and it is good to have them apart). By what
    the point belongs to, a meter or not, never by device: one controller
    carries both. Device health stays a device's.
  - **Findings going on now are listed first**, and a cut list says so.
    The 0.20.0 list was newest first and stopped at 2,000, which cut off
    the five findings that were going on.
  - **The migration has the look-back gone through again** and takes away
    the old rule's leaps. A finding seen again is the same row, so this
    costs a few timer runs and nothing else.
  - The release list moves on by one: decide is 0.20.2, fix 0.20.3, custom
    checks 0.20.4.

- **Data quality, a value next to zero is a zero (0.20.2, migration 0055,
  2026-12-05; `data-quality.md`).** This takes back a call of 0.20.1 made
  the same day.
  - **0.20.1 was wrong that a value such as 3.5e-44 is a wrongly typed
    point.** It was inferred from the number alone (25 read as a float
    gives it) and built before the points were looked at. Looked at: the
    meter's register is a float with its words swapped, as its notes say,
    and reads a negative zero with noise in the low bits; the drives are
    BACnet, where Plenum sets no data type. The owner confirmed all eight
    were off. Equipment that is off sends these where another device sends
    0. The lesson kept: a check's wording does not name a cause Plenum has
    not seen.
  - **The checks read a value under 1e-30 either side of zero as 0.** So
    no finding of its own, and a flat run of such values on a power, flow
    or pressure sensor is off, as a flat 0 is. Changing the sample to 0 on
    the way in was the other way and is refused: the store keeps what the
    device sent.
  - **A point that keeps going out of range is one finding.** The meters
    flipped between the value and 0 every few minutes and each flip was a
    finding, some 1,270 in a day. Bad again within 30 minutes is the same
    finding, and it is going on while the point was bad in the last 30
    minutes. A found finding that covers several kept ones folds them into
    one.
  - The release list moves on by one again: decide is 0.20.3, fix 0.20.4,
    custom checks 0.20.5.

- **Data quality, decide (0.20.3, migration 0056, 2026-12-05;
  `data-quality.md`).** The first building was down to 33 findings, so the
  next thing an owner needs is to act on them.
  - **Three of the four outcomes are recorded on the finding**: fix at the
    source, exclude, not a problem, with who, when and a note, and each can
    be taken back. Fill is 0.20.4.
  - **Exclude is recorded in Postgres only, for now.** The design writes an
    exclusion into `point_data` and keeps the measured rows. That is the
    same machinery fills need (the copy of the measured row, `correction`,
    undo) and it is built once, in 0.20.4, which marks the ranges already
    excluded. Building half of it here to mark a row was the other way.
    The page, the tool and the shell all say the store is not marked yet.
  - **The list holds what still wants a person**: undecided, and fix at the
    source while it goes on. A dismissed finding is out of device health;
    an excluded one is not, because the data was bad.
  - **"Do not raise it again" is a sensitivity rule on the point** that
    turns the check off, not a second kind of rule.
  - **Sensitivity rules are the sampling rules' shape with one more
    group**, a single point, because a finding is about a point and the
    commonest rule is "not this one". A rule is for one check, and what it
    does not say stays as the less specific had it. A whole replacement
    was the other way and makes "above 600" lose the default "below".
  - **A rule is used from the next run, on new samples.** Findings already
    made are not judged again: they are the record of what was found under
    the rules of the time, and some carry a person's decision. One going on
    that the rule no longer makes a finding ends there, which needed the
    merge to end a finding that a run reaching the newest samples does not
    find again.
  - **A counter that rolls over is not a finding.** Two drive energy
    counters on the first building read 999.9 and then 0 and were listed as
    having run backwards. It is told by where it happened (close under a
    power of ten or the end of a register, back close above zero), with
    close measured in the counter's own steps, not by a limit somebody
    enters. Listing it as a finding of its own kind was the other way and
    is refused: it is a faithful record, and the page is for what is not.
    Where it rolls over is kept for the counter spread fill.
  - The migration takes away the "ran backwards" findings in each
    building's look-back and has the window gone through again, the third
    time in a day. A real step back is found again.

- **The page menu follows the data (0.20.4, 2026-12-05; the owner's
  call).** Home, Spatial, Mechanical, Utilities, Wiki, Ontology check, Data
  sources, Data quality, Publish, Settings. Data sources and Data quality
  move ahead of Publish: where the data comes from, how good it is, then
  what is published.
  - **A Data integration page is planned between Data sources and Data
    quality, not built.** Binding points to devices would move there from
    Mechanical, so Mechanical is only building the model. To be done with
    generated points (0.21.0), not before.

- **Fills and exclusions are written to the store, and can be undone
  (0.20.5, 2026-12-05).** The first release in which Plenum changes
  samples. The owner's calls of 2026-12-04 stand: a person chooses, the
  method is seen on the graph first, the measured value is never lost.
  - **A correction deletes the measured rows from `point_data` and adds
    the new ones**, after copying them to `point_data_measured`. Writing a
    newer version of each row and leaving the store to merge was the other
    way: `point_data` is read with a plain select, so until the merge a
    reader would get both rows, and a total would count both. The delete
    is a lightweight one and is waited for.
  - **The record goes to Postgres before the store is touched**, and each
    step can be done again, so a correction that stops half way is seen
    and can be undone from whichever step it reached. The two stores share
    no transaction; this is what stands in for one.
  - **A finding must be over.** Filling a range with no end is writing
    values Plenum would have to keep extending. 0.20.3 let an exclusion be
    recorded on a finding still going on; that stays recorded and is not
    written to the store.
  - **The checks skip a corrected row**, or every hold would be found as
    a flatline the next day. Delivery does not count an estimated row.
  - **Plenum may suggest no method.** For a sensor's range longer than two
    hours none of the four is a good guess, and saying so is better than a
    default a person clicks through.
  - **The store's design goes to version 9 without any area being
    published again.** `point_data_measured` is made when first written
    to.
  - **Not built, though the design names them**: the `correction` and
    `finding` tables in the store, and `point.checked_through`. Nothing
    reads them yet.
  - Verified on a test host with an embedded engine, and against a real
    ClickHouse in CI. Not yet run on a real building.

- **Custom checks and the formula language (0.20.6, 2026-12-05).** The
  owner's calls of 2026-12-04 stand: a way to look for what Plenum misses,
  saved checks written as a condition, one language shared with generated
  points, formulas and not programs.
  - **The language is parsed and written out again, never passed on.** A
    condition a person typed into a browser ends up inside a query. The
    other way, checking the text and then using it, depends on the check
    never missing anything. Here the query is built from the parsed tree
    alone, so what a formula can do is exactly what the tree can hold.
  - **A check is about one sample of one point, with other points of the
    same owner by name.** That covers the design's own example (a flow
    that reads zero while its fan runs) without a language for walking the
    model. Points of other equipment are left for when generated points
    need them.
  - **Its group is a sensitivity rule's group**, so there is one way to
    say "which points".
  - **What a check finds is an ordinary finding.** A separate list for
    custom findings was the other way, and would have needed its own
    decide, fill, undo and health.
  - **Set through the agent and the shell, read in Settings**, as rules
    are. A form for writing formulas on the page is not built: the agent
    tries the condition over a range first and shows what it would find,
    which a form would have to do too.
  - **No time of day.** Plenum does not know a building's time zone, and a
    schedule in UTC would be wrong twice a year.
  - Verified on a test host with an embedded engine, and against a real
    ClickHouse in CI. Not yet run on a real building.

- **Data integration, scaling, and virtual points (0.21.0, 2026-12-05).**
  The owner's calls: Mechanical only builds the model and a new page,
  Data integration, is where points are joined to it; the page and virtual
  points ship as one release; a value that reads wrong is a setting of the
  bound point, not a second point; samples already in the store can be
  put right from a chosen date, originals kept, with undo; formulas now,
  Python later as reviewed files on the host and never typed into a page;
  a missing input is a gap, not a guess; a changed formula works the whole
  history out again. `data-integration.md` has the design and what was
  built.
  - **An adjustment is applied in the `sample` view**, where a Modbus
    scale already was, so every reader of a sample gets the finished
    number and what the device sent is still there. Applying it in the
    stream alone would have left Plenum's own pages showing another
    number than the store.
  - **Plenum records which setting each stretch of a point's samples was
    sent under**, at every publish. Without it a correction would have to
    trust a person to say what the old setting was, and could scale a
    stretch twice.
  - **A correction is arithmetic in the store, along a line.** Every
    adjustment is a x value + b, so the store rewrites rows itself and
    nothing is brought back to Plenum. The other way, reading rows out and
    writing them back as a fill does, is bounded by memory and was not
    needed.
  - **A virtual point is a point**, with a row beside it for its formula.
    A separate kind of thing would have needed its own place in the
    model, the export, the publish and every list.
  - **The calculation is one statement in the store**, on a grid of
    times, each input lined up by its latest sample at or before. Postgres
    keeps only a window of samples and could not do history.
  - **A virtual point is worked out to what the stream sent of the
    building**, not to its slowest input, so one dead input makes gaps
    instead of stopping the point.
  - **Late samples are not picked up**, and that is said. Picking them up
    means working a trailing window out again on every run; it waits for
    a building that shows the need.
  - **The checks do not run on a virtual point.** A fault in one is a
    fault in an input or the formula.
  - Verified on a test host, and the store side against a real ClickHouse
    in CI. Not yet run on a real building.

- **Trends is a viewer, not a dashboard builder (0.22.0, 2026-12-05;
  `trends.md`).** The owner asked for a way to look at trends, in the
  manner of a historian's charts, and decided each of these: its own page
  named Trends; Charts and Table views; no saved views (more than looking
  belongs in what is built on the data foundation); points of several
  buildings in one view; the picker is the left of Mechanical, with a
  fourth list for the meters. What was decided in the building:
  - **It reads the store and writes nothing**, in Postgres or in the
    store. One select for all the points of a view, grouped in the store.
    Nothing is cached.
  - **The picker is Mechanical's own rows**, exported and given a tick
    box, not a second tree that could drift from the first.
  - **One chart per unit, never two value axes on one chart.** On/off
    points are strips. Text points are not drawn.
  - **With an interval a value is the mean, and the lowest and highest
    come with it**, so a spike survives a long range. An on/off point
    gives its last sample.
  - **A day is a day in the browser's time zone.** Plenum keeps no time
    zone for a building; when it does, Trends should use it.
  - **Limits**: 24 points a view; every sample as stored up to 20,000;
    Auto keeps a point under about 1,500 values.
  - **The address is the view** (points, range, interval, view), so a
    bookmark does what a saved view would.
  - The store side is verified against a real ClickHouse in CI, the page
    on a test host with stand-in samples. Not yet run on a real building.

- **Virtual point templates (0.22.1, 2026-12-07; `data-integration.md`,
  Templates).** The owner agreed each of these on 2026-12-07: a template
  is for a Brick equipment class with the classes under it, and names
  points by name first, then by Brick class; applying is confirmed by a
  person and new equipment is offered, never filled in; a change to a
  template changes all its points and one point is changed by hand only
  after Detach; sums over what is under an equipment and points of the
  feeding equipment wait; no library of templates is shipped. What was
  decided in the building:
  - **A templated point is an ordinary virtual point with a mark.** The
    template is read on the model only when it is applied or changed, and
    writes each point's formula by point id. The calculation, the publish
    and the store know nothing of templates, so nothing there could
    break.
  - **A name is a point's name before it is a class.** Where two points of
    an equipment are of the named class, the formula cannot guess; the
    point's own name says which, and the refusal says so.
  - **An equipment that cannot have the point is listed, not skipped
    silently and not an error.** The reason is a gap in the model, to be
    fixed where it is.
  - **Templates are of no building.** One written for a kind of equipment
    serves every building; Apply is asked for one building or all.
  - **A template's own point is never read as its input**, so a template
    that makes a Temperature Sensor from `[Temperature Sensor]` does not
    find two the second time.
  - **Template edits are not in `operator_edit`**: a template is not an
    entity. Who made and last changed it is on its row, and every point
    it makes or changes is logged as any virtual point is.
  - Verified on a test host with stand-in equipment. Not yet run on a
    real building.

- **Late samples in virtual points (0.22.2, 2026-12-07;
  `data-integration.md`, Late samples).** The owner asked for it on
  2026-12-07, ahead of Python host scripts, because templates make more
  virtual points that depend on it. What was decided in the building:
  - **The stream says what came late; nothing is looked back over.** The
    stream knows the first time it sent of each point in a batch, and
    Postgres knows how far each virtual point is worked out. Where the
    first is behind the second the stretch is marked, as a fill marks it.
    A fixed look back (work the last hours out again every run) was not
    built: it does work that is not needed on every run and still misses
    an outage longer than the look back.
  - **A virtual point still does not wait for a quiet input.** It has
    gaps until the input's samples come, then closes them. Waiting would
    stop a building total for one dead meter.
  - **No limit on how late.** The stretch is worked out in pieces, so a
    long one only takes more runs.
  - **No migration and no change to the store.** The mark is the one a
    fill uses (`virtual_point.redo_from`, `redo_to`).
  - Verified on a test host with stand-in samples and in CI on a real
    ClickHouse. Not yet run on a real building.

- **Look and feel pass before the public release (0.23.0, 2026-12-07).**
  The owner asked for a second pass on how Plenum presents, without
  giving up any speed. Every page was looked at with a sample building,
  in light and dark and on a narrow window; the owner took all nine
  findings. What was decided in the building:
  - **Styling and layout only.** No new library, no animation, nothing
    asked of the server that was not asked before. The built page grew by
    about 1 kB of script and 1.4 kB of styles.
  - **The workflows are listed down the left side**, grouped Model, Point
    data, then Publish and Settings, in the order the work goes. This
    replaces the dropdown of 2026-11-07, which hid what Plenum holds from
    someone seeing it for the first time. On a window narrower than
    900px the side goes and the dropdown comes back.
  - **The agent's panel starts closed until a model is connected.** It is
    then as the person left it. A browser that already had it open keeps
    it open.
  - **One inner padding for panes**, page titles at one height, the
    Spatial page titled Spatial, one button size in the Trends bar, From
    and To kept together when the bar wraps, empty panes saying what to
    select, a button that cannot be pressed drawn plainly off, the sign-in
    fields named above them, and what the agent still needs said in the
    words of the Settings form.
  - With it, from the same day's testing: the Data sources device list
    keeps its toolbar and column heads in view while scrolling, and
    Trends has **Deselect points** in its bar.
  - Looked at on a test host with a sample building and no analytics
    store: Data quality findings, Trends charts and the Mechanical diagram
    with real data were not seen.

- **Diagnostics, and no rewrite for speed (proposed 2026-12-07;
  `diagnostics.md`). Not built.** The owner asked whether Plenum should
  move to a faster language, out of worry for an install with as many
  points as a whole campus. What was decided in the talk:
  - **No rewrite.** The heavy work is Postgres's and the analytics
    store's, the nodes are VOLTTRON, and the people likely to read and
    change Plenum know Python. One measured piece can be rewritten later
    if a measurement asks for it.
  - **Measure the real install as buildings are added, weekly,** and not
    a load test on made-up data (the owner's call).
  - **Built into Plenum, as a page,** so every install has it (the
    owner's call). The feel is that of a historian's diagnostics page:
    figures and a small chart with a warning line.
  - **Its own page, Diagnostics, beside Settings; admins only; every
    machine on it** (the Plenum host, the nodes, the store's host).
  - **Warning lines with defaults; a line on Home when one is crossed;
    no email for now.**
  - How it is measured and kept is the author's proposal and is in the
    document, with what the page cannot see.

- **Diagnostics as built (0.24.0, 2026-12-07; `diagnostics.md`).** The
  owner said "build it" the same day. What was decided in the building,
  all the author's calls:
  - **`plenum-web` collects, on a thread of its own, once a minute.** No
    service or timer to install on the host. A timer unit was the other
    way: it would be one more thing an installer can forget, and the
    figures matter most on the installs set up in a hurry.
  - **A node reports through `plenum-node-sync`,** which already runs on
    it with a token, to a route of its own (`/api/node/status`). Putting
    the figures in the config report would have sent them only when a
    device changed.
  - **The model's size has its own chart at the top of the long-term
    view** and is not drawn behind every chart, as the design said: two
    scales on one chart invite comparing heights that mean nothing.
  - **No timer in the page.** Refresh is a button, and the menu's mark is
    asked for on moving between pages, so that Diagnostics never keeps a
    forgotten tab signed in.
  - **A job's warning line is its own usual gap,** worked out from when it
    ran, not a setting: the timer's interval is the installer's to change
    and Plenum is not told.
  - **Weekly figures are added to as each minute is written,** so nothing
    has to roll them up and a week is right even when the service was down
    for part of it.
  - **Both the line on Home and a mark in the menu.** The owner asked for
    Home; the mark was the author's question, left unanswered when the go
    was given, and is one line to take out.
  - Verified on a test host with stand-in nodes and jobs, and in CI on a
    real ClickHouse for the store's own figures. Not yet run on a real
    install.
- **Diagnostics says why (0.24.1, 2026-12-07).** On the first real install
  the store's two sections were empty: its ClickHouse shows an account
  nothing of `system` until granted, and the page said only "not known".
  - **The store's own answer is kept and shown,** with the grant, where the
    figures would be. It is kept in one setting and written only when it
    changes; it goes by itself once the store answers.
  - **The grant is written out in the runbook,** with `SELECT ON` once per
    table as ClickHouse wants it. 0.24.0's runbook said ClickHouse allows
    every account, which is its default and was not this server's.
  - **A refused store is not a warning.** It answers and publishes; what is
    missing is a view of it, which the page now explains.
  - **A chart too young to draw says it is collecting.** An empty frame
    read as "not working" on the day of the upgrade.
  - **`CHANGELOG.md` starts here,** at the owner's ask: one entry per
    release, written in the release's own pull request, and the text of
    the GitHub release.

- **Alerts (0.25.0, 2026-12-07; `alerts.md`).** Asked what Plenum still
  lacked, the author named four things, alerts first; the owner said to
  build all four, in that order, the design calls being the author's. This
  reverses "no email for now" in the Diagnostics entry above, made the
  same morning. The calls:
  - **Only Diagnostics warnings are sent.** Data quality findings come
    every day, and a daily notice is one people stop reading.
  - **Twice a warning: when it has stood five minutes, when it has been
    gone five minutes.** No repeats, and the five minutes are not a
    setting.
  - **A webhook and email, and no format per product.** A webhook is how
    any chat, paging or automation tool is reached without Plenum naming
    one. The JSON carries a `text` field because many such tools show it.
  - **Where alerts go is kept in the secrets file,** not the database,
    and the webhook's address is a secret: with most tools the address is
    the key.
  - **`plenum-web` sends, on the collector's thread.** Nothing to install.
    The cost is that Plenum cannot report its own death; the document
    says to watch `/api/ping` from outside.
  - **No tool for an assistant** sets where alerts go.
  - Verified on a test host: a real HTTP post to a local receiver, a real
    message to a local mail server, and the page. Not yet run on a real
    install, against a real chat tool, or against a mail server that asks
    for a sign-in.

- **Virtual points: the owner and the points are found by typing (0.25.1,
  2026-12-07; `data-integration.md`, "Finding the owner and the
  points").** Making virtual points on a real building, the owner found
  **Belongs to** and **Add a point** to be two long lists to scroll, with
  no search, and could not find the meters; how to fix it was left to the
  author. The calls:
  - **One box for both, filtering in the page.** The lists are already
    loaded, so nothing is asked of the server per keystroke.
  - **Narrowed by kind, not by a tree.** Equipment, Meters, Loops and
    systems, Spaces: the four things a point can belong to. A tree would
    be a second Mechanical page inside a form.
  - **Every meter can be chosen.** That only meters marked virtual were
    listed was an oversight of 0.21.0, not a rule.
  - **Add a point opens on the owner's own points.** The whole building is
    one click away, and is what opens when the owner has none.
  - **Templates get the same box over classes and names**, with how many
    equipment have each, since that is what a template's formula names.
- **Activity (0.26.0, 2026-12-07; `activity.md`).** The second of the
  four additions; the owner had meant to ask for it himself. The calls,
  the author's:
  - **The database keeps it, with triggers,** not the code that makes the
    change and not a union of the `_by` columns. Four fronts and over 140
    operations would each have had to remember; the columns left out
    devices, bindings, settings and every removal. A list with holes
    reads as "nothing happened".
  - **Only a connection that says who it is for is recorded.** The web
    app, the agent, the MCP server and the command line say; scheduled
    work and nodes do not, and so the list is what people did.
  - **One transaction is one entry,** with a count and up to five names
    for each kind of thing. A load is one line, not a thousand.
  - **That something changed, not what it was before.** Before and after
    values mean copying rows that can hold secrets and deciding column by
    column what may be shown. Formulas and Wiki pages keep their history
    already.
  - **Everyone reads the model's changes; the setup and sign-ins are an
    admin's.** Sign-ins are read from `auth_event` where they have always
    been written, and only when asked for.
  - **Every table is decided.** A test fails until a new table is listed
    as kept or as not kept, with the reason.
  - **Kept 400 days,** a year and a month, so that "this time last year"
    can be answered. Not a setting.
  - **Not a tamper-proof audit log,** and the document says so: a change
    made straight in the database is not listed, and a database
    administrator can alter the rows.
  - It found a wrong message on its first day: `plenum load-attributes`
    said "refused" after writing the rows that matched. Fixed here.
  - Verified on a test host through all four fronts, with the page seen
    in a browser. Not yet run on a real install or beside a real load of
    a building.

- **Backup and restore (0.27.0, 2026-12-07; `backup.md`).** The third of
  the four additions. The calls, the author's:
  - **Postgres's own `pg_dump`, and a file `pg_restore` reads without
    Plenum.** No format of ours: the day it is needed is the day nothing
    else works.
  - **Checked before it is named.** The dump is read back and then
    renamed, so a file with a backup's name is whole.
  - **The master key, `plenum.env` and the secrets file stay out,** as
    "How the store is protected" decided for the key. The command says so
    every time it runs.
  - **A systemd timer runs it, not `plenum-web`.** A backup should not
    depend on the web service being up.
  - **It is a job like the others,** recorded in `job_run`, so Diagnostics
    and Alerts cover it with no new table, page or setting.
  - **No warning for an install that never used it.** Plenum cannot know
    you back up another way. Once backups come on a schedule, one that
    stops is a warning; the gap is never taken as under a day.
  - **Restore is careful by default:** a dry run, `--replace` to land on a
    Plenum, refused while anything is connected, the old schemas set
    aside until the backup is in and put back if it is not.
  - **Host and command line only.** No page, route or assistant tool takes
    a backup or restores one.
  - **The store's point data is not Plenum's to back up,** and `deploy.md`
    no longer says ClickHouse needs no backup: its model tables do not,
    its point data does.
  - **Restore runs `pg_restore` into `psql`,** not `pg_restore` alone, so
    that a setting a newer client writes and an older server refuses can
    be left out. CI found it: its `pg_dump` was 17, its server 16, and the
    restore stopped on `transaction_timeout`. Backup also takes the
    server's own version of the tools where a host has several.
  - Verified on a test host: backup, restore into an empty database,
    restore over a Plenum, a restore made to fail. Not yet run on a real
    install, with a large database, or on a second host.

- **A sample building (0.28.0, 2026-12-07; `demo.md`).** The last of the
  four additions. The calls, the author's:
  - **A model, and no values.** Made-up samples would need the analytics
    store, and data that looks real is the wrong first impression for
    software about data you can trust. The pages that need values say
    what they need.
  - **Only into an empty Plenum,** and no command to take it out. Start
    again with a new database. A remover could not know what real work had
    been built on the sample since.
  - **Built through `ops`,** not inserted, so it is a model Plenum would
    accept and a test rebuilds it on every change.
  - **In the package, not in `examples/`,** so it works from an installed
    wheel with no clone.
  - **Command line only.** No button and no assistant tool.
  - Verified on a test host: built from an empty database through the
    command, every page of the model opened in a browser with no errors.
    Not yet run by someone new to Plenum, which is the real test.

- **The device list stops reading every sample (0.28.1, 2026-12-07).**
  The first finding of the Diagnostics page built that morning: on the
  first real install Home took 17 seconds, the node list 7.5, the device
  list 5. `connection_status.last_sample_at` was a max over a join to the
  samples table, so every load read every sample held.
  - **One index entry a topic** (a lateral `order by ts desc limit 1` on
    the historian's own `(topic_id, ts)` index), and the newest of those.
    No new table, no stored "last seen" to keep in step, no change to what
    the node writes.
  - **`samples_24h` is left as it is.** It counts a day's samples through
    the index, about 0.13 s for 1.3 million. It grows with the points, and
    is the next thing to move if the node list slows again.
  - **Publish's state is not in this change.** It rebuilds every
    building's published state to compare on each load: seconds with many
    buildings, and Home asks it too. It needs its own design (what
    changed since the last publish, kept as changes happen).
  - Measured on a test database of 6.5 million samples over five days:
    device list 4.9 s to 5 ms, node list 5.4 s to 0.15 s. Not yet measured
    on a real install.

- **What is published is worked out once, until the model changes (0.28.2,
  2026-12-07).** After 0.28.1 Home still took 8 seconds on the first real
  install. A test model of its size (512 buildings, 13,000 floors and
  rooms, 2,500 points) showed three causes, none of them the one 0.28.1's
  note expected.
  - **A count of changes, kept by the database** (`model_change`,
    migration 0066; `ops/model_stamp.py`). Every table of the schema has
    a statement trigger that adds one to the count, once for a
    transaction. `publish_status` keeps the part of its answer that
    depends on the model alone, with the count it read first, and works it
    out again only when the count has moved. Considered and left: a timed
    cache (Home would say "changed" for minutes after a publish), a
    background refresh (seconds of work every minute for ever, and still
    late), Postgres's own table statistics (they trail a commit by a
    second or more, so a save followed by a look would lie).
  - **Exact, not nearly.** The count is a row per connection, so two
    people saving never wait on each other; it becomes visible with the
    commit that made it and goes with a rollback. The count is read before
    the work, so an answer can only be newer than its count, never older.
    A transaction that has changed the model and not committed keeps
    nothing and is handed nothing kept.
  - **Watched unless named.** Every table is watched except those written
    all the time by Plenum, a job or a node, which no published area reads
    (`NOT_WATCHED`, each with who writes it). A table watched without
    need costs a recount; one left out by mistake would show a stale page,
    so a new table is watched (`select watch_model('it')` in its
    migration) and a test fails until it is one or the other. A node's own
    row is watched for what a person sets only, since the node writes when
    it last asked every minute. As a second lock, nothing is kept longer
    than ten minutes.
  - **Kept in the web service's memory,** not in a table: one process
    serves the pages and the assistants. The command line works it out
    each time, as before.
  - **`jit = off` on Plenum's connections.** The planner priced the node
    list, the device list and Home's point count high enough to compile
    them, and they then ran in milliseconds: half a second of compiling
    each. Plenum runs many small statements and no long ones in Postgres
    (the long work is in the analytics store), so it is off for every
    connection Plenum opens, and nobody else's.
  - **Home asks whether a node is sampling, not how much.** From the
    newest sample, which 0.28.1 made cheap. The day's count stays on the
    node list, where it is read.
  - Measured on that test model, in the web app: Home 2.4 s to about
    0.3 s, Publish 1.3 s to 0.1 s, node list 0.5 s to under 0.1 s. The
    count did not move over a few idle minutes with the web service's
    collector writing its figures. Not
    yet measured on a real install, and not with real nodes checking in.

- **The model's count moves for the model only (0.28.3, 2026-12-08).**
  0.28.2 on the first real install: Home 4 s, Publish 3.75 s, where the
  test model had shown 0.3 s and 0.1 s. The count moved all day, so
  nothing kept lasted.
  - **What moved it:** `node_token.last_used_at` and
    `access_token.last_used_at` (every request by a node or an
    assistant), `app_user.last_login_at`, the send's
    `point_stream_building.last_run_at` every five minutes, and the
    virtual points job's progress on `virtual_point`. "Watched unless
    named" was the safe default for a stale page and the wrong one for
    this: bookkeeping columns sit on tables that are otherwise a person's.
  - **Taken out** (migration 0067): the three sign-in tables and the
    send's table are not watched; `virtual_point` is watched for what a
    person sets. The rule stays watched-unless-named, because a stale
    page is still the worse failure.
  - **The lesson is the test, not the list.** 0.28.2 was measured on a
    web service with nothing talking to it. This one was checked with a
    node asking for its configs and reporting, an assistant's token in
    use, a sign-in and page loads, and the count did not move. A send
    run and the data quality job were checked by their statements in a
    test, not by running them: they need the analytics store.
  - **The count says what moved it.** `model_change` keeps the time and
    the table of each connection's last change, and Diagnostics shows the
    newest. The next table that is written all the time is then seen on
    the install, by anyone, and not found by reading the code.
  - **The day's count of samples leaves the node list's first load.**
    0.28.2 measured it at 0.1 s for 1.2 million and left it; the real
    install takes 4.2 million a day and it took 3.9 s. Settings shows the
    block and asks for the count afterwards. Kept exact, not estimated.

## 2026-12-09

- **ASHRAE 223 is published; Brick stays the ontology, and no 223 export
  yet.** ANSI/ASHRAE Standard 223-2026 (Semantic Data Model for Analytics
  and Automation Applications in Buildings) is on sale from ASHRAE. Earlier
  entries here call it 223P and a draft; they are left as written.
  - **The ontology is free.** One Turtle file at
    `https://data.ashrae.org/standard223/` holds the classes and the SHACL
    rules, under Apache 2.0 (Plenum's licence), with QUDT for units. The
    standard's text is what is paid for. So an export, and validation
    against the rules, need nothing bought.
  - **What Plenum already holds for it.** Equipment and its parts, the
    location tree, loops and systems, and points with a unit (and the
    unit's QUDT name) and a BACnet address: 223's Equipment, PhysicalSpace,
    System, Property and BACnet external reference.
  - **What it lacks is the centre of 223.** 223 joins equipment through
    ports (connection points) and the duct, pipe or conductor between
    them, each with its medium. Plenum's `feeds` says that one thing
    serves another and no more. Also missing: a sensor as its own
    equipment (Plenum has the point), domain spaces, and a quantity kind
    on every property. (Plenum's `connection_point` table is a device's
    address, not a 223 connection point.)
  - **Not generated.** Ports and connections worked out from `feeds`
    would be facts nobody recorded. An export writes what the model
    holds, so this waits until the model holds it.
  - **Meters fit poorly.** 223's one meter class is the electricity
    meter, and its rules want a voltage sensor and a current sensor
    inside each. Water, gas and steam meters have no class.
  - **Read from the ontology file** (stamped 2026-10-06, still named
    `223p.ttl`) and the store's listing; the standard's text was not
    read. Not checked: whether a model may say two things are connected
    without ports and still conform.
  - **When to come back to it:** an owner wants a tool that reads 223, or
    a contributor asks for the export. The first step then is the medium
    on each `feeds` link, which is useful to Plenum without 223.

- **History import: a landing table, and a copy inside the store (0.29.0,
  2026-12-09).** The 2026-12-03 design copied history from "the owner's
  existing time-series table". Most owners have no such table in the
  store, so the question was where the rows come from.
  - **Not through Plenum.** One owner's history is near 100 billion rows.
    It cannot pass through the web service or Postgres. A sender writes to
    one narrow table in the store and Plenum copies from there, in the
    store.
  - **The landing table names nothing.** Source id, time, value, unit. No
    site, equipment or tags: those are the sending system's model, and
    Plenum's model is the one readers get. It also keeps the table the
    same for every sender, so the core names no vendor.
  - **Two kinds of data source.** A *timestamp* source is read by Plenum,
    which stamps the time (BACnet, Modbus). A *sync* source already holds
    the time (an existing historian). History import is the past of
    either; a sync source's new data is a later release, and goes through
    Plenum like any source's so that every page sees it.
  - **Insert only what is missing; never replace.** The first draft
    deleted a month's imported rows and wrote them again. A second, partial
    send of a month already copied and cleared would then have deleted
    history it could not put back. A repeat now adds the times a point
    does not have, and taking a point's history out is its own act
    (`remove_history`), for the wrong match.
  - **The map is a table in the store** (`history_map`), swapped at the
    start of a copy, not a list in the text of a query: a building has
    thousands of points, and a statement that inserts cannot carry them.
    One copy runs at a time because of it.
  - **A point may carry a historian id.** The copy matches on it, so it
    has to be settable after a point is bound. Bringing ids with you is
    still the owner's work in this release; proposing matches (by device
    address, then by name) and confirming a match by comparing the two
    systems' recent values is designed and not built.
  - **A history correction leaves imported samples alone.** They arrive
    in the point's unit and never went through its adjustment.
  - **Left for later, and said on the Help page:** data quality over
    imported ranges, virtual points over them, reading an existing table
    in place, clearing unclaimed rows from Plenum. Not measured: a real
    building's month.
- **Sync sources: a system that holds samples sends them; Plenum holds
  the marks (0.30.0).** Step 2 of the history import design. Technical
  calls were the builder's, delegated by the owner on 2026-12-09.
  - **Two kinds of source, told apart by who stamps the time.** A device
    is read and stamped by Plenum. A sync source already holds the time
    and sends. The intake is general: it names no vendor, and a sender is
    written for its system.
  - **Held where devices are held.** A sync source is an
    `acquisition_node` of kind `sync`, each group of its points a
    `connection`, its points `connection_point` rows. That is what makes
    binding, the Data integration page, publishing and streaming work for
    it with no second copy of any of them. The alternative, tables of its
    own, would have needed a second binding path.
  - **Samples go where the historian writes** (`volttron.data`), so
    `sample` and everything above it are unchanged. The design had left
    this open.
  - **The sender is stateless.** Plenum keeps how far each point has been
    received (`sync_mark`) and tells the sender; kept in its own table
    because Postgres deletes samples after a few days.
  - **Plenum sets the pace**: the group's tuning is how often the sender
    is asked to send. No new setting.
  - **Only bound points take samples, and nothing older than Postgres
    keeps.** Bulk history stays out of the web service and goes by the
    landing table (0.29.0). A past day gets its own partition on arrival,
    so it is dropped with its day and not left in the default partition.
  - **A group's status is the sender's last call, not its newest sample**,
    because a source's times may run a day behind by design.
  - **The store marks them**: `point.origin = sync`, `point_data.source =
    sync`, design version 11. No interval is promised for a synced point.
  - **Adding a source and renewing its token are an admin's**, on the
    screen as well as the host. A node token is still issued on the host
    only: it can fetch device logins, and a sync token cannot.
  - **A point list sent again writes nothing when nothing changed**, so a
    sender that sends its list on every run does not fill Activity.
  - **Left for later:** a sender for a particular historian, landing rows
    matched by a synced point's binding, data quality that knows a source
    runs behind, removing a source.

- **2026-12-10, 0.30.1: a sync source is shown as one data source, and
  bound from a tree.** 0.30.0 showed a source as one row a site on Data
  sources, each a flat list: a source of many sites did not read as one
  system.
  - **One row a source on Data sources; its Points are the bound ones.**
    What a source lists may be a thousand times what is wanted.
  - **All of what it lists is on Data integration, as a tree**: site,
    equipment, points, each Bound or Unbound, read a level at a time
    (`sync_tree`). The equipment is what the sender puts in
    `attributes.equip`; nothing in Plenum knows whose word it is.
  - **Storage is unchanged.** A site is still a `connection`, which gives
    it a pace and a switch; only the screens and two read calls are new.
  - **`get_setting` ends the caller's transaction**, which is how 0.30.0
    lost a source's "last heard" on two of its three calls. What reads a
    setting after a write now reads it on its own cursor.
  - **The SkySpark sender is `contrib/skyspark-pod`**: its source for
    whoever wants to read what runs inside their historian with a Plenum
    token, and the built pod beside it, because building it needs
    SkySpark's own libraries and so cannot be done in this repository's
    checks. It is developed outside this repository and copied in.
  - **It sends only stored history.** A point whose history is computed
    when read has nothing to copy and is left out of the point list.
  - **It can trust one named certificate authority** (`plenumCertFile`),
    since a Plenum behind `tls internal` is common and a JVM does not
    trust it.

- **2026-12-10, 0.30.2: what is set about a sync source is set in Plenum.**
  The first real source had its project and the sending of its point list
  decided by a file and a function on the source's side.
  - **A source is for one project, checked by Plenum.** The sender says
    which project it runs in; Plenum, not the sender, refuses another. A
    check only in the sender would trust each sender to be written right.
    The field is `scope` in code and **Project** on the screen: Plenum
    does not know what the source system calls its divisions.
  - **Learn is an ask, not a call.** Plenum never reaches into a source
    (that is what makes it a sync source), so Learn leaves a mark the
    sender is told of at its next call. The alternative, Plenum calling
    the source's own API to browse it, was considered and set aside: it
    needs a login to the source and a path into it, and a second protocol
    beside the sender.
  - **The whole point list is still held in Plenum.** It is names, not
    data, and binding needs rows to bind. A list of some tens of thousands
    of points is small; a much larger one is narrowed by the sender's own
    filter.

- **2026-12-10, 0.30.3: a meter is something a point is bound to on Bind.**
  Meters were kept off Bind because they are made and wired on Utilities
  (0.11.0). That left no screen where a point could be put on a meter,
  which the first sync source showed at once: utility interval data
  belongs on meters. The owner asked for the left side to be chosen by
  kind, as the Virtual points picker is.
  - **Meters are listed, not made, on Bind.** Bind changes no model;
    Utilities stays the one place a meter is added or linked.
  - **One list with a kind choice, not a tab for each kind.** The find box
    and the counts work across kinds, and a point is still dragged the
    same way whatever it lands on.

- **2026-12-10, 0.30.4: on Bind, the middle says what is selected.** With
  meters on Bind the owner found he could not tell which meter he had
  selected well enough to bind to it: the middle listed its points and
  nothing about it.
  - **A row's points open under the row.** They are part of the thing, so
    they are shown with it, and the middle is free.
  - **The middle is the thing's details, read only.** A meter's ID,
    account and what it measures are what decide a binding. They are
    changed where the model is changed (Utilities, Mechanical), and a
    meter links there.

- **2026-12-10, 0.30.5: steam meters come with Plenum.** The decision of
  2026-11-10 left steam to each owner to add. The first owner to need it
  looked for it in the list and did not find it, and every owner adding it
  by hand gives it a name of their own.
  - **Steam Meter sits directly under Meter**, so steam is a utility in
    its own right, as gas is. It is not a Thermal Power Meter: that is a
    meter of heat flow in any medium, and an owner asks for steam by name.
  - **Building Steam Meter has two parents**, Steam Meter and Brick's
    Building Meter, as Brick's own Building meters have: being a Building
    Meter is what makes a meter the one a building's total is read from.
  - **Same identity as an owner's own.** The class has the IRI an owner's
    hand-added "Steam Meter" has, so one already there is kept with its
    meters and is not doubled.
- **2026-12-10, 0.30.6: Plenum's own text names another product only where
  Plenum connects to it.** The documents were cleared of such names the same
  day; the Help for Historian ID and its tip still gave one product as the
  example of a system that holds history. An example product in the app
  reads as a dependency Plenum does not have. A protocol or a product is
  named where there is a data source or a sender for it, and nowhere else.

- **2026-12-11, 0.30.7: a binding to a sync source is also the match for
  its past data.** The first part of matching a source's points to
  Plenum's (the rest, proposals for points a device is read for, follows).
  - **The binding is the match.** A person who binds a source's point has
    already said which point it is. Asking for the same id again as a
    historian id was the same answer twice.
  - **It is written as the historian id, not as a second way to match.**
    The copy keeps one rule (the published historian id), a person sees
    the id on the point and can change it, and nothing about it is
    particular to one kind of source.
  - **A person's own word wins.** An id already carried by something is
    not taken from it.

- **2026-12-11, 0.30.8: a point's panel says where its data comes from and
  what its history is matched by.** 0.30.7 wrote a historian id on a point
  and its text said the panel showed it; the panel did not.
  - **The id is shown where it is used.** A person who binds a source's
    point has to be able to see, and correct, the id its past data will be
    matched by. It is the same control an equipment has.
  - **The data source is named.** A device's name does not say which node
    reads it, and for a sync source the "device" is only a site of the
    source. The panel names the source first.
  - **A sync source's point is not judged by a poll interval.** Plenum does
    not poll it; the source sends what it has, which for metered data can
    be days old. Calling that "not sampling" in red was a false alarm. The
    panel says *synced* and how old the newest sample is, and leaves the
    question of whether the source is sending to the source's own status.

- **2026-12-11, 0.30.9: no module per product for a system that collects
  its own points; it publishes, Plenum subscribes.** The placeholder kind
  for a station-side JSON module is removed.
  - **Why not a module.** Any module installed on a station has to be
    signed, installed with a restart, and rebuilt when the station's
    platform changes version, by whoever maintains it. Reading a station
    through a query protocol asks it for work on every request and needs
    a user account on it.
  - **Why MQTT.** The system calls out to a broker with its own login or
    certificate, nothing connects into it, and one source in Plenum serves
    every product that can publish. It is live data; past data comes by
    history import.
  - **A placeholder is not left in the product.** A kind that can be
    picked and cannot work reads as a promise. The MQTT source appears
    when it is built.

- **2026-12-11, 0.31.0: an MQTT source is a sync source whose sender is
  Plenum.** Plenum subscribes to a broker a site already runs.
  - **Nothing new downstream.** A broker's values are held where a sync
    source's are, and the listener calls the intake a sender calls, in the
    same process. The tree on Bind, binding, the stream, publishing and
    the rules for what is taken were written once for sync sources and
    are not written again. The cost is that a group's "how often" profile
    means "expected at least every" for MQTT; that is said on the screen.
  - **A layout, not a parser per product.** Plain MQTT fixes no message
    shape, so a person says which part of the topic is the device and
    where the values, the time and the names are. A product's format is a
    preset of that, not code: the first is a LoRaWAN network server's
    decoded uplink.
  - **Values list themselves; there is no Learn window.** The design
    first had a person open a ten-minute window to see what a broker
    carries. A sensor that reports every hour would be missed by it, and a
    person would have to come back. The listener lists a value the first
    time it hears it, to a cap of 50,000 a source, and that can be
    switched off. Listing is cheap: nothing is kept for a value until it
    is bound.
  - **The message's time, else the arrival.** Which of the two a sample
    got is not recorded on the sample: the store has one time column, and
    a layout either names a time or does not.
  - **A separate service.** The listener holds connections open for
    months. Inside the web app it would stop with every restart and run
    once in each worker. `plenum mqtt run` is its own unit and reads its
    sources from Postgres every five seconds, so nothing is restarted to
    add one.
  - **Plenum's own client name and login.** A broker disconnects the
    earlier holder of a client name. Plenum makes a name for each source
    and cannot know other systems' names, so the screen and the help say
    not to reuse one.
  - **TLS is the default and plain is allowed.** Many site brokers listen
    only on 1883 inside a building network. Refusing them would keep
    people from trying the source at all; the row says *not encrypted*.
  - **Subscribe only.** Writing to a broker is control, and is not part
    of reading data.
  - **A client library, not Plenum's own protocol code.** Eclipse Paho,
    as an optional extra, so an install with no MQTT source carries
    nothing for it.

- **2026-12-11, 0.31.1: the web app runs the MQTT listener; one listens
  at a time.** This takes back 0.31.0's "a separate service".
  - **Why.** The first install of 0.31.0 needed a terminal on the Plenum
    host twice (an extra, a systemd unit) before a source added on the
    screen did anything. A source is added in Plenum; it should work from
    there. What a person sets up is the product, and a step outside it is
    a step some sites will not get past.
  - **The two reasons for a service, answered.** *It would run once in
    each worker*: the listener that holds a Postgres advisory lock
    listens, any other asks again every 30 seconds. The lock is held by a
    connection, so it is let go when its holder dies, with nothing to
    clean up. *It would stop with every restart*: it does, for the
    seconds a restart takes, and the broker holds what arrives meanwhile
    for a client it knows (a kept session, QoS 1). A site that wants more
    runs `plenum mqtt run` as before; the same lock keeps the two apart.
  - **A listener that loses Postgres lets go of its brokers.** It no
    longer holds the lock, so another may have taken it, and two clients
    under one name throw each other off. What it had heard and not yet
    written is kept and written when it listens again.
  - **The library is a dependency, not an extra.** A part of Plenum that
    starts by itself cannot depend on something the install may lack. It
    is one small package with no dependencies of its own. The `mqtt`
    extra stays as an empty name.
  - **"The broker closed the connection before answering."** A broker
    answers a wrong login. A connection that is reached and closed with
    no answer is something in front of the broker, and the message now
    says so. Seen at the first real site: a host access list.
  - **Also in 0.31.1: point data waits for the areas its points are on.**
    Starting a building's point data asked for its mechanical area,
    because a point's owner must be in the store. A meter is published
    with utilities, and a building with meters and no equipment has no
    mechanical area to publish, so its points could never be started
    (found with the first MQTT water meter). The rule is now what the
    reason always was: each area that holds an owner of one of the
    building's points, and no other.

- **2026-12-11, 0.32.0: Plenum's own broker is a standard Mosquitto that
  Plenum runs.** The second of the two ways a site uses MQTT (the first:
  a broker the site already has, 0.31.0).
  - **Not a broker of Plenum's writing.** A broker is what devices on the
    network connect to. A mature one exists and is one small program
    with one settings file; a broker written here, or one bundled as a
    library, would be Plenum's to secure.
  - **Run by Plenum, not set up beside it.** The package is installed on
    the host once, as Postgres is. Everything after is in Plenum: the
    switch, the logins, the topic rules. Plenum starts the broker as its
    own child with files it writes, so there is no second place where a
    person keeps settings, and no systemd unit.
  - **A login for each device; a device publishes and reads nothing.**
    Taking one device away must not touch the others, and a device that
    is lost or opened must not be able to read the site's data or speak
    as another device. Plenum alone reads.
  - **The password is made by Plenum, shown once, and not kept.** As a
    sync source's token is. Only the broker's own hash of it is stored.
    An assistant may make a login and is told to show the password and
    not keep it, as with that token.
  - **Plenum's own login is in the credential store** and the broker's
    password file is written from it, so the source that listens names
    it like any login and the two cannot differ.
  - **Plenum reads on the loopback, on a port of its own.** With the
    device port encrypted, Plenum would otherwise need a certificate
    that names the host's own address.
  - **Who is connected comes from the broker's log.** The broker's own
    status topics give counts, not names.
  - **Plain is allowed and said.** Many devices on a building network
    cannot do TLS. The screen says *not encrypted*.
  - **No bulk enrolment yet.** Sensors on a radio network reach MQTT
    through a gateway or a network server, which is one login. Logins
    are added one at a time until someone needs more.
  - **A LoRaWAN network server is not run by Plenum.** Weighed and left
    out: it is a system of its own (its own stores, a gateway part,
    radio settings for a region, its own upgrades), and running it would
    make every radio fault Plenum's. It publishes to Plenum's broker with
    one login. To be looked at again if many sites ask.
  - **Encryption is not an assistant's to set**: it names files on the
    host, and an assistant names files only in the uploads folder.
- **2026-12-11, 0.32.1: a JSON layout reads a list of records, by fixed
  names.** Systems that publish a building's points over MQTT send three
  shapes: one value a topic, an object of names and values, and a list of
  records. The third was skipped.
  - **No new kind of layout and nothing to set.** A list of records is
    read wherever a JSON layout meets one. A person who has to say what
    shape a message is before seeing one gets it wrong.
  - **The names are a short fixed list** (`id`, `name`, `point`, `tag`,
    `key`; `value`, `val`, `v`; `time`, `ts`, `timestamp`, `t`). Fields
    to name them otherwise wait until a real source needs them.
  - **A record's own time comes first.** That is what lets one message
    carry many readings of a value, which is how a source that was cut
    off catches up. No second path for past data is made for it.
  - **A unit in a record is still not read.** As for every MQTT value,
    the unit is set on the point.
- **2026-12-13, 0.32.2: the Data quality page is laid out the way a
  person cleans data.** The owner, coming to the page as a new user would,
  could not tell what to do on it: it was built around Plenum's record
  keeping (findings, outcomes, filters), not around the job.
  - **Before and after, one above the other.** The stretch as measured,
    the ways to clean it, and the same graph with the chosen way applied.
    Seeing both on one time axis makes the choice without explaining it.
  - **Plenum's suggestion is already chosen.** Most of the time the
    person only presses Commit. Plenum still writes nothing by itself.
  - **Leave blank is one of the ways.** To the store it is an exclusion,
    a different operation from a fill. To the person it is one more way
    to clean the stretch, so it sits with the others.
  - **Needs repair and This reading is real are the exceptions**, and are
    shown as such, under the steps.
  - **A person's words on the page, the operations' words underneath.**
    The outcome names in the store, the tools and the shell did not
    change (`source`, `dismiss`, `exclude`, `fill`); the tools'
    descriptions say what the page calls each.
  - **No confirm dialog on a fix.** The sentence beside Commit says what
    will be written, and Undo is always there. A dialog that is always
    answered yes protects nothing.
  - **Rules are where they are used.** They were listed in Settings and
    set only by asking, so a person looking at the page did not know they
    existed. They are a tab of the page now, with a sentence to fill in.
    Settings keeps a line that points there.
  - **A rule's group is chosen from the kinds of point that have data**,
    with how many each has, not typed. A rule for a class above them is
    made with Change on one of Plenum's rules; a rule for one point from
    that point's graph.
  - **Custom checks are listed and removed on the tab, not yet written
    there.** A condition is a formula; a form for one is its own piece of
    work and comes next.
  - **Each graph is scaled to what it draws.** With a reading of 900 °F
    taken out, the graph after shows the room's few degrees again; on one
    shared scale it would be a flat line.
- **2026-12-14, 0.33.0: Plenum may clean small problems by itself, by a
  rule the owner turns on.** Since 0.20.3 the outcome of a finding was
  always a person's. On a real building most of those choices are the
  same press: a short gap, the suggestion, Commit. The owner asked for
  that work to go away, and for Plenum to move toward running without
  being watched, carefully.
  - **A rule, not a judgment.** No model runs inside Plenum and nothing
    is scored or learned. Plenum applies the suggestion it already shows
    a person, under limits that are plain numbers. A scheme of levels
    earned by measured agreement was weighed and set aside as a lot of
    machinery for the first step.
  - **Off when installed, and one switch a kind of problem.** Out of
    range has its own switch, off like the rest: cleaning it can hide a
    sensor that is failing, and that is the owner's risk to take. A stuck
    value has no switch.
  - **How bold Plenum is depends on how long it has known the point.**
    Time alone: 30 days before it touches a point, a wider limit after
    90. Seasons and a count of clean days were weighed and left out. The
    clock starts again when the point's binding, unit or adjustment
    changes.
  - **Critical points are never cleaned by rule, and are listed first.**
    Critical is the class of point and the kind of thing it is on, with
    a list Plenum comes with and the owner changes. Two levels only.
  - **The list Plenum comes with is wider than first written down.**
    Water temperature and water flow are critical on anything, not only
    on plant equipment: the class vocabulary has no one class for "the
    plant", and a line a kind of plant equipment would have missed the
    headers and loops they sit on. Plant power is four lines (chiller,
    boiler, cooling tower, pump) for the same reason. An owner who finds
    it too wide removes a line.
  - **A point with no class is flagged and left.** Plenum cannot say
    whether it is critical.
  - **A daily limit a point.** A point that needs a fourth fix in a day
    has something wrong with it, and hiding that is worse than a gap.
  - **An undo is a no.** Plenum does not clean again what a person
    undid.
  - **Every number is the owner's**, shown as one sentence on the Rules
    tab. The two-hour ceiling is not: it is where Plenum's suggestion for
    a sensor ends.
  - **The count before saving is of what is waiting now**, not of a past
    period. What would have happened over the last month cannot be said
    honestly once those findings have been decided by a person.
  - **No separate switch to keep the rule off one point.** Marking the
    point critical does it, and says why.
  - **Recorded as "Plenum, by rule"**, with the limits in force, in the
    correction, in History and in Activity.

- **2026-12-14, 0.34.0: a Haystack server is read for its stored history,
  not its live values.** Plenum's one live path is to poll and stamp the
  time itself. A server that keeps history is the exception, and the rule
  is now said outright: **sync where the source keeps stamped history,
  poll where it does not.**
  - **Why read at all, after choosing MQTT (2026-12-11).** Publishing is
    still the route recommended for a new setup. But many stations
    already run a Haystack service, and reading it needs nothing
    installed, licensed or restarted there. It is an extra source for
    those sites, not a change of direction.
  - **History only, no watches.** The server stamped each sample, so an
    outage loses nothing, and small reads of stored rows are the lightest
    load there is. Subscribing to live values is what makes these
    services heavy at hundreds or thousands of points. Live sampling is
    left out until a site cannot do without it.
  - **Plenum pulls.** The other route, the server pushing its history,
    would make Plenum a Haystack server with that protocol's sign-in to
    keep safe, and needs a newer service on every station.
  - **A general Haystack reader, named Haystack.** Nothing in it is for
    one product. A controller station's own web sign-in is one of three
    ways to sign in, because that is what such a station asks of a caller
    that is not a browser.
  - **Stored as a sync source**, as MQTT sources are, so Learn, the tree,
    binding and late samples are the code already there.
  - **The pace is fixed in the reader, not left to the caller.** One
    request at a time, one point and one day a request, a pause that
    grows on slow answers. A person can make it gentler; nothing makes it
    parallel.
  - **Learn is one read, on demand.** The protocol has no paging, so a
    large server is narrowed by its filter, which a person sets.
  - **A recent empty answer does not move a point's mark.** History often
    reaches a supervisor late and in batches; moving on would skip it.
  - **No code that writes to a server**, so a login that could write is
    not a risk Plenum adds to. A read-only user of Plenum's own is still
    what the runbook asks for.
  - **Left for a second release:** a backfill of older history, and
    proposing the rebind when a point's path changed. A point's id on a
    station is its path, and the point record carries no history id to
    follow it by.

- **2026-12-14: the model is Brick; Haystack is read and adapted, not
  modeled.** The opening docs said "Brick is the ontology, Haystack tags
  are the field vocabulary" (first entry above, 2026-11). That read as if
  Plenum kept two models. It does not: classes, relationships, validation
  and the export are Brick's, the `tag` table made in the first migration
  was never written to, and no Haystack export was built. The README, the
  architecture page, R-13 and the operator workflow now say what is there:
  Plenum can read Haystack data and adapt it to Brick, and the goal is the
  same for other sources and vocabularies: read them, translate them into
  the one model. ASHRAE Standard 223 is the direction the model grows in. Left as they are for now: the empty
  `tag` table and the Haystack name recorded on an attribute
  (`attribute_def.haystack_tag`); taking them out is a migration and is
  its own change. Docs only, no release.

- **2026-12-14: a person may fill many findings at once, each by Plenum's
  suggestion (0.34.1).** The first building's findings were almost all
  four node outages of a few minutes, three thousand points each, and
  opening them one by one is not a job anyone does. An outage, and a line
  of several points, can be filled in one go.
  - **It is still the person's call.** They ask for it and see the count
    first. Plenum uses only the way it would have suggested for each
    finding alone; a finding with no suggestion is left.
  - **Critical points are left out unless the person includes them**
    (changed the same day, 0.34.2; first built as "always left"). The
    first real outage it was tried on was 142 critical points of 143. The
    tick is off each time and is a person's; automatic cleaning still
    never cleans a critical point.
  - **One batch, one undo.** What was filled together is one line of
    History; each correction is still its own record and can be undone
    alone.
  - **Not tied to the automatic cleaning limits.** A point that is too
    new for Plenum to clean on its own can be filled this way, because a
    person asked.
  - **Counts say what happened before how many points it touched.** The
    automatic cleaning count names outages and events first.

- **2026-12-14, 0.38.0: a learned check does not flag what nobody would
  look at.** 0.37.0 on a real building, the same afternoon: 185
  stretches on 72 of 217 room sensors, nearly all a few tenths of a
  degree on rooms a controller holds very steady. Counting "far" in the
  point's own spread is right for a point that moves and wrong for one
  that hardly does.
  - **Plenum's floor first, the owner's number second.** A spread is
    never less than 15% of the swing of what is compared with, nor half a
    percent of the usual value, so a rule is quiet without tuning. `least`
    is for the owner who knows that under two degrees is nothing to them.
    A fixed floor in degrees was not possible: Plenum does not know what
    a unit is worth to a person.
  - **The lesson for testing.** The test building's room swung six
    degrees a day. A point held steady is now in the tests, and each new
    statistical check gets one before it is released.

- **2026-12-14, 0.37.0: checks that learn what is usual for a point.**
  The third part of the cleaning work planned with 0.35.0 (there called
  "the next release"; 0.36.0 went to another piece of work).
  - **Medians and quartiles, not a model.** Unusual for the point, wrong
    for the time of the week, moved and stayed: each is a comparison of
    an hour's (a day's) median with the quartiles of the point's own
    recent hours. A person can be told it in a sentence and shown the
    usual range beside the reading. The store's own series functions
    were considered and left: they differ between versions of the store,
    and Plenum does not choose the version an owner runs.
  - **A learned check is a saved check with a method in place of a
    condition.** One list on the Rules tab, one kind of finding, the
    same Change, Remove, look and cleaning. A sixth kind of finding
    would have needed its own filter, words, suggestions and tools for
    no gain to the person reading the list.
  - **None when installed, and tried before it is saved.** These flag by
    statistics, so some of what they flag is not wrong. The owner picks
    the kind of point and the level after seeing 31 days of what it
    would have flagged.
  - **For a Brick class or one point.** Not for a kind of value: the
    cost is the group's history read every hour.
  - **They add to the list and clean nothing.** Automatic cleaning acts
    only on findings Plenum has a suggestion for, and it has none for
    these.
  - **Not built:** a time zone for the pattern (UTC hours, with the hour
    either side compared too); telling the weather from a fault;
    keeping the hourly medians so a look does not read the samples
    again, which is the first thing to do if these prove slow on a
    large store.

- **2026-12-14, 0.35.0: three more ways to fill, and a rule written as a
  formula on the page.** Automatic cleaning and the outage fill dealt
  with the short gap. What was left was the gap of hours, for which
  Plenum had no suggestion, and the rule an owner could only get by
  asking the agent.
  - **Typical day, from a similar point, from a file.** Each is plain
    arithmetic a person can be told in a sentence and see on the graph
    before it is written. No model is trained and nothing is learned
    between one fill and the next.
  - **A person picks them; Plenum does not.** None of the three is ever
    Plenum's suggestion, so none is used by automatic cleaning or by the
    fill of a whole outage. A typical day is offered first for a long
    gap ("Try this first") and still waits for Commit. They are opened
    to automatic cleaning only after they have been looked at on real
    buildings.
  - **A typical day is the same time of the week, not a calendar.**
    Plenum keeps no time zone or occupancy schedule for a building, and
    seven days back needs neither. The cost is the week either side of a
    clock change.
  - **An estimate is moved to meet the good samples either side.** A
    step at the edge of a fill reads as a fault to the next person and
    to the spike check.
  - **A formula's hours are read where the check says.** A time zone on
    the check, asked for only when the condition names `hour` or
    `weekday`, was chosen over a time zone on every building: it is one
    field for the one person who needs it. If Plenum later keeps a
    building's zone, a check with none set can use it.
  - **An owner's own program does not run inside Plenum.** Asked for as
    the natural thing for an advanced user. Code that is uploaded runs
    with the host's access to the model, the store and the network, and
    one bad script slows or stops the app; containing it is a product of
    its own. The formula language is deliberately not a program. The
    route for a program is outside: read the points, write findings back
    through a door Plenum controls. That door is not built, and waits
    for someone to ask for it.
  - **The new checks that learn what is normal for a point** (unusual
    for the point, broke its daily pattern, shifted and stayed) are the
    next release, each off when installed.

- **2026-12-14, 0.34.2: a Haystack source keeps the server's structure,
  and finds it without being told.** Tried on a server with 18,000 points
  the day 0.34.0 was installed: grouped by site alone, it opened as one
  list of every room in a hospital.
  - **Automatic first.** The place tags a record carries (site, building,
    floor) are used in that order with nothing set. A setting a person
    must know to change is not structure kept; it is structure offered.
  - **Real folders, not long names.** The levels are stored as a list
    beside the group and the page nests them. A name with the levels
    joined in it is still one line among hundreds.
  - **The group stays the unit.** A group is still one row on Data
    sources and one thing to switch off; a folder is only what groups
    share, built on the page. Nothing else that reads groups changed.
  - **Said by the list, not by the kind of source.** `group_path` is a
    field of a sync source's point list, so a sender can say it too. The
    separator of a name is never parsed: a building called
    "North/South Wing" would be cut in two.
  - **No migration, and one cost.** A server with building or floor tags
    gets differently named groups at its next Learn, so points bound from
    it under 0.34.0 are bound again. The release was hours old.

- **2026-12-14, 0.36.0: ASHRAE 223 beside Brick, and a medium on a feeds
  link.** 223 was published as 223-2026; the 2026-12-09 entry said watch
  it and build nothing. This is the first of two releases that build it.
  - **Beside Brick, not in place of it.** Brick stays the ontology the
    model is built in and the pages offer. 223 is the same model said a
    second way: Brick says what a thing is and what its points mean, 223
    says how equipment is connected. One model, two standards on the same
    things, in one export when asked.
  - **Everything of 223 comes from its file.** Classes, mediums, roles
    and domains are rows read from the standard's ontology, in tables of
    their own (`s223_class`): not in `brick_class`, which feeds every
    class picker. A copy ships inside Plenum and `plenum migrate` loads
    it, so an upgrade has no extra step and a host with no route out
    works. A later release is a file an admin checks and then loads; a
    class it drops is kept and marked, because a link may name it.
  - **The crosswalk is a table, and an owner can overrule it.** Which
    223 class a Brick class is written as ships with Plenum and is
    inherited down Brick's own class tree. No maintained Brick-to-223
    table was found to take instead; this one is Plenum's and is short.
  - **This reverses 2026-11-10 on one point: a link may carry a
    medium.** Then: Brick's `feeds` has no medium and Plenum adds none.
    Now a `feeds` link may carry one of 223's mediums, because 223 has
    the vocabulary and a handover in 223 will say it. It is recorded by a
    person and never derived, which was the objection then: which loop a
    link runs through cannot be worked out, and still is not.
  - **Nothing is made up to conform.** 223 requires inlets, outlets and
    connections on every equipment. Plenum does not hold them, so the
    export has none and the check says so. A finding is "against the
    standard" or "not recorded yet", never added together: a model built
    in Plenum has hundreds of the second kind and none is a fault.
  - **A second validator, as an extra.** 223's rules took `pyshacl`
    about a minute for a thousand statements and over four for 1,700;
    `shifty` took one to two seconds for the same models. The check uses
    `shifty` (the `s223` extra), per building, and keeps its last result.
    QUDT, which 223's rules read, ships with Plenum (CC BY 4.0).
  - **The store keeps its shape.** A medium is one column on
    `relationship` and the existing one on `serves`; a 223 class is one
    column on `class`. The reader of the store is an agent that reads
    flat tables with every chain already walked, and that stays true
    when connections arrive: they are walked at publish.
  - **Left for the next 223 release:** reading a complete 223 file in as
    a dry run, storing inlets, outlets, connections and junctions,
    writing them back out, a quantity kind on each point, and a medium in
    the 223 file (it belongs on an inlet or a connection, and there are
    none yet). A findings-before-and-after comparison when a 223 release
    is checked, as Brick's upgrade has, is also left: the check of a
    release today says what it changes in classes.

- **2026-12-14: a first look with `docker compose up`.** The first thing
  an outsider asked for, and public issue 12: seeing Plenum took Postgres,
  a Python environment and four commands.
  - **A first look, said plainly, and not a second way to install.** It
    serves plain http on `127.0.0.1` only. The runbook stays the one
    install; two would have to be kept equal at every release.
  - **No password ships.** The first start makes up the admin's password
    and prints it once. A default password in a public project is the
    one everybody knows. The database's and the store's passwords are
    fixed in `compose.yaml`, since no port to either is opened and only
    the containers reach them.
  - **Nothing new in Plenum for it.** The start script calls the commands
    a person would: `migrate`, `secrets init`, `demo --commit`, `user
    add`. So the wheel did not change and the image needed no release of
    its own.
  - **No model key in the image.** The agent's key is the tester's, typed
    on Settings or handed in from a `.env` file. A setting handed in
    empty is taken away at the start, so Settings shows the field as free
    and not as set by the server.
  - **The image is downloaded, and built only when it cannot be.**
    `pull_policy: missing` with `build: .`: a tester waits for a download,
    and a clone still works with no registry.
  - **The analytics store is a profile.** Most first looks never publish,
    and ClickHouse is the largest part.
  - **Tested as a person meets it.** CI builds the image and starts it on
    Intel and on ARM, signs in with the printed password, takes a backup
    and restarts (`docker/smoke-test.sh`).
- **2026-12-14, 0.38.0: the agent is not tied to one provider of models.**
  It could reach a model only through one company's API, direct or
  through a Bedrock-compatible gateway. Plenum is vendor-neutral about
  building systems and was not about this. Decisions:
  - **One more API, not one more library per provider.** Most providers,
    and most programs that run an open model locally, answer the
    chat-completions API. `chat_api.py` speaks it over plain HTTP, so one
    piece of code serves every provider in the list and any that is not.
    No provider's SDK was added.
  - **Named in the list, one path underneath.** A person looks for the
    name they know, so Settings lists providers by name and fills in the
    address. Names appear there and in the one Help page that explains the
    field, and nowhere else in the docs.
  - **Nothing chosen by default on the page.** A new Plenum shows "Choose
    a provider". In the environment an unset provider still means the
    first one, so that no existing install changes.
  - **The conversation keeps one shape.** `ChatClient` has the same one
    call the agent already made and translates on the way out and back.
    The go rule, who approved and the uploads folder are in `run_tool`,
    which no translation touches.
  - **Whole answers, not a stream.** The agent has always sent the panel a
    step at a time. Streams are where servers that copy this API differ
    most, so none is used.
  - **No output limit sent.** Providers disagree on the field's name, and
    a model that thinks first spends a small limit on thinking.
  - **More tools than fit.** The limit is 128 at the best-known provider
    and Plenum has more than 180. Past the limit the tools that read are
    sent by name, a short list of the most used first, and the rest are
    reached through `find_tool` and `use_tool`. What is left out is read
    from the tools (the ones with a `commit` option), not from a list kept
    by hand. A tool reached that way is shown and run as itself.
  - **What a provider adds to a tool call goes back to it.** At least one
    refuses the next request otherwise.
  - **Test connection sends a tool.** A model that cannot use tools then
    fails on Settings with the reason, not later in the panel.
  - **Tested against a stand-in.** `tests/test_chat_api.py` answers in
    the API's shape with no key, so it runs anywhere. It proves the
    translation and the rules, not how each provider's service behaves;
    the changelog says so.

- **2026-12-15, 0.39.0: a project's complete ASHRAE 223 model is read
  in, held and written back.** 0.36.0 said the model in 223. The goal the
  owner set is the other direction: when a project hands over a complete
  machine-readable 223 model, Plenum must take all of it.
  - **Storage is shaped from the standard, in tables of its own.**
    `s223_port` (a connection point: inlet, outlet or two-way, with its
    medium), `s223_connection` (duct, pipe, wire), `s223_node` (a junction,
    or a domain space: the part of a room a system serves), `s223_point`
    (a point's quantity kind, its sensor and where it observes),
    `s223_thing` (which entity a thing of the file became, with its exact
    223 class and the name it had there). Equipment, spaces, zones and
    points stay what they are: entities with a Brick class. 223 does not
    get a second copy of the building.
  - **The file is matched before anything is made.** Equipment and spaces
    by name within the building, points by BACnet device and object. A
    building whose devices were learned before its model arrived keeps its
    points, bindings and history. Matching by name alone is a limit, and
    the dry run says how much matched so that a person can judge it.
  - **Feeds links are worked out, and are ordinary links.** An outlet
    joined to an inlet is a `feeds` link with the connection's medium,
    through junctions, and a domain space is its room or zone. Everything
    that reads feeds (the tree, fed-by, `serves` in the store) works on a
    building read from a file with no change, and no new table is
    published. A reader of the store never follows a pipe.
  - **Feeds stays one way.** A 223 model has the return duct and the
    return pipe, so its connections form circles. A link that would lead
    back to where it started is not made; it is counted and the connection
    is still held. The alternative, feeds links in both directions, would
    make every room serve its own air handler.
  - **A link already there is a person's.** It is left alone, and takes
    the file's medium only where none was recorded; taking the import out
    takes that back.
  - **Nothing in the file is dropped.** What no table holds (control
    functions, a vendor's own relations) is kept as said with the import
    and written back. `--as-read` writes each thing under the name it had,
    and on the 22 published example models of the 223 project no named
    statement was lost. Those models are not shipped: their repository
    states no licence.
  - **An import is one piece.** It is a dry run first, like every write,
    and can be taken out: what it made goes, what it matched stays.
  - **Connections are not edited by hand yet.** They come from the
    project's model. Drawing them on a page is its own piece of work, and
    was left out so that this release could be complete about files.
  - **A sample that passes.** The demo building's air system ships as a
    223 model written for Plenum, so that the path can be tried with no
    data. `plenum demo` does not read it in: reading it is the thing to
    try.
  - **The `s223` extra is back.** The line that names the validator was
    lost from the package in a merge, from 0.37.0 to 0.38.1: an install
    with `[s223]` only warned, and the container image had no validator.
    The tests that need it were skipped without it, so nothing failed.
    The development requirements name it again, so CI runs them.

- **2026-12-15, 0.38.1: Data quality opens on every building when none is
  chosen.** The page was built for one building at a time, and said
  "Choose a building" until one was. The first owner with more than one
  building could not tell which had a problem without opening each.
  - **A list, not a merged list of findings.** Cleaning stays one building
    at a time; what was missing was where to look. So the page lists
    buildings with a count, and a click opens the building.
  - **The count is the building's own.** It is worked out the way the
    building's list is (the same window, the same "needs attention", an
    outage once), so the two numbers cannot disagree. A different, cheaper
    count would have been a second number to explain.
  - **Worst first means critical first.** A building with one finding on a
    critical point is above a building with a hundred on others: that is
    what critical was defined for.
  - **A zero has to be earned.** A building not checked yet, not
    streaming, or whose checks failed says so, and is not shown as clean.
  - **The same answer for an assistant.** `data_quality_buildings` exists
    so that an assistant starts there when no building is named.

- **2026-12-15, 0.40.0: the sample building gets made-up values.** The
  0.28.0 choice (no values: they need the store, and made-up data in a
  product about trustworthy data is the wrong first impression) is
  reversed. With the Docker first look the store is one option away, and
  a tester never saw Trends or Data quality do anything.
  - **Said on every page, not only in the docs.** `status` carries
    `simulated_values`; the web app shows it in the header on every page,
    the command line and the `status` tool report it, and the building's
    wiki page lists what was planted. An assistant is told to say so.
  - **Written where a node writes, and nothing after that knows.** The
    values go into the historian's table by the same function a sync
    source and an MQTT source use. Streaming, the checks and cleaning are
    the ordinary ones, so what a tester sees is what a real building gets.
  - **The same minute is always the same value.** No random numbers: a
    run after a stop writes exactly what an unbroken run would have.
  - **Faults are planted at the sizes the installed checks find,** on
    working days, counted from the first day of the values. A fault the
    defaults miss would teach nothing.
  - **The sample's points are classed.** Data quality checks a
    temperature sensor only once it is one. `plenum demo` now classes its
    points, which is also what a finished binding looks like.
  - **Only the sample building, only from the host.** It refuses anywhere
    else, and there is no button and no assistant tool, as for
    `plenum demo`. Made-up values can never be mixed into a real
    building.
  - **In Docker, a loop in the container and not a timer.** A real
    install runs `plenum publish stream` from a timer; the first look has
    none, so the script that writes the values runs it each minute.

- **2026-12-15, 0.40.1: a source's arrangement inside a site is kept
  beside the equipment, not made into groups.** A site of a sync source
  opened as one list of all its equipment; the source's floors and rooms
  were lost.
  - **A path on the point, not more groups.** 0.34.2 let a group say where
    it is (`group_path`), and a source could have made each floor or room a
    group. That renames groups, and a bound point is known by its group and
    its id: everything bound would have gone missing. `equip_path` says
    where the equipment is inside the group and leaves the group alone.
  - **Said by the list, for any source.** It is a list of names, outermost
    first, on the point as listed. Plenum does not ask what a level is (a
    floor, a room, an equipment): it shows what the source says.
  - **An equipment that others are part of is one line.** It opens to its
    own points and to its parts, rather than appearing once as a folder
    and once as an equipment.
  - **The place is part of which equipment it is.** Two of one name at two
    places are two entries, and the points of one are asked for by name
    and place.
  - **The side menu's group titles are headings.** They were smaller and
    lighter than the pages under them, and read as lesser pages.


- **2026-12-15, 0.40.2: percent and percent relative humidity are one
  measure, and "ACH" is `/h`.** A month of one building's history left 239
  points out of the copy for their unit.
  - **Spellings are aliases.** "ACH" was in no list, so it resolved to
    nothing and could not be compared. It is air changes per hour, which
    the units list already holds as `/h`.
  - **Two quantities, one measure.** The list keeps `%` as a ratio and
    `%RH` as humidity, so that each is found under its own heading, and a
    conversion asks for the same quantity. Between these two there is
    nothing to convert: the number is the same. The rule names that pair
    rather than dropping the quantity test, which still keeps volts from
    amps.


- **2026-12-15, 0.41.0: past data is asked for in Plenum, and the sender
  picks the request up.** Bringing a building's years in took a person at
  the source to run the sender for a span, and a person at Plenum to copy.
  - **Plenum does not reach into the source.** It holds the request and the
    sender asks, as with Learn (0.30.2). A sync source is a system Plenum
    has no login to, and that stays so.
  - **The rows still go straight to the store.** A request changes who
    starts the work, not where the samples travel: hundreds of millions of
    rows a building-year do not pass through the web service. So a sender
    keeps its own account in the store, and Plenum hands out no store
    credentials.
  - **Which points is not a new mapping.** A published point claims a
    source id by its historian id, and binding fills that in. The request
    asks for exactly those ids, so a point that is bound, or that carries
    the source's id, has its past data found with nothing more said, and
    nothing is read that no point would take.
  - **A month at a time, newest first, each copied as it lands.** A month is
    the unit the landing table and the copy already work in. Newest first
    shows the recent past soonest and leaves no hole when a request is
    cancelled.
  - **A month is handed out again until it is reported.** The sender keeps
    no state for this either. Sending a month twice costs time and nothing
    else.
  - **How far back each point was sent is kept**, so that binding fifty
    more points and asking again reads fifty points and not the site.
  - **A failure stops the request and waits for a person.** A store that
    refuses will refuse the next month too; trying each month in turn would
    only spend the source's time.
  - **A dry run of a copy counts in the store.** It used to report the
    landing rows and no number of samples, which read as "nothing to add"
    when a month had been copied before.
- **2026-12-16, 0.41.1: a point's state names are published with the
  point, not with each sample.** A multi-state point's samples are the
  state's number. A reader of the store could not say what a number meant,
  and an assistant that cannot is tempted to guess.
  - **On the `point` row, as JSON in one text column (`states`).** The names
    belong to the point and seldom change, so they are said once. One
    column keeps the table one row per point, and JSON keyed by the value a
    sample carries reads in any language and in the store's own functions.
    A second table of point, number and name was the other choice; it adds
    a join to every question for no gain at this size.
  - **Samples stay numbers.** Writing the name on each sample would rewrite
    history when a name changes and would make a count of states a string
    comparison.
  - **Null means not known.** A missing name is said as missing. Plenum
    does not invent names from a class or from another point.
  - **The names come from the device at Learn**, the same place for every
    kind of device that has them. A controller read over REST is now asked
    as a BACnet device already was, in a request of its own, so a
    controller that will not answer is still learned.
- **2026-12-16, 0.41.1: every time written to the store says it is UTC.**
  Plenum keeps times in UTC and often carries them with no zone. The
  store's client reads a time with no zone as the local time of the host,
  so one such time, where a point's own samples begin, moved by the host's
  offset and a history copy overran it. The tests ran on hosts in UTC and
  could not see it.
  - **Fixed where times leave Plenum**, in the two calls that write rows,
    not at each caller: a caller added later cannot bring the fault back.
  - **A test now runs a copy with the host's zone set away from UTC.**
  - **The copy enforces its own rule.** "Nothing copied at or after a
    point's first sample of its own" is now checked after each month and
    what breaks it is taken out, so a store left wrong by an earlier
    release is put right by the operation a person would run anyway, with
    a dry run that counts first. A separate repair command would have been
    one more thing to know about.
- **2026-12-16, 0.42.0: an owner name several owners share is refused, not
  guessed.** In `[Owner: Point]`, Plenum used to take the owner in the
  virtual point's own building when a name was shared. At a plant whose
  meter adds up meters in other buildings, that is the wrong one, silently.
  - **Refused with the choices listed**, and the owner can be written by
    meter ID or as `Name (Building)`. Saved formulas are unchanged: they
    were always kept by point id, only how they are shown changes.
  - **The default step for points from a sync source follows their
    samples' spacing**, read from the latest samples, because such a point
    has no sampling rule in Plenum and five minutes was a guess.
- **2026-12-16, 0.42.0: a class must say what the names say, and a valve's
  point belongs to the valve.** Fault rules on a real building could not
  tell a reheat valve's command from a chilled water valve's: both were
  bound to their box or air handler as a plain Valve Position Command, and
  only the name said which. The Brick check passed them, rightly by Brick's
  rules: it checks that a class exists and a link is allowed, never that
  the class is the most specific one.
  - **Brick's way, not a new point class.** Brick has no "reheat valve
    position command"; it puts what a valve controls on the valve, an
    equipment that is part of the box. So the fix is a Reheat Valve part
    owning the command, not an owner-added point class. Rules then find a
    box's heating valve by walking box, part, class.
  - **Points can move (`move_points`).** A point is handed to another
    owner, or to a part of its equipment made on the way, keeping its id,
    binding and history. Until now the only way was unbind and bind again,
    which made a new point and left its history behind.
  - **A check that reads names (`too_general`).** It lists points whose
    class or owner says less than their names, or something else. It reads
    words in no vendor's dialect and changes nothing; a finding is a
    question for a person, as a Brick finding is. Kept apart from the SHACL
    check so that check stays Brick's own verdict.
- **2026-12-16, 0.42.1: fixes from a second campus modelling over MCP.**
  - **Mechanical refuses a meter.** Mechanical leaves meters out, so a
    meter linked there was written and never seen. A meter's links are
    Utilities' (`meter_link`); refusing says where to go.
  - **Making a zone keeps the medium.** The box-to-room links a zone
    replaces may say what flows (air); that moves to the box's one link
    with the zone when the box's links agree, and is reported when they do
    not. Removing a zone puts it back on the room links.
  - **The ASHRAE 170 space type is asked only of healthcare rooms.** 170
    is the ventilation standard for health care; on an academic campus the
    advisory was on every room and meant nothing. Healthcare is read from
    what the model already says (a healthcare room class, a Hospital
    building, a primary function naming health care, or a building where
    rooms already have one), not from a new per-site switch, so there is
    nothing to set.
  - **A blank room name falls back to the room number** (`name_fallback`
    in a mapping, written by the mapping builder), not to the load's key,
    which joins building, level and room.
  - **Not in this release: a loop supplied by another loop** (a campus
    chilled water loop feeding building loops, directly or across a heat
    exchanger), and a building filter that stops at the building's edge.
    That changes the model and gets its own design first.
- **2026-12-17, 0.43.0: campus (district) loops.**
  - **Brick's way, nothing invented.** A campus loop and a building's loop
    are both loops; they are joined by equipment on both (the heat
    exchanger, or the building's entry pumps or valve where the campus
    water runs straight through). Brick has no loop-feeds-loop link, so
    Plenum stores only that membership. A modeller with no way to say it
    had invented "connection" and "loop piping" equipment.
  - **Which loop supplies which is worked out, not stored**: the side with
    producing equipment (a chiller, a boiler, a heat pump, a plant), else
    the loop reaching more buildings; a tie says nothing. Nothing to keep
    in step when equipment moves; `connect_loops` notes when the reading
    is the other way from what was asked.
  - **The building filter stops at the building's edge.** Equipment in
    another building is shown (greyed) where the building's links reach
    it, and not walked past. Before, one building on a campus loop showed
    every plant and every building on it.
  - **A campus loop belongs to the site** and is published once with no
    building, from every building it reaches (deduplicated in the store),
    rather than copied per building or left out as "in no building".
  - Tested against a whole campus with several plants and buildings, not
    one building: the case the earlier design missed.
- **2026-12-17, 0.43.1: the send jumps to the earliest waiting sample.**
  - Found on a real install: 63 buildings of utility meters started at
    once, one gas meter with no samples in a building, and that building's
    other ten meters stuck five days behind in the store. How far a
    building is sent was the least of its points' marks, and a point with
    no mark fell back to the oldest sample in Postgres. A run walked the
    empty days from there a window at a time and did not remember how far
    it got, so with a few seconds per building it never arrived.
  - The run now asks each point's (topic, time) index for its first
    sample after its mark and starts the window there. No mark is moved
    over a stretch with nothing in it, so a sample that comes late still
    finds its point's mark behind it and is sent.

- **2026-12-17, 0.44.0: a setpoint names the sensor it is for.**
  - Found by running fault rules on a real building: a chilled water loop
    with remote differential pressure sensors 1A and 1B and a setpoint for
    each, all points of the loop. Brick has no relation from a setpoint to
    the sensor it is the target for, so the rule could only guess from the
    names. Analytics on the published model are the test of the model.
  - Plenum keeps ASHRAE 223's `hasSetpoint` (sensor to setpoint) in the
    relationship table, not a column on `point`: it is a link between two
    model things like any other, it goes to the 223 export as said, and a
    sensor can have several setpoints.
  - The store gets it on the setpoint's row (`setpoint_for_id`), because a
    setpoint is for one sensor: one nullable column, no new table.
  - The check asks only where a reader cannot pair on its own (more than
    one sensor of the setpoint's quantity on the owner). Asking for every
    setpoint would bury the few that matter under thousands of zone
    setpoints whose pair is plain.

- **2026-12-17, 0.44.2: synced points are judged apart from sampled ones.**
  - Seen on a real install: a building fed by a sync source showed
    "stopped" on Home while the source was sending as it should. Home
    called a building sampling only when a device's status came from its
    newest sample, and a sync source's status comes from its last contact.
  - A point Plenum reads itself and a point another system sends are two
    different things to watch. The first is late when its device stops.
    The second carries the other system's times, which may run days behind
    by design, so it is late only when the other system stops being in
    touch. Home now has a column for each, and a quiet source is its own
    line under Needs attention, not a failing device.
  - "Synced" means a connection of kind `sync`: a sync source and a
    Haystack source alike, as the point panel already counted them since
    0.30.8. Data quality needed nothing: a point with no fixed interval has
    no sample due, so it is never Missing.

- **2026-12-18, 0.45.0: feedback from a second campus modelling.**
  - A building in front of a name, only where a list mixes buildings: the
    building's code (its first spatial identifier, as publish takes it),
    else its name. It is a display field (`display_name`) beside the stored
    name, never a rename: tools are still given `name`, as `Building/Name`
    when it repeats. Inside one building the prefix would be noise.
  - Design facts: Plenum ships no starter list. Sites name and unit their
    design values differently, and a list would be one site's habits. A
    site defines its own (`define_attribute`); `remove_attribute_def`
    takes one away and keeps the values given (they show as facts with no
    definition), so a mistake in a definition costs no data. Plenum's own
    facts cannot be removed.
  - Asset identity: Plenum is not asset tracking software. The asset tag is
    made by the site's maintenance or asset system and recorded here (the
    `asset_tag` fact and/or an alias) so the two join. Plenum never makes
    one up.
  - Links in facts: a value is a link when it is a whole `http://` or
    `https://` address, nothing else; no new datatype. Opened in a new tab
    with `noopener noreferrer`.
  - Nearest classes: words of the term matched against class labels,
    ranked by how many words hit and then the shortest label (the parent
    the words name), then close spellings. No class is ever picked for the
    person.
  - A loop's sources on a diagram: its producers and the joints of the
    loops that supply it. Nothing is stored for it.
  - A stated loop direction is a row of its own (`loop_supply`), written
    only when a person states it and deleted with "worked out", so
    "stated" and "worked out" never blur. Both ways is one row with
    `both_ways`, read as two supply pairs. A stated pair wins over what is
    worked out for those two loops only. Publish gives both ways a row each
    way, each naming the other, with `supply_stated` and
    `supply_both_ways`; where a loop has several suppliers the first by
    name is on its row, as before. The Brick and 223 exports do not carry
    the direction: Brick has no loop-to-loop relation, and the 223 export
    lists the joint on both loops as it did.
  - Equipment out of service: columns on `equipment` (status, day,
    who, note) and the edit log (`set_service`) for its history, rather
    than a table of periods; Activity already reads the edit log. Parts
    follow by default (hasPart, a plant's `rec:includes`), because a
    decommissioned air handler's fans are decommissioned too.
  - What stops: polled points leave the node's device configs, the
    Haystack reader's rounds and virtual point runs. The device (the
    connection) is not disabled: a controller may serve other equipment.
    Pushed sources (sync, MQTT) cannot be told to stop, so what they send
    still lands in Postgres and is not sent to the store from the day it
    went out; what was sent before stays.
  - What it leaves: data quality stops looking at its points and its
    findings leave the to-do list (the All list keeps them); the device
    status view and Home do not count its points. Completeness checks are
    all spatial today, so nothing there changes.
  - Mechanical hides it unless "Show out of service" is on, greyed with the
    day; a selected equipment stays shown.
  - The store gets `in_service` and `service_changed_at` (the day at UTC
    midnight) on `equipment` and `meter`, and the same about its equipment
    on each `point` row, so analytics leave it out from then. DESIGN_VERSION
    and AREA_VERSION are not moved: the columns are added, nothing is
    renamed.
  - Exports stay valid: an equipment out of service is still exported to
    Brick and 223, and the status is not expressed there (neither has a
    term for it that a reader would act on).
  - Out of service is not an "unverified" value. Whether a model was
    checked in the field is a different question; folding it into service
    status would hide equipment that runs.
  - Repeatable installs: a `constraints.txt` of every library at the
    version the release was tested with, used with `pip install -c`, not
    exact pins in `pyproject.toml`. Pins there would refuse a security fix
    in a library until Plenum released again; a constraints file is used by
    the runbook, the image and CI and can be left out or refreshed. It is
    attached to the release beside the wheels (and is at the tag), since an
    operator installs a wheel and has no clone. It is made from a fresh
    venv with every extra after the full suite passed, and checked to
    resolve on Python 3.11 and 3.12.
  - Upper bounds in `pyproject.toml` only where a new release could break
    Plenum without a pin catching it: `anthropic` below the next major (the
    agent's client; 2.x tested), `brickschema` and `pyshifty` below the next
    minor (before 1.0 a minor may break; they load, validate and export
    Brick and check 223). Other libraries are left open; the constraints
    file holds them.
  - `compose.yaml` names fixed Postgres and ClickHouse releases, a patch
    release of Postgres 17 and a long-term support ClickHouse, so a first
    look runs what was tried. CI's ClickHouse is the same release. The
    Plenum image line keeps `latest`, which is the newest Plenum release.
  - "No unit" means a number point with no unit: what `no_unit` already
    counted and Help already said. An on/off or a state point never has a
    unit, so listing it made the list barely shorter than the whole.
  - The short points list (`compact`) is a form of the same answer, not a
    new tool: the same filters, `total` and counts, each point cut to id,
    name, class (its curie, which `set_points` takes) and unit. The owner
    is left out on purpose; the agent asks the full list when it needs it.

- **2026-12-19, 0.45.1: a virtual point's formula is limited by its points.**
  - Seen on a real install: the virtual points job failed on every run, and
    no virtual point was worked out. A formula is kept written out with its
    points' full names (`[Owner: Point]`), and that text was not checked
    again; the 500 characters were checked on what was typed. Sums of ten
    submeters with long names were kept at 577 to 849 characters, and the
    calculation refused them.
  - What a virtual point may read is its 12 points. Long names are normal
    for meters and equipment, so the characters are not a limit a person
    should meet: a bound of 10,000 is kept only as a sanity check, and it
    is checked on the text as kept, so save and calculation agree. A data
    quality check's formula keeps 500: its points are named without their
    owner, at most three.
  - One point that cannot be worked out is that point's problem, said on
    it, not the run's: the others go on. The checks after the stream do
    not depend on the virtual points.

- **2026-12-19, 0.45.2: a virtual point says what a step does when an input
  has no reading.**
  - Seen on a real install: a total of hourly utility meters counted an
    hour of one meter twice when its next hour had not arrived. Carrying an
    input's latest value for three steps is right for a level and wrong for
    a quantity used in an interval.
  - A setting on the point, not a rule from its unit or its name: `carry`
    (as before) or `gap` (a value only when every input has a reading of its
    own inside the step). A new point is set by its class, `gap` at or under
    Brick's Energy Sensor or Usage Sensor, the same classes data quality
    already treats as running totals; a person can choose either.
  - Every existing point keeps `carry`, and `carry` is left out of the setup
    hash, so an upgrade changes no value and holds no point. Changing it
    holds the point and works its whole history out again, as a new formula
    does.
  - Inputs read more or less often than the step are a note, not a refusal:
    a person may want only the last reading of each step.
  - A history copy now marks the virtual points that read its points over
    each month it added to. A revised value for a time already sent is not
    sent by the stream at all; that is a gap in the stream, not in virtual
    points, and is left for its own change.

- **2026-12-19, 0.45.2: Diagnostics judges synced points as Home does.**
  - Seen on a real install: Diagnostics warned that the store was three days
    behind for buildings whose points all come from a utility sync source,
    while Postgres was fresh and the send worked. Their data arrives a day or
    two late by nature.
  - The store's freshness figures come from the points Plenum reads itself:
    a device a node polls, or an MQTT source it listens to (live, with the
    device's times). A sync source's or a Haystack source's points are judged
    by when the source was last in touch, as Home has done since 0.44.2, in a
    block of their own with no warning line: a source that stops already
    fails on Home and Data integration.

- **2026-12-19, 0.45.2: Diagnostics lists only the nodes that read devices.**
  - A sync, MQTT or Haystack source (and Plenum's own broker, which is an MQTT
    source) is held as a row of `acquisition_node` of kind `sync`. Diagnostics
    listed every row as a node, so each showed as one that had never reported
    and told the person to upgrade packages it does not have. System,
    Machines and the count of nodes now take kind `volttron` only, as the
    nodes list (`ops.acquisition.nodes`, the `nodes` tool) does.

- **2026-12-19, 0.45.2: the data quality run reads the model once.**
  - Seen on a real install: the checks took 2.2 s with three buildings
    streaming and 54 s with 66, most of them utility sites of a few synced
    points: about 0.8 s a building whatever its size. Measured on a test
    database of 60 two-point buildings beside a model of 5,000 more points:
    each building read the whole model's setups (`publish_points.load`), and
    the rules, the look-back and the longest custom check, again.
  - Those are read once a run (`quality._Shared`) and handed to each
    building. What is checked and found is the same; a person's edit made
    during a run is seen by the next run instead of the next building.
  - `plenum publish stream` went on to the virtual points and the checks only
    when every building's send worked, so one building whose send failed
    kept the checks from every other building, and nothing recorded that
    they had not run. Now one failed building is that building's; only a
    send that sent nothing stops what follows.
  - A run that finds another at work still records nothing: it did nothing,
    and the run at work records itself.

- **2026-12-19, 0.45.3: point checks live on Data integration; a zone's
  setpoint is held at the zone.**
  - The owner looked for "Point class vs. name" and "Setpoints and their
    sensors" where points are worked on, not on the Ontology check. They
    are now two sections under **Needs attention** above the Points table,
    not a new page or tab: the Points tab is where a point's class is set
    already. The Ontology check keeps a line each with the count and a link
    (`?tab=points&attention=…&building=`).
  - Setpoints are linked a row at a time (a picker of the candidates, the
    suggestion chosen, **Link**), ticked rows together, or every suggested
    one; the links made are listed with **Unlink**. Listing them needed a
    read of its own: `setpoint_links`.
  - Seen on a real install: zone setpoints were offered the box's discharge
    air sensor. Words could not tell them apart: with "occupied" and
    "heating" dropped as modifiers, an Occupied Heating Temperature
    Setpoint shares only "temperature" with both sensors, so they tied.
    The rule is now by Brick class: a setpoint under the occupied or
    unoccupied heating or cooling temperature setpoints, the occupied or
    unoccupied air temperature setpoints or the zone air temperature
    setpoints (and not under a discharge or supply air one) is never
    offered a sensor under Discharge or Supply Air Temperature Sensor. When
    its owner has exactly one Zone Air Temperature Sensor, or has none and
    the spaces it feeds (a zone and its rooms) have exactly one, that is
    the suggestion. One on a space is listed even alone, because it is
    another owner's point and a reader would not pair them; the owner's
    own single zone sensor with nothing else left is clear and not listed,
    as 0.44.0 decided for a pair that is plain.
  - An assistant's answers were a whole row a pair: about 100 KB for 218
    pairs. `setpoints_to_link` and `link_setpoints` now answer with counts
    and what it takes to act (ids, names, the suggested sensor's id; the
    first 20 pairs) unless `detail=true`. The web page and the command
    line's `--json` keep the whole rows.

- **2026-12-19, 0.45.3: the checks stay in the send's timer job, inside a
  time the send leaves them.**
  - Seen on a real install after the checks had been stopped for 22 hours:
    the first run took one building's 22 hours as one window and held one
    transaction for over 30 minutes, writing its findings one insert at a
    time. The send, the virtual points and the checks are one oneshot
    process on a five-minute timer, so no send could start, and the store
    fell 35 minutes behind.
  - Kept: one timer job. A second timer for the checks would let the send
    run while they work, but it is a second unit to install on every host,
    and two jobs reading what the other just wrote. Bounding the checks
    does the same with nothing to install.
  - Each run of the checks is bounded: a window's findings are written in
    one statement for the new and one for the changed; a building behind
    is checked in pieces of six hours, each committed with its
    `checked_through`; the run's time is looked at between pieces, and no
    building is started once it is spent (those checked longest ago go
    first). One piece is the most a run can overrun by.
  - `plenum publish stream` gives the virtual points and the checks what is
    left of `--total-seconds` (270) after the send, each at most
    `--quality-seconds` and at least ten seconds, so a slow check costs the
    next send nothing. If that is ever not enough (a piece of six hours
    that itself takes minutes), the next step is a separate timer for the
    checks; not built.
  - A run that ended on its time worked: it is recorded, with "more to do"
    and how many buildings are left, and Diagnostics reads it as *worked,
    more to do*, not as checks that stopped.
  - Pieces of six hours, not smaller: each piece reads the 25 hours before
    it again for the longest check (a day's flatline), so an hour a piece
    would read the store 26 times over. The first 30-day look-back takes
    about two and a half times the reading it took a day at a time; it is
    done once a building.

- **2026-12-19, 0.45.3: Bind and Unbind are buttons as well as a drag.**
  - The owner found no way to unbind a point: the small **Remove** on a
    bound point's line was not read as that. Binding was only by dragging,
    which is hard on a long list and impossible without a mouse.
  - Two buttons above the middle of the Bind tab, the owner's design:
    **Unbind** when a bound point is selected on the left (Bind is off
    then); **Bind** when an owner is selected on the left and unbound points
    are picked on the right (Unbind is off then). A button that is off says
    on hover what to select. Bind opens the same naming dialog as a drop:
    no new way to bind, only a new way to start one.
  - **Remove** is **Unbind** wherever it took a point off, and the Points
    table gained it on each row. The tab keeps the name Bind, as asked.
    Dragging stays.

- **2026-12-19, 0.45.4: Needs attention is a list of sentences; a point can
  rightly have no unit.**
  - The owner on 0.45.3: the titles were new terms. Following the Clean tab,
    there are no titles to learn: a line says what is wrong and asks the
    fix, the suggestion chosen, and the kind is a filter in plain words
    (Wrong type, Setpoint not matched, No unit). Link is called match on
    the page only; ops, routes, CLI and MCP names stay, so no client
    breaks.
  - One read a building (`needs_attention`) instead of three, each of which
    listed every point again.
  - Undo uses existing operations only, so the edit log tells the story:
    the class set back and the name restored, the point moved back and the
    part it made removed, matches unmade together (`unlink_setpoints`), the
    device's unit given back, an answer taken back.
  - A unit is suggested only from what the model already carries, never
    from a name: the commonest unit of the same class on owners of the same
    class (two or more, three quarters agreeing), else of the same Brick
    quantity (three or more). Brick's plain Dimensionless quantity is not
    evidence: Brick puts contact sensors and energy usage sensors under it.
  - "Has no unit" is a boolean on the point, not a reserved unit. A unit is
    a label from the units list with a QUDT identity, and is published and
    hashed: a "none" unit would be sent to the store as if it were one and
    would hold every point it was given. The boolean is read only by
    Plenum's own lists. Giving the point a unit clears it.
  - By class: Brick says nothing direct about "no unit". The rule kept is
    the narrowest the ontology supports: the class carries Brick's Count
    tag, or its quantity is one Brick defines under Dimensionless with no
    unit it may be given (Occupancy Count). In Brick 1.5 that is Occupancy
    Count Sensor, On Off Cycle Count Sensor and Power Cycle Count Sensor
    (and an equipment class). Brick has no request classes; a request is
    answered on the point, or by an owner's class added with no_unit.
    Where Brick is silent Plenum asks.
  - "Leave it" is a small table (`point_check_left`), only for Wrong type:
    the check has no notion of dismissing, and a setpoint is either
    matched or not.

- **2026-12-21, 0.46.0: Ask, an agent for the store; the Docker first look
  has the store.**
  - The owner: "the Plenum agent is for Plenum, Ask is for the store". Ask
    is a second mode of the same agent loop and model connection
    (`AskAgent`), with its own short instructions and two tools,
    `list_store_tables` and `query_store`. It is not given the MCP server,
    and its tool runner refuses any other name: the allowlist is enforced
    where tools run, not only in what is offered.
  - The list of tables is read from the store (`system.tables`,
    `system.columns`, with the comments Plenum writes), so a table added
    later is listed by itself; Plenum's design is the fallback when the
    account may not read them. "Not for reading" in a table's description
    is the signal to leave it out: it is what the working tables already
    say, and it needs no second list. The first answer gives column names
    and types only, and the model asks for the columns of named tables:
    the whole list with every column's description is over 40,000
    characters, twice what a model is shown of one result.
  - Reading is held twice, because the store account Plenum uses can
    write. The store's `readonly = 1` (not the `2` Plenum's own reads use,
    under which a query may change its own settings) with the limits in
    the same request: tested on ClickHouse 26.8, the limits apply and a
    `SETTINGS` clause or `SET` that changes one is refused. And a check of
    the text, because read-only mode still runs `KILL QUERY`, reads of
    `system` and of other databases, and `cluster()`: one statement
    beginning SELECT, WITH or DESCRIBE, no other database by name, no
    function that reaches outside the store or into a table by name. A
    per-query account or grants were not used: Plenum has one store login
    and making accounts would need rights it is not given.
  - `system` is refused to the model too. The list tool is the one way to
    the store's catalogue, and it is limited to Plenum's database.
  - Rows: 1,000 to the page, what fits in 20,000 characters to the model,
    with a note of how many it was not shown. ClickHouse stops returning
    at a whole block, so one more row than the limit is asked for and the
    rest are dropped: that is how "there were more" is known.
  - Every signed-in user, viewers included (it reads only). Conversations
    in memory, per person, an hour idle, at most 200; none saved, by
    decision. The agent panel's took the same rules: before, any id
    continued any conversation and nothing was ever dropped.
  - Activity keeps each question and each query, written by `ops/ask.py`
    as rows of a table that does not exist (`tbl = 'ask'`), not by a
    trigger: asking changes no table, and a migration for a log of
    questions was not wanted. What came back is never kept.
  - Docker: the owner decided the plain `docker compose up` starts the
    store and the made-up values. The ClickHouse service lost its profile;
    `docker compose up postgres plenum` is the lighter start (Compose
    starts only the services named and what they depend on, and Plenum
    does not depend on the store). `--profile analytics` names no service
    now and is accepted silently, so older instructions still work.

- **2026-12-21, 0.46.0 (same release): `plenum upgrade`; Brick worked out
  again with no file; names with two spaces in a formula; learned checks
  by time of day.**
  - `plenum upgrade` (the owner asked for one command). It does the
    runbook's steps, in its order, from `ops/upgrade.py`, which imports
    nothing else of Plenum so that an older install's interpreter can run
    it. A dry run unless `--commit`, as `restore`, `brick-upgrade` and
    `publish changed` are: an upgrade is a step on the host, not a load a
    person types to write. The release is read from GitHub's releases API
    of the repository in the package's metadata, with the standard
    library (it honours HTTPS_PROXY); no dependency was added. GitHub
    publishes each asset's sha256 (`digest`), so that is checked;
    `--from FOLDER` checks names and the version inside each wheel, and
    passes the folder to pip as `--find-links`. The extras whose libraries
    are all installed are named again, so they move to the tested
    versions; `dev` never.
  - `plenum migrate` runs as a new process of the new code (the running
    interpreter, `-c "from plenum.cli import main"`), never in the
    process that imported the old modules.
  - Restarts use `sudo -n` (or none as root): the command must never wait
    for a password. What it may not do is "by hand", with the command,
    and the exit code is 2. A node venv that another user owns is the
    same. The node's driver is not restarted by it: that stops sampling
    and has the BACnet proxy step (8.3), and the node packages change
    rarely; a note says when to. Service names are the runbook's and can
    be changed (`--service`, `--node-service`, environment variables).
  - Going back is refused unless `--force`: migrations only go forward.
    In a container it refuses and gives `docker compose pull && docker
    compose up -d`. An editable install (a clone) is refused.
  - No MCP tool and no web route: an upgrade replaces the code that would
    be serving the call, and is an action of the host's operator, in a
    shell, with the host's rights.
  - It cannot be tested end to end before a release exists that has it.
    What was run: its tests with a fake release and a fake runner; its
    dry run against the repository's latest release (0.45.4); and a real
    upgrade of a throwaway venv from the 0.45.3 wheel to 0.45.4 (migration
    0090 applied by the new code), restart skipped, driven by this
    release's module.
  - Brick worked out again with no file. The loaded release file was
    already kept, compressed, with its sha256 (`brick_release`, 0.11.7);
    the classes alone are not enough, since quantities and count tags are
    triples of the release. So no migration: `plenum brick-load` with no
    file re-derives from the kept copy, and `plenum migrate` does it when
    `brick.load.DERIVED` (the Plenum version that last changed what is
    derived; now 0.45.4) differs from the stamp kept in `setting`
    (`brick_derived`), written by every load. A database with no stamp is
    worked out once. Where no copy is kept, the packaged copy is used only
    if it is the same version and has every class of that version that
    was loaded (else loading it would drop the published release's own
    subclass edges); then Brick's release file of that version from
    github.com, checked the same way and kept. A failure there never fails
    the migration: it is said, with what to do. `plenum brick-load` with
    no file used to load the packaged copy and drop the kept file; that is
    `--packaged` now.
  - Names in `[..]`. The formula parser folds the spaces inside brackets,
    so a name with two in a row never matched. Names are now compared
    folded (and without case) wherever a `[..]` is resolved: virtual
    points (`_find`, `_owners_called`, how an owner is written), templates
    and written checks. And changing only `missing` keeps the formula and
    its inputs by id, as stored: a setting must not depend on names being
    found again.
  - Learned checks, `least`: measured from the nearest edge of the band a
    finding shows (`greatest(lo - m, m - hi)`), for `unusual`, `pattern`
    and `shift`; the owner reads the band, and a reading 0.09 outside it
    was flagged with least 2.
  - `unusual` by time of day: compared with the same hour and the hour
    either side over the same two weeks, widened to three either side
    when those are fewer than 15; still 72 hours in all before a point is
    looked at. It stays one query per check and building: the hours of a
    day are picked from the same array of hourly medians. A point that
    warms every morning is no longer flagged for it; a reading normal for
    the day and not for the hour now is (as `pattern` already did by the
    week).
- **2026-12-21, 0.46.1: Point check is a page of its own; the Ontology
  check is the Model check.** The owner's call, reversing 0.45.3's "no new
  page". Needs attention (wrong type, setpoint not matched, no unit) leaves
  Data integration's Points tab for **Point check**, in the Point data
  section of the menu, below Trends.
  - Where: Point data, not Model. Claude suggested Model (the findings are
    about how a point is described) and that next to Data quality it would
    be mixed up with it. The owner kept Point data: modelling alone never
    meets these; they come up once points are integrated, and Data quality
    is about bad samples coming in, a different thing.
  - No description line on either page, at his word: build it, look, and
    add clarity only if people need it.
  - "Model check" matches its section of the menu. The help topic stays
    `ontology` so an assistant that asks for it still gets it; the new
    topic is `pointcheck`. Old addresses redirect (`/ontology-check`,
    `/integration?tab=points&attention=…`).
  - The Model check no longer keeps the two count lines with links (0.45.3
    to 0.46.0): nothing about points is on it now.
  - No migration, no new operation; the list, its request, the MCP tools
    and CLI are unchanged.
- **2026-12-22, 0.47.0: alerts any organization can set up, and devices
  that go quiet.** Asked for by the owner after setting up alerts on a real
  install and after a BACnet outage nobody was told of.
  - **The page asks how the organization sends email** and shows only that
    way's boxes. The owner's words on the old form: it has to be separated
    and built better. Mail server, Microsoft 365, webhook; a further way is
    a row in a list.
  - **Microsoft 365 is named**, against the rule that the core stays
    vendor-neutral, at the owner's word: it is where many organizations'
    mail is, and the owner asked that it fit any organization, not one.
    It is one of several ways and nothing depends on it. Why it was needed:
    the host could not reach the mail server on any port, while other
    servers could; HTTPS was open. No library: two HTTPS posts.
  - **One way of email at a time; a webhook may be on beside it,** so an
    install that had both keeps both.
  - **Failures are translated.** "Timed out" had to be explained by a
    person; the page now says what it means and what to try.
  - **Quiet devices are judged as groups** (one node, one building, one
    protocol; half or more, at least three). A warning per device would
    fire daily on a real campus, and Device health has them. The building
    must still have something sending, or the freshness warning says it.
  - **After a node takes new settings** each device that sent in the hour
    before must send again. No new table: `config_applied_at` and
    `point_stream.sent_through` are enough.
  - **The cause of the outage.** `plenum-node-sync` ran `pkill` on the
    BACnet proxy after `vctl start`, to be rid of one left from before
    (0.18.1). protocol-proxy 2.0.0rc3 keeps a proxy it has started in
    `peers` and starts none while it is there, dead or not. Reproduced
    with the package: killed after it has registered, `get_proxy` returns
    the dead one for good; killed before, it times out, is dropped and is
    started again, which is why it mostly went well. The kill is now
    between the stop and the start.

- **"Data foundation" is the name of the store Plenum publishes to
  (2026-12-22).** It was called the analytics store. The owner's point:
  the published database is what an install is there to build, and the
  database Plenum keeps for itself only serves Plenum. So the app, the
  docs, the help and what an assistant reads now say data foundation, with
  ClickHouse named beside it where a person sets it up. Wording only:
  the credential and source kind are still stored as `analytics-store`,
  the Docker profile is still `analytics`, and tools and commands keep
  "store" in their names. Earlier entries here and in the changelog are
  left as written.

- **0.48.0: the MCP server says truly what its tools do, and cuts long
  lists (2026-12-22).** From a review of the server against the current
  MCP revision (2026-07-28), asked for by the owner:
  - **Three labels, not two.** Every writing tool said it was not
    destructive and was safe to repeat. A client decides by these whether
    to ask the person. Tools that take something away, or replace it
    whole, are `REMOVE` (destructive); the rest of the writes are `WRITE`;
    no write claims to be idempotent, since some add a row each call. A
    test holds each tool's label to the words in its name, so a new
    `remove_` tool cannot go in unlabelled.
  - **Paging is done in the MCP front** (`_page`), not in `ops`: the
    screens and the shell read whole lists and page for themselves, and it
    is the assistant that pays by the byte. `past_data` leaves the month
    lists out unless asked, which is where its size was.
  - **Who asked is the token's user everywhere.** The tools passed
    `by="agent"` and each operation was left to swap in the person; the
    ones that did not (past data, Learn on a sync source) stored "agent".
    The front now passes the person itself (`_who`).
  - **No new table for timing.** A tool call is added to `page_time` as
    `MCP <tool>`, so Diagnostics shows a slow tool with the slow routes.
  - **The tool list: a light address, not shorter descriptions.** The
    list was 255 KB. The first plan was to cut each description to a
    sentence and move the rest to help. Set aside: a client with tool
    search searches those descriptions and does better with them whole,
    and a client without it would still be sent some 150 KB. What such a
    client needs is not to be sent the list at all. The agent docked in
    the web app already works that way past a provider's limit
    (`find_tool`, `use_tool`), so `/mcp/lite` gives any client the same:
    three tools, about 5 KB, over the full server's own tools and guard.
    `read_tool` is apart from `use_tool` so that a client may let reads
    run and ask before the rest; `use_tool` is marked destructive, since
    it can reach a tool that is. Only the lossless cut was made to the
    whole list (argument titles, 15 KB).
  - **Not done:** a read-only address (`read_tool` covers the need), a
    typed result schema per tool, and OAuth sign-in (access tokens fit an
    install on the owner's own host).

- **0.48.1: a building's devices are published (2026-12-23).** Asked for by
  the owner: which devices a building has and which areas each serves is
  worth having in the data foundation for troubleshooting, whatever watches
  the network.
  - **What is there, not whether it answers.** Plenum builds the list;
    testing communication is another system's work. So no status, no last
    seen, and nothing that would make a building read as changed by itself.
  - **Part of the points area, not an area of its own.** A device is placed
    by its points, and a fifth thing to publish per building is a cost to
    the person for nothing gained. No migration.
  - **The building is worked out and says how** (`building_from`). A device
    not used yet is a gap worth seeing, so it is listed when its device path
    places it, and left out when nothing does.
  - **`device_serves` holds spaces, not equipment downstream.** The pairs of
    equipment are in `serves`, and a second copy would be a second place to
    look. It climbs from a part to its whole, since a drive's points are on
    the fan and the rooms are linked to the air handler.
  - **Device names are not in `lookup`.** Many are named as the equipment
    they control, and a name typed for the equipment would then match two
    things.

- **0.48.2: Diagnostics watches VOLTTRON itself (2026-12-24).** Asked for by
  the owner: VOLTTRON is the part of Plenum it did not write, and nothing
  said how it was performing. Two signs matter for whether it can be relied
  on: polls that slip as a node fills up, and restarts or stalls that keep
  coming back.
  - **From outside, not over the message bus.** Processes from `/proc`,
    skipped polls from the driver's log, readings from Postgres. Asking the
    driver over the bus would add load to what is being watched and go
    silent when it is stuck. The cost is relying on the words of a log line;
    the page says when the driver is a version not checked.
  - **Readings alone were not enough.** The driver repeats a device's last
    values with the current time for three intervals, so readings that come
    on time do not show that a poll was made.
  - **A device silent for an hour does not count against a node.** Dead
    controllers are Device health's; this figure is about VOLTTRON.
  - **Plenum's own restarts are counted apart**, or every new point bound
    would read as trouble.
  - **Not done:** watching the VOLTTRON project's releases and issues. That
    is not something an install measures.

- **0.49.0: standard design facts for equipment (2026-12-24).** Asked for by
  the owner, looking ahead to design and simulation tools (an energy model,
  a system model, a model-template library) reading a Plenum: such a tool
  needs a chiller's design capacity or a pump's design flow under one name
  wherever it runs. This reverses 0.45.0, which shipped no list and left
  each site to define its own.
  - **A fixed set per type, empty until filled.** About fifty facts, on the
    classes they belong to. A site still adds its own for anything not
    listed. Nothing is made up: a field nobody filled publishes no row.
  - **Named by what the standards have.** Brick names four (cooling
    capacity, rated power, voltage and current input), kept as each key's
    property. ASHRAE 223 names none: it says a design value as a property
    with a quantity kind and an aspect, so each key records both (`Nominal`
    for a design value, `Rated` for a nameplate one, with `Maximum` or
    `Minimum`), and the 223 export writes them that way. The key ends the
    property's IRI, so a reader finds it in every model.
  - **The unit is part of the fact, and a site is not held to one system.**
    Each fact has a unit it is in when none is given. A value may be
    recorded in another unit of the same kind and the unit stays with the
    value; a unit of another kind is refused. Plenum does not convert: the
    published row has the value, its unit, and through the unit list its
    QUDT unit, which is what a reader converts from. A column holding every
    value in one unit system was left for when a reader asks.
  - **`not_for`.** Brick makes a coil a heat exchanger and a boiler a water
    heater, so a fact of the class above would show on the class below
    where it means nothing. A definition can now leave classes out.
  - **Not done:** the connectors to the tools themselves; the Brick export
    of these facts (it still writes area and height only); performance
    curves, control sequences, and the geometry and envelope an energy
    model needs, none of which Plenum holds.

- **0.49.1: running totals, generation meters, and a loop's site (2026-12-26).** Asked for by
  the owner: an energy point can be a meter's dial or the amount used in each
  interval, both have the same Brick class, and a reader of the data
  foundation could not tell which to subtract and which to sum.
  - **The mark only, no conversion.** Plenum models what a point is, and
    readers do the math. The samples stay as they were read, so nothing is
    lost to a choice of interval, and one mark serves every reader.
  - **A default by class and source.** A number point of an energy or usage
    class that Plenum reads from a device is a running total: that is what a
    meter's register is. What another system sends is as often an amount
    already worked out for an interval, and what a formula gives can be
    either. A point of any other class is not a running total.
  - **Unknown is blank, not false.** An energy or usage point that no device
    of ours sends, and that nobody has marked, is published as null. False
    would tell a reader to sum a meter's dial. The column's description says
    to check before doing math. Data quality does not check such a point as
    a counter.
  - **A nullable override.** `point.totalized` is empty until someone answers.
    Empty follows the rule, so a point whose class is corrected gets the
    right default, and a person's answer is told apart from the rule's.
  - **How it is described, not what its number means.** The mark is not in
    the setup hash: it changes no sample, so it holds none.
  - **One answer for the checks too.** Data quality's counter check took its
    points from the class alone; it now takes them from the mark. A rule can
    still turn the check off for a group. A rule that turns it on does not
    overrule a point marked as not a running total.
  - **Generation is a mark on the meter.** A meter measures something the
    site uses, the default, or something it produces, such as solar. Meters
    are used one way, so it is one yes or no and not a direction per
    reading. It is a column on `equipment` (`generation`), next to
    `metered_only`: Brick has no property for it.
  - **Generation changes no total.** Whether production adds to a building's
    use or comes off what was bought depends on where the meter sits. The
    person's building meter already says it: for example a virtual meter
    that adds what is bought and what is produced.
  - **A loop names its site.** A campus loop has no building, so nothing on
    its row said where it was. Every loop now has the site's id, code and
    name, as a building has. `loop_member` is left as it is: it joins to
    `loop`.
  - **Not done:** working out usage per interval, guessing the mark from a
    point's samples, and leaving generation out of a total or adding it in.

- **0.49.2: an icon for each page in the side panel (2027-01-01).** Asked for
  by the maintainer, after a picture of the panel with and without them.
  - **The name stays beside the icon.** Sixteen pages, several with close
    names (Data sources, Data integration, Data quality; Model check, Point
    check): no icon says which is which by itself. The icon helps the eye
    find a page it already knows.
  - **One line style, one colour.** Grey icons, the current page's in the
    accent colour with its name, as the Help button's is drawn.
  - **One column.** The pages under a title were set in from it (0.40.1).
    With icons that made a ragged column, so every page starts at the same
    place; the titles and the lines between groups still say what belongs
    together.
  - **No new library.** The icons are sixteen more from the set the Spatial
    tree already uses, named one by one so only those are in the script
    (about 3 kB more, 1 kB compressed).
  - **Not done:** a panel that folds down to icons alone, and icons in the
    narrow window's dropdown.
