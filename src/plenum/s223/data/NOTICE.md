# Files in this folder

Plenum ships these so ASHRAE 223 works on a host with no route out. Each is
gzip of the file named, unchanged.

## 223.ttl.gz

The ASHRAE Standard 223 ontology. Copyright 2026 ASHRAE. Licensed under the
Apache License, Version 2.0 (the file says so: `dcterms:license`).

- Its own stamp: `git:master@6fdc11c60b930ccb042d775b66a9115547fd22a7`,
  dated 2026-10-06.
- Taken from `ontologies/223p.ttl` in
  https://github.com/open223/models.open223.info .
- sha256 of the Turtle: `08f80bd6e15052f28cdfd354bdf46ff96e5e1afdba36a4dbed5186fc1ea51c41`
- ASHRAE publishes the same commit at
  https://data.ashrae.org/standard223/223p.ttl . That download has the same
  number of lines and the same stamp, with statements written in another
  order, so its hash differs.

## qudt-units.ttl.gz, qudt-quantitykinds.ttl.gz, qudt-schema.ttl.gz

QUDT 3.4.0, which the 223 rules read. Licensed under CC BY 4.0
(https://creativecommons.org/licenses/by/4.0/). Attribution: QUDT.org.

From https://github.com/qudt/qudt-public-repo at tag `v3.4.0`:

| File here | File there | sha256 of the Turtle |
|---|---|---|
| `qudt-units.ttl.gz` | `src/main/rdf/vocab/unit/VOCAB_QUDT-UNITS-ALL.ttl` | `a43b7d36f6829ef0fbcd327ee768a07f1f286038dd60e1630d8cb6b6b29fe79b` |
| `qudt-quantitykinds.ttl.gz` | `src/main/rdf/vocab/quantitykinds/VOCAB_QUDT-QUANTITY-KINDS-ALL.ttl` | `389d6ada4841f77403d00068637d978add83e3a64c389697293e1a71500bcf54` |
| `qudt-schema.ttl.gz` | `src/main/rdf/schema/shacl/SCHEMA_QUDT_NoOWL.ttl` | `04f81cf7a1d78383e7be7656aba2a5c2b09c501edbd2da452bdb80592806a154` |

## demo-air-system.ttl.gz

The air system of the sample building of `plenum demo`, as an ASHRAE 223
model. Written for Plenum, about a building that does not exist. Part of
Plenum, Apache 2.0.

## brick-223.csv.gz

Plenum's own table of which ASHRAE 223 class a Brick class is written as.
Part of Plenum, Apache 2.0.
