"""Enrichment loads: add attributes to entities that already exist.

A space-management export rarely carries everything downstream analytics
need (ceiling height, say). Those facts come from secondary sources — a BIM
room schedule, a takeoff from construction drawings, a hand-typed sheet — and
each has its own provenance and confidence. An enrichment load matches rows
to existing entities by an identifier from a named source, records the new
attributes under the enrichment's own source, and optionally adds the
enrichment's identifier to the entity so it carries both. Nothing is created;
unmatched rows are reported.

Mapping (TOML):

    [source]
    system     = "drawings"       # source_system code for the new attributes
    kind       = "document"       # spatial | document | manual | other
    confidence = 0.8
    ref        = "{Document} p.{Page}"   # provenance per row; default is file:row
    skip_rows  = 0
    encoding   = "utf-8-sig"

    [match]
    source = "archibus"           # whose identifier to match on
    id     = "{Building}-{Level}-{Number}"

    [identifier]                  # optional: record this source's own id too
    id = "{Room GUID}"

    [attributes]
    height = { column = "Unbounded Height", unit = "ft", type = "number" }
    ceiling_type = "{Ceiling Finish}"

The same load runs from rows held in memory (`EnrichmentLoad.from_rows`): a
list of {column: value} and the mapping as a dict with the sections above.
That is how a client over MCP loads a table it was given in a conversation,
with no file on the host.
"""

from __future__ import annotations

import csv
import json
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.adapters.mapped_csv import _attributes, _render


@dataclass
class EnrichResult:
    run_id: int | None = None
    matched: int = 0
    attributes: int = 0
    identifiers_added: int = 0
    unmatched: list[str] = field(default_factory=list)


SYSTEM_CODE = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
KINDS = ("spatial", "document", "manual", "other")
MAX_ROWS = 5000


class EnrichmentLoad:
    def __init__(self, csv_path: str | Path, mapping_path: str | Path):
        self.csv_path = Path(csv_path)
        self.name = self.csv_path.name  # what the load run and each row are filed under
        self.given: list[dict[str, str]] | None = None
        with Path(mapping_path).open("rb") as fh:
            m = tomllib.load(fh)
        self._read(m, str(mapping_path))

    @classmethod
    def from_rows(
        cls, rows: list[dict[str, Any]], mapping: dict[str, Any], name: str = "rows"
    ) -> EnrichmentLoad:
        """A load from rows in memory and the mapping as a dict. Checked harder
        than a file an operator placed on the host: this is what a client on
        the network sends."""
        if not isinstance(mapping, dict):
            raise ValueError("the mapping is {source, match, attributes}, as in a mapping file")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise ValueError("rows is a list of {column: value}")
        if not rows:
            raise ValueError("no rows")
        if len(rows) > MAX_ROWS:
            raise ValueError(f"{len(rows)} rows: at most {MAX_ROWS} in one load")
        for section in ("source", "match", "attributes"):
            if not isinstance(mapping.get(section), dict):
                raise ValueError(f"the mapping has no {section}")
        system = mapping["source"].get("system")
        if not isinstance(system, str) or not SYSTEM_CODE.fullmatch(system):
            raise ValueError(
                "source.system names where the values come from: lower-case letters, digits, "
                "- or _, at most 40 (e.g. 'owner-real-estate')"
            )
        if mapping["source"].get("kind", "document") not in KINDS:
            raise ValueError(f"source.kind is one of {', '.join(KINDS)}")
        for key in ("source", "id"):
            if not isinstance(mapping["match"].get(key), str) or not mapping["match"][key]:
                raise ValueError(f"match.{key} is missing")
        load = cls.__new__(cls)
        load.csv_path = Path(name)
        load.name = name
        load.given = [
            {str(k).strip(): "" if v is None else str(v) for k, v in row.items()} for row in rows
        ]
        load._read(mapping, "the mapping")
        return load

    def _read(self, m: dict[str, Any], where: str) -> None:
        src = m.get("source", {})
        self.source_system = src["system"]
        self.kind = src.get("kind", "document")
        self.confidence = float(src.get("confidence", 1.0))
        self.skip_rows = int(src.get("skip_rows", 0))
        self.encoding = src.get("encoding", "utf-8-sig")
        self.ref_template = src.get("ref")
        self.match_source = m["match"]["source"]
        self.match_id = m["match"]["id"]
        self.own_id = m.get("identifier", {}).get("id")
        self.attribute_specs = m.get("attributes", {})
        if not self.attribute_specs:
            raise ValueError(f"{where}: no [attributes]")

    def rows(self):
        if self.given is not None:
            for n, row in enumerate(self.given, start=1):
                if any(v.strip() for v in row.values()):
                    yield n, row
            return
        with self.csv_path.open(newline="", encoding=self.encoding) as fh:
            for _ in range(self.skip_rows):
                next(fh)
            reader = csv.DictReader(fh)
            headers = [h.strip() for h in (reader.fieldnames or [])]
            for n, raw in enumerate(reader, start=self.skip_rows + 2):
                row = {h: (v or "") for h, v in zip(headers, raw.values(), strict=False)}
                if any(v.strip() for v in row.values()):
                    yield n, row


def load_attributes(conn: psycopg.Connection, load: EnrichmentLoad) -> EnrichResult:
    """Run one enrichment load inside the caller's transaction (no commit here)."""
    result = EnrichResult()
    with conn.cursor() as cur:
        cur.execute(
            "insert into source_system (code, label, kind) values (%s, %s, %s) "
            "on conflict (code) do nothing",
            (load.source_system, load.source_system, load.kind),
        )
        cur.execute(
            "insert into load_run (source_system, source_ref) values (%s, %s) returning id",
            (load.source_system, load.name),
        )
        run_id = result.run_id = cur.fetchone()[0]

        for n, row in load.rows():
            key = _render(load.match_id, row)
            if not key:
                continue
            cur.execute(
                "select entity_id from identifier where source_system = %s and external_id = %s",
                (load.match_source, key),
            )
            hit = cur.fetchone()
            if hit is None:
                result.unmatched.append(f"{load.name}:{n} {key}")
                continue
            entity_id = hit[0]
            result.matched += 1
            ref = (_render(load.ref_template, row) if load.ref_template else None) or (
                f"{load.name}:{n}"
            )

            for attr in _attributes(load.attribute_specs, row):
                cur.execute(
                    """
                    insert into attribute
                        (entity_id, key, value, unit, source_system, source_ref,
                         confidence, observed_at)
                    values (%s, %s, %s::jsonb, %s, %s, %s, %s, now())
                    on conflict (entity_id, key, source_system) do update set
                        value = excluded.value, unit = excluded.unit,
                        source_ref = excluded.source_ref, confidence = excluded.confidence,
                        observed_at = excluded.observed_at
                    """,
                    (
                        entity_id,
                        attr.key,
                        json.dumps(attr.value),
                        attr.unit,
                        load.source_system,
                        ref,
                        load.confidence,
                    ),
                )
                result.attributes += 1

            if load.own_id:
                own = _render(load.own_id, row)
                if own:
                    cur.execute(
                        """
                        insert into identifier
                            (entity_id, source_system, external_id, last_seen_run, last_seen_at)
                        values (%s, %s, %s, %s, now())
                        on conflict (entity_id, source_system) do update set
                            external_id = excluded.external_id,
                            last_seen_run = excluded.last_seen_run,
                            last_seen_at = excluded.last_seen_at, missing_since = null,
                            missing_run = null
                        """,
                        (entity_id, load.source_system, own, run_id),
                    )
                    result.identifiers_added += 1

        cur.execute(
            "update load_run set finished_at = now(), updated = %s where id = %s",
            (result.matched, run_id),
        )
    return result
