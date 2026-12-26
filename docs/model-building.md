# Building the model

Status: the design the modeler was built from, decided 2026-11-03. It was
named Draft until 0.16.2; the screens are now named for what they build
(Spatial, Mechanical, Utilities). The service
layer, the command line, the MCP server, the agent and the screens exist;
this document has not been kept current in every detail. Covers R-28, R-30,
R-31, N-10.

The modeler is the part of Plenum an operator uses to turn source files
and discovered devices into a Brick-modeled site. In the platforms it
replaces this is a hand tool (a tree, a pick-list, a form per record). In
Plenum it is a set of operations an agent drives and a person confirms. The
agent is the primary surface; the CLI is the same operations for scripts
and for when no agent is available; screens come last and only where chat
is the wrong tool.

## Premise

Building out a model is classification and bookkeeping: what is this
column, what is this room type, which AHU does this terminal's name point
at, what is still missing. A language model does the classification well
and the bookkeeping is what Plenum's tables are for. The operator's job
shrinks to the decisions the sources cannot make for themselves, presented
in groups, confirmed once each. Everything else — sniffing a file, drafting
a mapping, running a dry run, reading the completeness report back — the
agent does, through tools that return structure, not prose.

The measure of the modeler is how few decisions a person makes to reach a
validated site, and whether every fact in that site traces to one of them.

## One service layer, three fronts

```
   agent (MCP tools + resources)     CLI (scripts, fallback)     screens (Phase 5)
                 │                            │                        │
                 └────────────────┬───────────┴────────────────────────┘
                                  ▼
                   service layer: one function per operation
                   structured in, structured out, population counts
                                  │
                                  ▼
                               Postgres
```

Nothing lives only in a front. A function in `plenum.ops` takes a typed
request and returns a typed result; the CLI prints it, the MCP tool returns
it as JSON, a screen renders it. Logic in a front is a bug.

## The operation contract (N-10)

Every operation an agent can call:

- **Is dry-run by default.** `load`, `adopt`, `decide`, `publish` take
  `commit: bool = false`. The agent sees the diff and the counts before
  anything is written and presents them; the operator says go.
- **Is idempotent.** Rerunning with the same input changes nothing and
  returns the same result. A load is matched on source identifiers; a
  proposal with the same (kind, subject, method, evidence) is superseded,
  not duplicated.
- **Returns its counts against the whole population.** Not `loaded 755
  rooms` but `rooms: 755 of 755 have a level; 0 of 755 have a height;
  3 unmatched rows`. A result without a population count is incomplete.
  This is the grounded-data rule (CONTRIBUTING) as an API property: the
  agent cannot report a site complete without the number in hand, because
  the number is the return value.
- **Writes model facts only through proposals.** An agent does not set a
  class, a tag, a relationship or an attribute. It creates proposals
  (`method = agent`, `source_system = agent:<model id>`, confidence below
  the auto-apply threshold) and the operator confirms them, grouped. The
  fact that results carries `source_ref = proposal:<id>` like any other.
  The one exception is a primary-source load, where the mapping — itself a
  confirmed proposal — says what each row is.
- **Returns ids the agent can refer back to.** A `load_run` id, proposal
  ids, group keys, entity ids. The agent's next call cites the last
  result; the operator's transcript is an audit trail.
- **Never touches a controller.** The modeler only models. Live reads and
  writes are connector operations with their own gates (N-6).

## Tools (v1: the spatial shell)

One MCP tool per operation, named as the CLI command. Inputs and outputs
are JSON; the schema is published with the server so an agent can read it.

| tool | does | returns |
|---|---|---|
| `inspect_source FILE` | sniff a file: delimiter, rows before the header, header, column types, sample values, distinct counts per column, product fingerprint if one matches | the sniff |
| `propose_mapping FILE SCOPE` | column roles, room types → REC class + ASHRAE 170 space type, and any preset that fits, each with method and confidence; what Plenum could not place is returned for the agent | proposal groups; `unclassified_columns`, `unclassified_values`; counts |
| `propose SCOPE KIND SUBJECT PROPOSED` | the agent's own proposal (`method = agent`, capped below auto-apply) | id, group key |
| `proposals SCOPE` | pending (or decided) proposals collapsed into review groups | groups |
| `build_mapping SCOPE [--name N] [--commit]` | the mapping TOML from the scope's decisions (an accepted preset wins); saved by name on commit | TOML, hierarchy, problems, notes |
| `preview_hierarchy FILE MAPPING` | the tree the file would produce, with counts per tier (today: `build_mapping` dry run gives the hierarchy, `load_locations` dry run the counts and unmatched parents) | counts and samples, nothing written |
| `decide accept\|correct\|reject GROUP [--value V]` | record the operator's decision on a proposal group; accepted and corrected values teach the alias table | ids decided, aliases learned |
| `load FILE MAPPING [--commit]` | the existing loader: new / updated / missing, matched on source ids; missing flagged not deleted | `load_run` id, diff counts, population counts, unmatched rows |
| `load_attributes FILE MAPPING [--commit]` | enrichment load, as today | same shape; over MCP also `rows` + `spec` (0.14.4), a dry run then its `plan` |
| `validate_brick` | SHACL against the Brick release | pass, or the violations |
| `brick_release` | the Brick in use: release file, who loaded it, what it replaced; classes the model uses that it deprecates; a release checked and not loaded | the release, and the pending one |
| `brick_upgrade FILE`, then `brick_upgrade --commit` | check a newer Brick release against the model without loading it, then load the one that was checked (admin) | what the release changes: new and resolved findings, approvals gone stale or reworded, classes deprecated |
| `brick_deviations`, `approve_brick_deviations`, `revoke_brick_deviation` | the findings a person approved as deviations from Brick | the list; or the deviation made or withdrawn (dry run unless commit) |
| `completeness SITE [--stage S] [--blocking]` | the report | `gap / population` per check, samples, the source that closes each gap |
| `tree SITE [--depth D] [--where ...]` | the location tree with provenance per attribute | the subtree |
| `mappings` | saved mappings and package presets | the list |
| `rename_location TARGET NAME [--commit]` | the display name only; the source identifier is frozen and a reload keeps the operator's name | before / after, the audit row |
| `move_location TARGET [PARENT] [--commit]` | reparent a location and its subtree; `parent = null` makes it a root. A reload keeps the placement | before / after, descendants moved |
| `create_location NAME [--class C] [--parent P] [--commit]` | a location no source has (a new site, a level with no export); origin `operator` | the new node |
| `remove_location TARGET [--commit]` | out of the tree, subtree included: a source-derived node is hidden and kept (the source cannot propose it back); an operator-created one is deleted | before / after, descendants hidden |
| `restore_location TARGET [--commit]` | a removed node back into the tree | before / after |
| `removed_locations` | what the operator removed, for restore | the list |
| `link_location TARGET SOURCE EXTERNAL_ID [--commit]` | this hand-made location is what SOURCE calls EXTERNAL_ID; that source's loads now land here | the identifier row |
| `unlink_location TARGET SOURCE [--commit]` | detach it | — |
| `set_attribute TARGET KEY VALUE [--unit U] [--commit]` | (a design fact takes its own unit, or with `--unit` another of the same kind; 0.49.0) a fact the operator knows, about a location or an equipment (`Building/Name` when the name is in more than one building; 0.17.9); standard keys are typed by `attribute_defs`; provenance `operator`, never overwritten by a reload; an empty value clears it | before / after |
| `define_attribute KEY LABEL --applies-to CLASS… [--datatype] [--unit] [--commit]` | add a key to the owner's standard set | the definition |
| `quick_load FILE [--under TARGET] [--source S] [--kind K] [--answers COL=ROLE[:KEY]…] [--commit]` | a file into one place in one step: propose, accept what Plenum is sure of (recorded as decisions by `load`), build the mapping, dry-run the load into the target; `kind` overrules what the file looks like; answers are the operator's word on columns and stand; commit writes | the statement, the column uses, doubts (guessed below the bar) and unplaced columns, the load |
| `load_locations … --under TARGET` | the same scoping on a plain load: rows go under the target, its own row is matched (linked if needed), rows for other locations at its level are left out | the load, with `under`, `linked`, `skipped_other` |
| `attribute_defs [CLASS]` | the keys a class is expected to have, with their Brick/REC property and Haystack tag; `brick:Equipment` is what every equipment takes (maker, model, serial number, asset tag, dates, `control_type`); a class of equipment adds its design facts (0.49.0, [`design-facts.md`](design-facts.md)), each with its unit, quantity kind and aspects | the list |
| `points [BUILDING] [--query Q] [--missing unit] [--compact]` (CLI `plenum points list`, REST `GET /api/points`) | every model point of a building, or of all: class, unit, owner, device, adjustment, whether it flows to the store. `missing='unit'` keeps the number points with no unit, the ones `no_unit` counts (0.45.0: on/off and state points, which never have a unit, are left out; 0.45.4: so are points someone said have none and counts whose class has none by nature, each row's `unitless` says which). Each row's `totalized` says whether it is a running total, and `totalized_from` whether that is its own mark or the default; null is undecided, an energy or usage point no device sends and nobody has marked (0.49.1). `compact=true` gives each point its id, name, class and unit only (0.45.0), so a list for giving units in bulk with `set_points` costs little to read | the points, `total`, `no_unit`, `held` |
| `site_facts` (CLI `plenum edit facts`) | every fact the site defined for itself (origin not Plenum's), by class: a design fact that is not among the standard ones (0.45.0; the standard ones are in [`design-facts.md`](design-facts.md)) | key, label, datatype, unit, classes, how many values |
| `remove_attribute_def KEY [--commit]` (CLI `plenum edit undefine`) | take away a fact the site defined by mistake; its values are kept as facts nobody defined; Plenum's own keys are refused | before (with how many values) |
| `brick_classes KIND [Q]` | Brick's classes of one kind matching the words; when none does (0.45.0), `message` says there is no such class and `suggestions` are the nearest (close names, or the parent the words name) | the classes, or the suggestions |
| `find_equipment [TEXT] [--class C] [--under B]` | equipment by name or class, a line each; where the hits are in several buildings each has `display_name` with its building in front (0.45.0) and `building_code` | the page of lines |
| `connect_loops LOOP SUPPLIED_BY VIA… [--direction supplied_by\|supplies\|both] [--commit]` (CLI `plenum mech connect-loops`) | join a building's loop to a campus loop across equipment put on both (0.43.0); which supplies which is worked out unless `direction` states it (0.45.0, stored) | the links added, and how the direction reads |
| `set_meter METER [generation=true\|false]` (CLI `plenum mech generation METER yes\|no`) | say whether a meter measures what the site produces, such as solar, or what it uses, the default (0.49.1). Published as `meter.is_generation`. It changes no building total | before / after |
| `set_loop_direction LOOP OTHER DIRECTION [--commit]` (CLI `plenum mech loop-direction`) | state which way the water goes between two joined loops: `supplied_by`, `supplies`, `both`, or `worked_out` to take the statement away (0.45.0). A stated direction wins over what is worked out, in Mechanical, its diagrams, the building's edge and the published `loop` table | before / after, in words |
| `set_service EQUIPMENT STATUS [--date D] [--note N] [--no-parts] [--commit]` (CLI `plenum mech service`) | take an equipment (or a meter) out of service, or put it back: `out_of_service` or `in_service`, from a day (today when not given) (0.45.0). Its parts follow unless told not to. Its points stop being read (node configs, Haystack, virtual points), what they send from that day is not sent to the data foundation, data quality and Home leave them out, Mechanical hides it unless asked, and the published `equipment`, `meter` and `point` tables say so with the day. The device itself is not disabled. History in the edit log | every equipment that changes, with its points; those already so |

`TARGET` is an id, a source external id or an exact name; an ambiguous
name is refused with the candidates. Edits are dry run unless committed,
like loads, and the agent path refuses the commit the same way: the agent
says what the edit would do, the operator commits from the screen or the
CLI (`plenum edit rename|move|create|remove|restore`).

When a later reload disagrees with an operator edit — the source renamed a
building the operator renamed, or moved one the operator moved — the load
keeps the operator's value and raises a proposal in the source's scope
(kinds `source_name`, `source_parent`, method `reload`), one per entity.
`decide accept` takes the source's value and hands the field back to the
source; `reject` keeps the operator's and stays quiet until the source
changes again; `correct` sets a third value, as the operator's.

Phases 2–4 add `discover`, `inbox`, `adopt`, `ignore`, `defer`,
`propose`, `review` (grouped listing; `decide` is the write), `stage`,
`aliases`, `publish` — the operations already named in
`operator-workflow.md` — on the same contract.

**Resources** (read-only, for looking before acting): the tree per site,
load runs and their diffs, the inbox, pending proposal groups, the
completeness report, saved mappings, the alias dictionary, the Brick class
table filtered by kind. An agent reads these to ground a proposal and to
answer "what is still missing" without a tool call.

## Skills

A skill is the procedure an agent follows for one job: which tools, in
what order, what to show the operator at each step, what counts as done.
It is the place the know-how lives that a wizard would hard-code and a
person would keep in their head. Skills ship in the repository under
`skills/<name>/SKILL.md`, are versioned with it, and are the contributor
surface for people who run a different source: a Planon or FM:Systems
preset comes with the skill that uses it.

First skills, in order:

1. **`onboard-spatial`** — from "here is an export" to a validated, loaded
   site with the completeness report. The flow in the next section.
2. **`enrich-from-documents`** — ceiling heights, design airflows and
   other secondary attributes from drawings, TAB reports or a document
   corpus: propose `load_attributes` rows with document and page as the
   reference and a lower confidence; the operator confirms.
3. **`reload-source`** — a changed export: rerun with the saved mapping,
   present the diff, reopen only the step that changed (a new column, a
   new room type).

Later: `onboard-meters`, `map-points` (the alias loop), `cut-over`.

## The spatial flow, as a conversation

What `onboard-spatial` does with an operator who has an Archibus-style
export and a fresh database. Each step is a tool call the agent makes and
a thing the operator sees; nothing is written until step 6.

1. **Inspect.** `inspect_source` on the file. The agent shows the header,
   a few rows, and says what it thinks the file is (a room export from a
   known product, or an unknown layout).
2. **Column roles.** `propose_mapping`. For each column: site code,
   building code or name, level, room id, room name, room type, area,
   ignore — by header vocabulary, value shape (levels look like `01`,
   `B1`; areas are numeric) and cardinality (a site column has a handful
   of values; room ids are unique). A matching preset short-circuits this
   to one confirmation. Presented as one group; the operator corrects the
   odd column.
3. **Hierarchy.** `preview_hierarchy`. "This file gives 1 site → 1
   building → 12 levels → 755 rooms; 2 placeholder rows excluded; the
   building matches an existing entity by code." If the file has no site
   column: constant, or an existing site to attach to.
4. **Vocabulary.** The distinct room-type values → REC class + space
   type, one proposal per value carrying both, proposed from the shipped
   crosswalk and anything the alias dictionary already knows, presented
   grouped by the pair: "OR → `rec:OperatingRoom` / `operating_room`" is
   one decision. Unmapped types fall to
   `rec:Room` with the space type open, which the completeness report will
   name.
5. **Dry run.** `load` without commit: new / updated / missing, rows that
   did not match, the population counts, the SHACL result on the would-be
   export.
6. **Load.** `load --commit`. The confirmed mapping is saved under a name;
   from here a reload is one call.
7. **Report.** `completeness` and `tree`. The agent reads the blocking
   gaps first and names the source that closes each one. It does not
   propose a workaround for a fact the source should hold; that is the
   rule in CONTRIBUTING and it binds the agent.

What this costs the operator on a first site: the column roles (one
group), the vocabulary (a few dozen groups), and two confirmations (dry
run, load). On a second site from the same product: two confirmations.

## What stays human

- Confirming any proposal that writes a fact.
- Passing a stage.
- The review queue at volume — ten thousand point-class proposals are a
  screen's job (Phase 5), not a transcript's; until the screen exists the
  agent presents groups and records decisions, which is workable at the
  spatial tier's volume and not at the point tier's.
- Anything that reaches a controller.

## Testing the agent surface

The synthetic examples under `examples/` are agent tasks, not just loader
fixtures. CI runs each: an agent, given the file and the `onboard-spatial`
skill, must reach a validated load through the MCP server; the test
asserts the end state (counts, SHACL pass, every fact's `source_ref`
resolving to a decision) and reports the number of operator decisions the
run needed. A change that raises that number is visible in the PR.

## Open questions

- **Transport.** stdio (the agent runs on the Plenum host, as Claude Code
  would) is enough for the pilot and is what `plenum serve` does;
  an agent elsewhere connects to the web app's `/mcp` with an access
  token (0.13.0). Found in
  step 2: MCP clients launch the server with a minimal environment, so the
  database URL goes in the client's `env` block or `--database-url`, never
  assumed from the shell. The server should not assume local files either —
  `inspect_source` may need to take content, not a path.
- **Which model the proposals are attributed to.** `agent:<model id>` is
  the proposal's `source_system`; whether to record the prompt or skill
  version alongside, for reproducing a proposal later.
- **Confidence for agent proposals.** Fixed below auto-apply (0.8?), or
  reported by the model and clamped. The alias dictionary learns either
  way.
- **Where presets live.** `examples/mappings/` today; a `presets/`
  directory keyed by product fingerprint once there is more than one.
