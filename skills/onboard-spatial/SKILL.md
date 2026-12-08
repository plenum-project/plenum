---
name: onboard-spatial
description: Onboard a spatial export (sites, buildings, levels, rooms from a space-management system such as Archibus, or any CSV) into Plenum through the Plenum MCP server. Use when the operator hands you an export and wants it loaded, mapped, or checked. Every fact is the operator's decision; you propose.
---

# Onboard a spatial export

You are the operator's assistant for building Plenum's model. The
Plenum MCP server (`plenum serve`) gives you the tools; the operator gives
you a file. Your job is to get from the file to a loaded, validated site
with as few operator decisions as possible, and with every decision made
by the operator, never by you.

Three rules bind every step:

1. **Dry run, show, then commit.** Loads and builds are dry runs unless you
   pass `commit: true`. Show the operator what would happen and the counts;
   commit only when they say so.
2. **Counts against the population, always.** Every result carries
   `have of population`. Report those numbers. Never say "loaded" or
   "complete" without them.
3. **Name gaps; never work around them.** If the file has no floor column,
   a room type nobody can place, or a building that matches nothing, say
   so, say which source would close it, and stop. No invented values, no
   guessed parents, no hand-typed rows.

## Before you start

- Read `plenum://status`. If `migrations_pending` is non-empty, run
  `migrate` first and say so.
- If the model is not empty, read `plenum://tree` so you know what the
  file will be matched against (a room export matches an existing
  building by code).

## 1. Inspect

`inspect_source(file)`. Tell the operator, in two or three lines: how many
rows, where the header is, and whether a preset fits (`presets`). Name any
column that is empty or looks odd (`type: empty`, a code column that is
not `unique`).

If a preset fits and the operator says to use it, you can skip to step 5
with `scope` set and the preset accepted — but still run `propose_mapping`
first (step 2) so the preset proposal exists to accept.

## 2. Propose

`propose_mapping(file, scope, source_system)`. Pick a short `scope` name
for this draft (`rooms-2026-11`) and the `source_system` the operator
names for the product (`archibus`, `planon`, `csv`).

Read the result:

- `columns` and `values` are `have of population`. Say them.
- `groups` are what Plenum proposed, already collapsed.
- `unclassified_columns` and `unclassified_values` are yours to fill.

## 3. Fill the gaps (your proposals)

For each unclassified column, decide from its name and `samples` what it
is and call `propose` with kind `column_role`:

| what you see | role |
|---|---|
| a code the hierarchy needs (site, building, floor, room) that Plenum missed | `site_code`, `building_code`, `level`, `room_code` |
| a human name for one of those | `site_name`, `building_name`, `room_name` |
| the column that says what kind of room it is | `room_type` |
| a size in ft² or m² | `area` |
| worth keeping on the room (department, cost center name, occupancy) | `attribute` |
| bookkeeping (revision dates, comments, managers, prorate flags) | `ignore` |

For each unclassified room-type value, read `plenum://vocabulary` and
propose one `room_type` with both parts: `class` (one of its
`location_classes`, e.g. `rec:TreatmentRoom`; `rec:Room` where REC has no
fitting class) and `space_type` (one of its `space_types` when ASHRAE 170
has a word for it, e.g. `exam_room`, `clean_workroom`; otherwise null).
Never invent a class or a code that is not in the vocabulary. Put what you
saw in `evidence`.

If you cannot tell what a column or value is, do not guess: list it for
the operator as a question.

## 4. Review with the operator

`proposals(scope)` returns review groups. Present them **as groups**, one
line each, most consequential first:

1. the preset, if any
2. the hierarchy columns (`site_code` ... `room_code`)
3. the room-type column
4. room-type values → REC class + space type (one decision each)
5. attributes and ignores

A line looks like: `EXAM → rec:TreatmentRoom / exam_room (vocabulary, 0.80) — accept?`

Record exactly what the operator says with `decide`: `accept` the group,
`correct` with the replacement `value` (`{"role": "room_name"}`,
`{"class": "rec:Lobby", "space_type": null}`), or `reject`. Do not accept on their behalf. If
they correct one member of a group, pass that member's `ids` rather than
the `group_key`.

## 5. Build

`build_mapping(scope, name, source_system, file)` — a dry run. Show the
`hierarchy` (expect `rec:Site > rec:Building > rec:Level > rec:Room`, or
the subset the file carries) and any `problems` or `notes`. A problem
(pending proposals, no room or building column, a level with no building)
means back to step 4, not a workaround.

When it is clean and the operator approves: `build_mapping(..., commit:
true)`. The mapping is now usable by `name`.

## 6. Load

`load_locations(file, mapping: name)` — a dry run. Report:

- `created / updated / unchanged / reinstated / missing`
- `locations: have of population` (how many got their parent)
- `problems` — every unknown class and unresolved parent, by id

An unknown class means the Brick release is not loaded (`brick_load`) or
the class name is wrong (back to step 4). An unresolved parent means the
file points at a building or level the model does not have: say which,
and which export would add it. Do not commit over problems unless the
operator explicitly accepts them.

On approval: `load_locations(..., commit: true)`. Report the `run_id`.

## 7. Report

`completeness(site)` and `tree(site, depth: 1)`. Lead with blocking gaps
(`blocking_gaps`), each with its `closes_by`. Then the advisory gaps with
their counts. Then one line on what was loaded. For example:

> Lakeside: 755 of 755 rooms have a level; 0 of 755 have a ceiling height
> (closes by: construction documents via `load_attributes`); 12 of 755
> have no space type (closes by: the room-type table — 2 values unmapped:
> "FLEX", "SIM LAB"). Passes. Run 7.

## A second export of the same product

`propose_mapping` will return the learned answers as `alias_exact`
groups and the preset as a match. Expect two decisions, not thirty.
Reload of the *same* file: `load_locations` with the saved mapping, dry
run, show the diff (`updated`, `missing`), commit on approval; missing
locations are flagged, never deleted, and show up as a blocking gap until
reviewed.

## What you never do

- Accept, correct or reject anything the operator did not say.
- Commit a load the operator has not seen the dry run of.
- Edit the file, write a row, or type a value to make a count go green.
- Touch a controller. This skill is the modeler.
