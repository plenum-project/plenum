# Operator workflow

Status: the design the operator surface was built from (2026-11-03). Most
of it is built; the screens it calls "Phase 5" came early and are the web
app. Where this and the Help pages (`src/plenum/help/`) differ, the Help
pages describe what is there. Covers R-20 to R-23, R-28, R-30, R-31. This
document says what the operator does, in what order, and what the database
has to hold for that to work. The operator surface is an agent driving the
MCP server (`model-building.md`, decided 2026-11-03); the CLI is the same
operations for scripts and for when no agent is available; screens are
Phase 5. Every workflow below is an operation available on all three.

## Who and what

The operator (U1 in `requirements.md`) is one person onboarding a portfolio
one site at a time, over weeks, interleaved with other work. The design
constraints that follow from that:

- **Resumable.** Every step leaves state in Postgres. Nothing lives only in
  a terminal session or a browser tab.
- **Decisions are cheap and reversible.** A wrong confirmation is undone by a
  later one; nothing is deleted, every decision is logged.
- **Volume is the enemy.** A hospital campus discovers 10^4–10^5 points. The
  queue has to collapse identical decisions so the operator makes hundreds,
  not tens of thousands.
- **Gaps are named, not worked around.** The completeness report counts
  against the whole population and says which source would close each gap.
  No workflow invents a value to make a report go green.

## Four surfaces, one sequence

```
  load / discover  ──►  discovery inbox  ──►  propose  ──►  review queue
        ▲                                                         │
        │                                                   confirmed facts
        │                                                         ▼
   completeness report  ◄──  stage gate  ◄──────────  model (entity, tag,
   (what is still missing)                              relationship ...)
```

1. **Stage-gated onboarding** is the frame: per site, a fixed sequence of
   tiers, each one's confirmed entities being the pick-list for the next.
2. **Discovery inbox** is where a source's raw findings wait before they are
   anything in the model.
3. **Review queue** is where proposals about those findings — class, tags,
   relationships, identity — get confirmed, corrected or rejected.
4. **Completeness report** is the gate between tiers and the standing
   answer to "what is still missing here."

### Stages

Per site, in order. The order is the dependency order of the Brick graph:
a child's proposal pick-list is its parent tier.

| stage | what gets confirmed | pick-list for |
|---|---|---|
| `spatial` | sites, buildings, levels, rooms, space types | everything |
| `meters` | meters, commodity/unit, building(s) served, sub-meter hierarchy | utility analytics |
| `plant` | chillers, boilers, pumps, cooling towers; plant → building | air handling |
| `air_handling` | AHUs, RTUs, exhaust fans; AHU → plant; AHU points | terminals |
| `terminals` | VAV/CAV boxes, FCUs, radiant; terminal → AHU; terminal points | zones |
| `zones` | terminal → room(s); HVAC zones; room-level points (pressure, humidity) | consumers |

`meters` is its own stage, ahead of `plant`, because it is Phase 2's first
connector and has no dependency on HVAC equipment. (R-22 lists
spatial → plant → ... without meters; this adds it.)

A stage has a status per site: `not_started`, `in_progress`, `passed`,
`reopened`. Passing is an explicit operator action (`plenum stage SITE --pass
STAGE`), allowed only when the stage's blocking completeness checks are
empty. Work on any stage can happen at any time — discovery runs for a whole
source, not a tier — but proposals for stage *N* only offer confirmed
entities from stage *N-1* as targets, so an unconfirmed AHU cannot be picked
as what feeds a terminal.

A passed stage is `reopened` automatically when a later load or discovery
run changes its population: a spatial reload that adds a building, a
discovery run that lists new equipment at a tier already passed. The report
names what changed; the operator re-passes after dealing with it.

### Discovery inbox

Every load and every discovery run is a `load_run` (0004). The spatial
adapters write entities directly because the mapping file already says what
each row is. Connectors do not: what `discover_devices()` and
`discover_points()` return lands in the **inbox** as `discovery_item` rows,
keyed by (source, kind, external id), with the raw payload kept as emitted.

An inbox item has a disposition:

- `new` — listed by the source, no decision yet.
- `adopted` — now an entity (or linked to an existing one); `entity_id` set
  and an `identifier` row written. Only adopted items have identifiers;
  the `identifier` table never holds things the operator has not accepted.
- `ignored` — operator said no, with a note (test points, a vendor's
  internal diagnostics, duplicate feeds). Stays ignored across runs unless
  the source changes the item materially (name, kind, unit), in which case
  it comes back as `new` with the change shown.
- `deferred` — real, but not this stage. Hidden from the queue until its
  stage is active.

Items the source stops listing get `missing_since`, exactly as identifiers
do. An adopted item that goes missing produces a `retire` proposal in the
queue (below); nothing is deleted.

Adoption usually happens through a proposal rather than by hand: the
proposal engine looks at `new` items, proposes what each is (class, tags,
identity with an existing entity), and accepting that proposal adopts the
item. `plenum adopt` / `plenum ignore` exist for the cases the engine has no
opinion on.

**Device vs equipment.** A discovered device is a controller. Sometimes it is
one piece of equipment (a VAV controller), sometimes it hosts points for
several (an AHU controller with the preheat, cooling and supply-fan loops),
sometimes it hosts points for equipment modeled from another device. How a
device is adopted is an open question (see the end); the inbox stores
devices and points either way.

### Proposals and the review queue

A proposal is one statement the engine thinks is true, with how it got
there and how sure it is. Kinds:

| kind | about | proposed value | typical method |
|---|---|---|---|
| `entity_class` | inbox device, or equipment entity | Brick class | naming, source tag, alias |
| `point_class` | inbox point, or point entity | Brick point class + Haystack tags | alias dictionary (exact → normalized → fuzzy) |
| `identity` | inbox item | link to existing entity | identifier match, name match checked against the source |
| `relationship` | entity | (predicate, object entity) | source refs, naming, network topology |
| `space_type` | location | ASHRAE 170 space type | mapping table, naming |
| `retire` | entity | mark retired | identifier or inbox item gone missing |

Statuses: `pending` → `accepted` / `corrected` (with the operator's value) /
`rejected`; `auto_applied` for proposals applied above the threshold without
a human; `superseded` when a later run proposes something else for the same
subject and kind.

**Acceptance writes the fact.** An accepted `point_class` sets
`entity.brick_class` and inserts `tag` rows; a `relationship` inserts the
`relationship` row; an `identity` adopts the inbox item. The fact's
`source_system` is the evidence source (the connector, or `alias` for the
dictionary), `confidence` is 1.0 once a human confirmed it (the configured
auto-apply confidence otherwise), `recorded_by` is the operator, and
`source_ref` is `proposal:<id>` so every fact traces to the decision that
made it. Rejection writes nothing to the model, only the decision.

**Collapsing the queue.** The queue is grouped, not listed. The unit of
review is a *group*: all pending proposals with the same kind, method,
evidence token and scope. "`zt` on 212 Distech VAV points → zone air
temperature sensor" is one card and one keystroke, with the 212 subjects
expandable. Correcting the group corrects all of them; the operator can
split out exceptions. Within a device, proposals are ordered so that one
decision informs the next (the same token on sibling points).

**Keys** (CLI now, screen later): accept, correct (opens a pick-list —
classes from the Brick table filtered by the subject's kind, or stage *N-1*
entities for a relationship), reject, skip, undo last, quit. A review
session is itself resumable: skipped items stay pending.

**Context shown per item.** The subject's device and equipment, its name as
the source has it, kind, unit, writability; sibling points on the same
device already confirmed; the evidence (which alias matched, which source
ref); and, once Phase 2 staging exists, the last few values, because "is
this a setpoint or a sensor" is often answered by looking at the number
(the live-value preview in the 10/31 UI decision).

**Auto-apply.** A proposal is applied without review when its method is
`alias_exact`, the matching alias has at least three confirmations and no
rejections in the same scope, and confidence ≥ 0.95 (defaults; config, not
code). Auto-applied facts carry confidence 0.95 and the proposal stays
visible under `auto_applied` so the operator can spot-check and reverse.
Everything else waits.

### The alias dictionary

What the proposal engine learns from. An alias is a normalized token seen in
point names, scoped by vendor and equipment class (either may be `any`),
mapped to a canonical Brick point class and tag set, with a count of
confirmations and rejections and a pointer to the decision that taught it.

- An accepted or corrected `point_class` proposal upserts the alias in its
  scope: confirmations += 1, or a new alias with the corrected value.
- A rejected one increments rejections, which lowers that alias's
  confidence and can take it out of auto-apply.
- Matching is in three passes, each with a lower base confidence: exact
  token, normalized token (case, separators, common vendor prefixes
  stripped — one versioned function), fuzzy (edit distance, bounded).
- Scope resolution: vendor+class alias beats vendor-only beats class-only
  beats global.

The dictionary is site-trained data and stays out of the repository
(`architecture.md`, Boundaries). `plenum aliases --export` / `--import`
move it as a file so another owner can start from one, which is the U3
story. The repository ships no alias seed; Haystack defs supply tag
vocabulary, not name abbreviations, so there is nothing standard to seed
from.

### Completeness report

R-23, and the gate between stages. A **check** is a named query pair —
population and gap — belonging to a stage, with a severity: `blocking`
(the stage cannot pass) or `advisory` (reported, does not block). The report
prints, per site and stage, `gap / population` for each check and a sample
of the entities in the gap, and for each check names the source that would
close it (a secondary load, a connector, a review decision), per the
grounded-data rule in CONTRIBUTING.

Initial checks:

| stage | check | severity |
|---|---|---|
| spatial | building with no site | blocking |
| spatial | room with no level | blocking |
| spatial | location missing from source, unresolved | blocking |
| spatial | room with no area | advisory |
| spatial | room with no ceiling height | advisory |
| spatial | `rec:Room` with no space type | advisory |
| meters | meter with no commodity or unit | blocking |
| meters | meter serving no building | blocking |
| meters | meter with no history point | blocking |
| meters | sub-meter with no parent (where a hierarchy is declared) | advisory |
| plant / air_handling / terminals | equipment with no Brick class | blocking |
| plant / air_handling / terminals | equipment with no points | advisory |
| plant / air_handling / terminals | point with no class (pending or no proposal) | blocking |
| air_handling | AHU with no plant relationship | advisory |
| terminals | terminal not fed by an AHU | blocking |
| terminals | terminal with no design airflow | advisory |
| zones | terminal serving no room | blocking |
| zones | room with no serving terminal | advisory |
| zones | operating room with no pressure sensor | advisory |
| any | inbox items `new` for this stage | blocking |

Checks live in code as a registry (code, stage, severity, population SQL,
gap SQL) so the report and the gate read one list. A per-site config file
may change a check's severity (an owner whose downstream rules need OR
pressure makes that one blocking); it may not add values. Downstream-rule
requirements beyond this list are added as checks, not as special cases.

Counts are always against the whole population, never the loaded side, and
the report leads with the blocking gaps.

## Tables

New tables, all in schema `plenum`, all forward-only migrations. Existing
tables they lean on: `entity`, `identifier`, `attribute`, `tag`,
`relationship`, `load_run`, `brick_class`, `space_type`, `source_system`.

```
site_stage
  site_id      uuid  → location          -- a rec:Site
  stage        text  check in (spatial, meters, plant, air_handling, terminals, zones)
  status       text  check in (not_started, in_progress, passed, reopened)
  entered_at   timestamptz
  passed_at    timestamptz
  passed_by    text
  reopened_by_run bigint → load_run       -- what changed the population
  note         text
  primary key (site_id, stage)

discovery_item
  id                 bigserial
  source_system      text → source_system   -- the connector
  kind               text  check in (device, point)
  external_id        text
  device_external_id text                   -- points only
  name               text
  payload            jsonb                  -- DiscoveredDevice / DiscoveredPoint as emitted
  payload_hash       text                   -- to detect material change on ignored items
  first_seen_run     bigint → load_run
  last_seen_run      bigint → load_run
  first_seen_at, last_seen_at, missing_since  timestamptz
  disposition        text  check in (new, adopted, ignored, deferred)
  entity_id          uuid → entity          -- when adopted
  stage              text                   -- which stage reviews it
  disposition_at     timestamptz
  disposition_by     text
  disposition_note   text
  unique (source_system, kind, external_id)

proposal
  id                 bigserial
  kind               text  check in (entity_class, point_class, identity, relationship, space_type, retire)
  discovery_item_id  bigint → discovery_item   -- one of these two is set
  subject_id         uuid → entity
  stage              text
  proposed           jsonb       -- {brick_class, tags} | {predicate, object_id} | {entity_id} | {space_type}
  method             text        -- alias_exact | alias_normalized | alias_fuzzy | source_ref | naming | topology | identifier_match | missing
  evidence           jsonb       -- token, alias id, source ref, name fragments: what the method saw
  group_key          text        -- (kind, method, token, scope) hash; the review unit
  confidence         real
  status             text  check in (pending, accepted, corrected, rejected, auto_applied, superseded)
  decided            jsonb       -- the operator's value when corrected
  decided_by         text
  decided_at         timestamptz
  note               text
  created_run        bigint → load_run
  created_at         timestamptz
  index (status, stage, group_key)
  partial unique (kind, coalesce(subject_id), coalesce(discovery_item_id)) where status = 'pending'

alias
  id                 bigserial
  vendor             text        -- null = any
  equipment_class    text → brick_class(iri)   -- null = any
  token              text        -- normalized form
  canonical          jsonb       -- {brick_class, tags}
  confirmations      integer
  rejections         integer
  learned_from       bigint → proposal
  last_confirmed_at  timestamptz
  unique (coalesce(vendor,''), coalesce(equipment_class,''), token)
```

Not tables:

- **Decision log.** The `proposal` row *is* the decision; no separate audit
  table. The fact it produced carries `source_ref = proposal:<id>`.
- **Completeness results.** Computed live from the model; checks are a code
  registry. `site_stage.passed_at` is the only stored outcome. A stored
  history of counts is an L.
- **Stage definition.** The stage list is a check constraint, not a table;
  changing it is a migration and a decision.

Changes to existing tables: `source_system` gets a row per installed
connector (written by the connector registry on first use) and a seed row
`alias` (kind `other`) for dictionary-sourced facts. `entity` may need a
`retired_at` for accepted `retire` proposals, so retired equipment leaves
the completeness population without being deleted.

## Operations (CLI names)

Every workflow above is one operation in the service layer (R-28), exposed
as a CLI command (R-31) and as an MCP tool of the same name (R-30). CLI
names below; names are proposals.

```
plenum stages SITE                       stage status per site
plenum stage SITE --pass STAGE           run blocking checks; pass if empty
plenum stage SITE --reopen STAGE

plenum discover CONNECTOR [--device ID]  run discovery into the inbox (a load_run)
plenum inbox [--source S] [--kind K] [--disposition D] [--stage ST]
plenum adopt ITEM --as CLASS | --link ENTITY
plenum ignore ITEM --note TEXT
plenum defer ITEM --stage ST

plenum propose SITE [--stage ST] [--kind K]   run the engine; pending proposals
plenum review SITE [--stage ST] [--kind K] [--min-confidence X]
                                         grouped, keyboard-driven queue
plenum review --batch FILE               accept a CSV of (proposal_id, decision, value)
plenum proposals [--status S] ...        list; the spot-check view for auto_applied

plenum completeness SITE [--stage ST] [--blocking]   (built; spatial checks)
plenum tree ROOT [--depth D]                         (built)

plenum aliases [--vendor V] [--class C]
plenum aliases --export FILE | --import FILE
```

The MCP server (R-30, Phase 1.5) exposes the same operations as tools. An
agent drives `discover`, `propose`, `completeness` and `stage` well, and
`review` at volume badly (10/31 decision), so the review queue is the one
hand-built screen that matters (Phase 5). Until then an agent reviews by
presenting groups and calling `decide` with what the operator says.

## What this does not design

Screen layout, the generated admin (model browser and CRUD over these
tables, Phase 5), the live-value preview's query (needs Phase 2 staging),
the proposal engine's matching code (Phase 3), and the conformance rules
for how a connector declares which status flags it can populate.

## Open questions

- **Device adoption.** Does a discovered device become an equipment entity,
  an attribute (`controller`) on the equipment its points are adopted into,
  or stay in the inbox as the parent of its points with no entity of its
  own? Brick has no good controller class; the second option keeps the
  model to equipment and points.
- **Group correction semantics.** When a group of 212 is corrected and the
  operator later splits out 3 exceptions, do the 3 re-enter as pending
  proposals or get corrected in place? Proposed: in place, with the group
  key changed, so the alias learns one rejection and one confirmation.
- **Who can pass a stage.** One operator today; `passed_by` is a text
  column. If a second person ever reviews, this becomes a role question.
- **`meters` as a stage** changes R-22's list. Accept here or amend R-22.
