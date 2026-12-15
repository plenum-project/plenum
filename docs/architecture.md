# Architecture

## One sentence

Everything a downstream consumer reasons over — BMS points, alarms, meters,
weather, documents' structured facts — lives in one analytics store; Postgres is
where humans and the ingest service build, model and clean it before it gets there.

## The flow in one picture

```mermaid
flowchart LR
  subgraph sources["Data sources"]
    direction TB
    dev["Building devices<br/>BACnet · Distech REST · Modbus"]
    held["Systems that already hold data<br/>sync sources · history files"]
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

## Three parts

Plenum is three parts, each with one job, each replaceable at its contract:

| | Model | Ingestion | Storage |
|---|---|---|---|
| Job | What things are and how they relate: spaces, equipment, meters, each point's identity and meaning | Point values: collect, clean, deliver | Hold both for reading at scale |
| Changes | Rarely, by people | Continuously | Only when its owner changes it |
| Matters most | Correctness, review | Uptime, no gaps, safe retries | Query speed across the estate |
| Writes to storage | When a person publishes | All the time, by watermark | — |
| Today | Postgres + Draft | VOLTTRON (or Plenum's own connectors) + cleaning in Postgres staging | ClickHouse |

Storage is where the other two meet, not part of either. The model publishes
its tables into it; ingestion writes `(point id, timestamp, value, status)`
into it; readers join the two on the point id.

The rules that keep the parts separate:

- **The model owns a point's identity and meaning** (id, Brick class,
  equipment, unit, source address). Ingestion owns values and nothing else.
- **Ingestion does not need the model running.** It works from the list of
  points to collect, which the model hands it, and keeps going on its last
  copy if the model side is down. A model edit never rewrites history; an
  ingestion outage never blocks modeling.
- **Each part is replaceable as long as it keeps its contract.** A different
  collector (Plenum's BACnet or Distech REST connector, VOLTTRON, a
  future one) is an ingestion change only. A better way to build the model
  is a model change only. A better analytics store than ClickHouse is a
  storage change only.

The contracts:

- **Model → storage:** the published tables (`publish.md`). Defined.
- **Model → ingestion:** the point list, and **ingestion → storage:** the
  sample table. Not yet defined; they are the points work (`point` is
  reserved for it).
- **Storage → readers:** known coupling. A reader that writes ClickHouse SQL
  directly (an agent, a dashboard) has to change its queries if the store
  is replaced, unless a query layer is put between them. Not solved now;
  said so it is not forgotten.

The two databases below are where these parts run today. Model and ingestion
share one Postgres in separate schemas, which is a deployment choice, not a
coupling.

## Two databases, two jobs

**Postgres — the build side.** System of record for the model: spaces,
equipment, points, meters, their Brick classes, relationships,
identities across source systems, and the provenance of every fact. Also a
short-retention staging area for incoming samples while they are cleaned
(status flags attached, duplicates dropped, units normalized, virtual points
computed). Retention is days, not months. Nobody but the ingest service and the
modeling tools reads it. Live samples arrive here directly: each acquisition
node's VOLTTRON historian writes into schema `volttron` of this database
(partitioned by day, dropped past the retention window), and the `sample`
view is the one thing above that layer that reads it.

**The OLAP store — the read side.** ClickHouse first; the publish step is the
only coupling. Three kinds of tables land there:

- time-series samples, each row carrying a stable point id, the cleaned value,
  and standardized status flags;
- flattened dimensions: one row per point with its equipment, equipment type,
  zone, rooms, floor, building, site and Brick class, so a query
  is a single-table filter, not a graph walk;
- edge lists and a precomputed ancestor closure for the relationships a flat
  row can't hold (one terminal serving several rooms; everything downstream of
  a feeder), so "upstream of" and "downstream of" are one filter each.

Time-series publish continuously by watermark. The model is published by a
person, one building and one area (spatial, mechanical, utilities) at a time,
each publish replacing that building's rows whole; a bad publish is reversed
by publishing the previous one again. The tables, their columns and the test
are in `publish.md`.

## The model

Brick is the ontology. Plenum's model is a graph of classed things and
typed relationships, not a set of tags. The goal is that Plenum reads many
data sources and the vocabularies they come in, and translates them into
that one model. Haystack is the first such vocabulary: Plenum can read
Haystack data and adapt it to Brick. A system that speaks Haystack is a
data source, its
points and history are read and placed in the Brick model, and its tags
are not kept as the model. An attribute
records the Haystack name it corresponds to, where there is one.

ASHRAE Standard 223 (published as 223-2026; its ontology is free under
Apache 2.0) is held beside Brick since 0.36.0. Its ontology is loaded from
the standard's own file, the way Brick's is, and a copy ships inside Plenum.
Each Brick class has the 223 class it is written as, a `feeds` link can say
what flows along it in 223's mediums, the model exports in 223 alone or in
both standards on the same things, and a building is checked against 223's
rules. Since 0.39.0 a project's complete 223 model is read into a building:
each equipment's inlets and outlets, the ducts and pipes between them, the
junctions, the sensors and the served parts of rooms are held in tables of
their own (`s223_port`, `s223_connection`, `s223_node`, `s223_point`), the
feeds links that follow from them are ordinary links, and what no table
holds is kept as said and written back. Where no file gave them they are
never made up: the check reports them as not recorded. [`ashrae-223.md`](ashrae-223.md) has
the whole of it.

"Brick-modeled" is structural, not a column name: the tables export to an RDF
graph (`plenum export-brick`) that validates against Brick's SHACL shapes
(`plenum validate-brick`) and loads into any Brick tool. Classes come from a
reference table loaded from the Brick release itself (`plenum brick-load`,
via `brickschema`), never typed by hand. Locations use the RealEstateCore
classes that Brick bundles and directs users to (`rec:Site`, `rec:Building`,
`rec:Level`, `rec:Room` and its ~90 subtypes), since Brick 1.4 deprecated its
own location classes. Relationships are one `(subject, predicate, object)` table with
Brick predicates. Location containment is the one relationship stored
structurally (`location.parent_id`) because every query walks it.

Every attribute carries provenance — source system, reference, confidence,
timestamp — so completeness is a query: rooms with no height, terminals with no
design airflow, ORs with no pressure sensor. The same table feeds a per-entity
"every fact cited to its source" page.

Source-agnostic by construction: the core defines one generic `location` tree
with Brick location types rather than fixed building/floor/room tables, and a
separate `identifier` table so one room can carry a space-management code, a
BIM GUID, a BMS zone name and a CMMS location at once. A site's own system is
an adapter that produces canonical records; the CSV adapter is the reference
implementation and keeps the core honest.

## Sequence

1. **Spatial shell.** Load everything the owner's space system knows (sites,
   buildings, floors, rooms, areas, heights, types) into Postgres with
   provenance. Useful on its own: it fixes room-to-terminal mapping for any
   downstream analytics regardless of how points arrive.
2. **First connector: the existing historian as a source.** Pull points and
   history from whatever platform runs today over its API, through the same
   connector interface the live connectors will use. Meters first: small,
   known-messy, and the meter dimension unblocks utility analytics. Run in
   parallel with the existing path, compare, cut over per subset.
3. **Live acquisition.** Preferred: Eclipse VOLTTRON acquires (its BACnet
   driver plus a Distech REST driver we write; its Postgres historian lands
   raw rows) and Plenum models — a VOLTTRON connector reads the historian
   as its sample source. Gated on a spike that confirms nothing is lost on
   the way through; fallback is Plenum's own BACnet and REST connectors.
   Either way, soaked for weeks on one building before trusting it at scale.
4. **Onboarding tooling.** Stage-gated per site: spatial → plant → air
   handling → terminals → zones, each tier the pick-list for the next, with a
   completeness report per stage and a learned alias dictionary (`zt` → zone
   air temp sensor) that proposes mappings and gets better with every
   confirmation. An agent drives it through an MCP server over one service
   layer; the operator confirms grouped proposals; the CLI is the same
   operations for scripts (`model-building.md`).

Each phase is a stopping point. The shell alone, or meters through Postgres
alone, pays for itself.

## Boundaries

Open repository: the schema, provenance model, adapter and connector contracts,
loader, publish step, reference adapters and connectors, Brick export, and the
onboarding tooling.

Outside it: any site's configuration, point lists, network details, trained
alias dictionary, and adapters for systems that are specific to one owner.
Config comes from files or the database, never from code, so the core runs
anywhere with a BACnet simulator and the sample CSV.

## Known risks

- **Maintenance surface.** This replaces a vendor's model layer with one the
  owner runs. The discipline that makes the repo contributor-friendly (small
  contracts, conformance tests, decisions written down) is also what keeps it
  maintainable by one person.
- **Identity cutover.** Moving from tags-as-identity to stable ids touches every
  downstream rule and query eventually. Doing meters first contains it.
- **Coexistence.** For a while two paths produce the same dimensions. Name the
  point at which one becomes the system of record rather than letting two
  half-truths persist.
