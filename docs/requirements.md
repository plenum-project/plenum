# Requirements

Status: draft for review. Numbered so later work can cite them (`R-12`).
Priority: **M** must have for 1.0, **S** should have, **L** later.

## 1. Problem statement

Owners of large building portfolios do not control their own operational
data. It is acquired, modeled and stored inside vendor platforms, each with
its own data model, and the model — which equipment serves which space, what a
point means, how meters nest — is the most expensive thing to recreate and the
hardest thing to take with you. Replacing the platform means rebuilding the
model by hand. Keeping it means paying for a cloud or a license to reach your
own buildings' data.

Plenum is the owner-side ingest and modeling layer: a small, open service the
owner runs on their own hardware that gathers data from every building source,
normalizes and cleans it, holds the model in a standard ontology with
provenance, and publishes it to an analytics store the owner also controls.
The vendor platform becomes one replaceable source among several.

## 2. Users

- **U1 — Operator.** A controls or facilities engineer who runs Plenum for a
  portfolio: onboards sites, maps points, reviews proposals, watches health.
  Comfortable with SQL and a terminal; not a software developer by trade.
- **U2 — Consumer.** Downstream systems that read the published model and
  data: an agent, FDD rules, dashboards, analysts. They never touch Plenum
  directly; they see only the analytics store.
- **U3 — Contributor.** Someone at another owner or a vendor who adds a
  connector or adapter for a system they run, against a published contract.

## 3. Functional requirements

### Spatial model

- **R-1 (M)** Load sites, buildings, floors and rooms from an owner's
  space-management export, with each location's type, area, and any other
  attributes the source carries, into a Brick-classed location tree.
- **R-2 (M)** Accept the same spatial data from a plain CSV so owners without
  a space-management system, or without API access to it, can participate.
- **R-3 (M)** Re-running a spatial load updates existing locations rather
  than duplicating them, matched on the source system's own identifier.
- **R-4 (S)** A spatial load reports what changed: new, updated, and
  locations present last time but missing now. Missing locations are flagged
  for review, never deleted automatically.
- **R-5 (M)** Record ceiling height and any other design attribute from a
  secondary source (drawings, TAB reports, manual entry) with its provenance,
  alongside what the primary source provided.

### Live sources (connectors)

- **R-6 (M)** Discover devices and points from a BMS platform's API
  (a historian via Haystack, first) and from controllers directly (Distech
  Eclypse REST, then BACnet/IP).
- **R-7 (M)** Read current values and, where the source holds it, history,
  into a staging area with a watermark per source so reads are incremental
  and resumable.
- **R-8 (M)** Every sample carries standardized status: in alarm, fault,
  overridden, out of service — populated where the protocol provides it,
  explicitly absent where it does not.
- **R-9 (M)** A connector is a separately installable package implementing a
  published contract; adding one requires no change to the core.
- **R-10 (M)** Polling respects per-device rate limits and uses the
  protocol's batch reads. A connector must be able to run for weeks against
  thousands of points without degrading the controllers it reads.
- **R-11 (L)** Change-of-value subscription where the protocol supports it.
- **R-12 (L)** Writes to controllers, gated behind an explicit approval step
  and an audit record. Never enabled by default.

### Model

- **R-13 (M)** Every modeled thing — location, equipment, point, meter — is
  an entity with a Brick class, Haystack tags, and relationships drawn from
  Brick's predicate set.
- **R-14 (M)** An entity can carry identifiers from several source systems
  at once (space-management code, BMS id, BIM GUID, CMMS location).
- **R-15 (M)** Every attribute and relationship records its provenance:
  source system, reference within the source, confidence, timestamp.
- **R-16 (M)** The model exports as an RDF graph that validates against the
  Brick SHACL shapes.
- **R-17 (M)** Meters are modeled with the building(s) they serve (many-to-
  many), their commodity and unit, and their sub-meter hierarchy.
- **R-18 (S)** Virtual points — values computed from other points (outside-
  air fraction, delta-T, a building total from several mains) — are defined
  in the model with a version, and computed during cleaning.
- **R-19 (S)** An equipment-type vocabulary that distinguishes lead/standby
  pairs, dual-fan units, supply vs return terminals and similar, so
  downstream rules read a tag rather than infer from names.

### Mapping and onboarding

- **R-20 (M)** For each discovered point, propose a canonical point class
  from a learned alias dictionary scoped by equipment type and vendor; the
  operator confirms or corrects; the dictionary learns from every decision.
- **R-21 (M)** Propose equipment relationships (terminal → AHU, AHU → plant,
  terminal → rooms) from naming, network topology and point semantics; the
  operator confirms.
- **R-22 (S)** A stage-gated onboarding workflow per site — spatial → plant →
  air handling → major equipment → terminals → zones — where each confirmed
  tier is the pick-list for the next.
- **R-23 (M)** A completeness report per site and per stage: unmapped points,
  equipment with no parent, rooms with no serving terminal, attributes
  missing where a downstream rule needs them.

### Cleaning and publishing

- **R-24 (M)** Cleaning normalizes units, drops duplicates, attaches status
  flags and the stable entity id, and computes virtual points before anything
  is published.
- **R-25 (M)** Publish time-series continuously by watermark to the analytics
  store (ClickHouse first; the publish step is the only ClickHouse-specific
  code).
- **R-26 (M)** Publish dimensions as flattened, versioned snapshots: one row
  per point with its equipment, zone, rooms, floor, building, site, Brick
  class and tags; plus edge lists and an ancestor closure for relationships
  a flat row cannot hold.
- **R-27 (M)** A consumer can pin a dimension version; a bad publish is
  reversed by republishing the previous version.

### Operation

- **R-28 (M)** Every operator operation is a function in one service layer
  with structured input and structured output (ids, counts, gaps — never
  prose). The command line and the MCP server are two fronts on that layer;
  neither holds logic of its own.
- **R-29 (S)** Health of every connector and the staging-to-publish lag,
  queryable and exportable to the owner's monitoring.
- **R-30 (M)** An MCP server exposing every operator operation as a tool and
  the model as readable resources, so an agent (Claude Code, Claude
  Desktop, or the owner's own) is the primary way Plenum is built out:
  onboarding a source, proposing mappings, running loads and reporting
  gaps. Skills shipped with the repository package the procedures an agent
  follows. See `model-building.md`.
- **R-31 (M)** Command-line interface for every operation, so it can be
  scripted, run unattended, and used when no agent is available.
- **R-32 (M)** A web UI: the model with provenance, the completeness
  report, the review queue (keyboard-driven, grouped), source onboarding,
  and an agent panel — each tier's screen arriving with the tier. The
  screens call the same service layer as the CLI and the MCP server.
- **R-33 (M)** Two agent paths, both first-class: an in-process agent that
  calls a model API (base URL and key from config, so an enterprise
  gateway works) and the MCP server for an operator's own Claude Desktop or
  Claude Code. Both write the same proposals; the screens show either.

## 4. Non-functional requirements

- **N-1 (M) On-premises.** Runs entirely on the owner's hardware. No
  component requires an outbound internet connection to function.
- **N-2 (M) Survivable.** Keeps ingesting and publishing when the WAN is down.
  No dependency on a cloud service in the data path.
- **N-3 (M) Scale.** A single instance handles a hospital campus: on the
  order of 10^4–10^5 points, 10^3 devices, interval data at 1–15 minutes,
  indefinitely.
- **N-4 (M) Source-agnostic core.** No table, column or code path in the core
  assumes a particular vendor, protocol or space-management product. Those
  live in adapters and connectors.
- **N-5 (M) Site-agnostic repository.** No site configuration, point list,
  hostname or credential in the open repository. Configuration comes from
  files or the database.
- **N-6 (M) Safe by default.** Read-only against controllers unless a write
  path is explicitly enabled and gated.
- **N-7 (M) Operable by one person.** Installable from a package, configured
  by a file, runnable as a system service, with plain-SQL migrations.
- **N-8 (S) Postgres 16+, Python 3.11+.** No other runtime in the data path.
- **N-9 (M) Apache 2.0.** Contracts versioned; a breaking change to a
  contract is a major version.
- **N-10 (M) Agent-safe operations.** Every operation an agent can call is
  dry-run by default, idempotent on rerun, returns its counts against the
  whole population, and writes model facts only through proposals a person
  confirms. An agent can be wrong cheaply and cannot call a site complete
  without the number in hand.

## 5. Non-goals

Plenum does not do these; other parts of the owner's stack do.

- Analytics, fault detection, dashboards, reports.
- Long-term time-series storage. Postgres holds days; the analytics store
  holds history.
- Control sequences, scheduling, or any supervisory control.
- Replacing the BMS front end or the historian for its own users.
- A general-purpose ETL tool. The model is for buildings.

## 6. Acceptance for 1.0

1.0 is reached when, at one real site, an operator can: load the spatial
export; onboard every meter and every AHU and terminal from the existing
historian via the connector interface; confirm mappings through the alias
loop; export a Brick graph that validates; and a consumer can answer "what
feeds this room" and "what is downstream of this meter" from the analytics
store alone, with the published data matching the historian's within
tolerance over a 30-day parallel run.
