"""Mapped CSV location adapter.

Most space-management exports are one row per room, with the building and
floor as columns, in the vendor's own column names. This adapter takes such a
file plus a mapping (TOML) that says how to turn each row into a hierarchy of
`LocationRecord`s. It is how an Archibus, Planon, FM:Systems or spreadsheet
export loads without reshaping the file by hand.

Mapping format (see examples/mappings/archibus-rooms.toml):

    [source]
    system   = "archibus"     # source_system code
    skip_rows = 2             # rows above the header (title lines, blanks)
    encoding = "utf-8-sig"
    exclude  = { "Site Code" = ["LOC REQ", "VARIES"] }   # skip placeholder rows
    ignore   = ["Old Room Number"]

    [[level]]                 # top to bottom; each row yields one record per level
    id    = "EXH"             # literal, or a template with {Column Name}
    name  = "Example Health"
    class = "rec:Site"

    [[level]]
    id    = "{Building Code}"
    name  = "{Building Name}"
    class = "rec:Building"

    [[level]]
    id    = "{Building Code}-{Floor Code}"
    name  = "Level {Floor Code}"
    class = "rec:Level"
    attributes = { level_number = "{Floor Code}" }

    [[collection]]            # optional groupings that are not spaces
    id     = "LEASEHOLDS"
    name   = "Leaseholds"
    class  = "rec:Portfolio"
    member = "{Building Code}"
    when   = { column = "Site Code", equals = "OLA" }

    [[level]]
    id    = "{Building Code}-{Floor Code}-{Room Code}"
    name  = "{Room Code}"
    class = { column = "Room Type", default = "rec:Room", map = { OR = "rec:OperatingRoom" } }
    space_type = { column = "Room Type", map = { OR = "operating_room" } }
    attributes.area = { column = "Room Area ft²", unit = "ft2", type = "number" }
    attributes.room_type = "{Room Type}"

`id`, `name`, `class` and `space_type` may each be a template string or a
lookup `{column, map, default}` — a lookup on `id` is how a site or campus
the export doesn't name is derived from a building code. An attribute may be
a template string or `{column, unit, type}` where `type` is "number" or
"text" (default). Templates substitute
`{Column Name}`; a template whose every column is blank yields nothing.
`name_fallback` (a template) names an entity whose `name` comes out blank,
say `"{Room Code}"` beside `name = "{Room Name}"`; without it a blank name
falls back to the `id`.
"""

from __future__ import annotations

import csv
import re
import tomllib
from collections.abc import Iterable
from pathlib import Path

from plenum.adapters.base import AttributeValue, CollectionRecord, LocationRecord

_FIELD = re.compile(r"\{([^{}]+)\}")


def _render(template: str, row: dict[str, str]) -> str | None:
    """Substitute {Column} fields. None if every referenced column is blank."""
    fields = _FIELD.findall(template)
    if fields and all(not row.get(f, "").strip() for f in fields):
        return None
    missing = [f for f in fields if f not in row]
    if missing:
        raise KeyError(f"template {template!r} references unknown column(s) {missing}")
    return _FIELD.sub(lambda m: row[m.group(1)].strip(), template).strip()


def _lookup(spec, row: dict[str, str]) -> str | None:
    """Resolve a literal or a {column, map, default} lookup against the row."""
    if spec is None:
        return None
    if isinstance(spec, str):
        return _render(spec, row)
    value = row.get(spec["column"], "").strip()
    out = spec.get("map", {}).get(value, spec.get("default")) if value else spec.get("default")
    # a mapped value may itself be a template, e.g. "OLA" = "SITE-{Building Code}"
    return _render(out, row) if isinstance(out, str) and "{" in out else out


def _number(text: str) -> float | None:
    text = text.strip().replace(",", "")
    return float(text) if text else None


def _attributes(specs: dict, row: dict[str, str]) -> list[AttributeValue]:
    out: list[AttributeValue] = []
    for key, spec in specs.items():
        if isinstance(spec, str):
            value = _render(spec, row)
            if value:
                out.append(AttributeValue(key, value))
            continue
        raw = row.get(spec["column"], "")
        if spec.get("type") == "number":
            value = _number(raw)
        elif spec.get("type") == "integer":  # a year, a count: 2024, never 2024.0 or "2024"
            number = _number(raw)
            if number is not None and number != int(number):
                raise ValueError(f"{key}: {raw.strip()!r} is not a whole number")
            value = None if number is None else int(number)
        else:
            value = raw.strip() or None
        if value is not None and value != "":
            out.append(AttributeValue(key, value, spec.get("unit")))
    return out


class MappedCsvAdapter:
    def __init__(self, csv_path: str | Path, mapping_path: str | Path):
        self.csv_path = Path(csv_path)
        self.mapping_path = Path(mapping_path)
        self.source_ref = self.csv_path.name
        with self.mapping_path.open("rb") as fh:
            self.mapping = tomllib.load(fh)
        src = self.mapping.get("source", {})
        self.source_system = src.get("system", "csv")
        self.skip_rows = int(src.get("skip_rows", 0))
        self.encoding = src.get("encoding", "utf-8-sig")
        self.exclude = {k: set(v) for k, v in src.get("exclude", {}).items()}
        self.levels = self.mapping["level"]
        if not self.levels:
            raise ValueError(f"{self.mapping_path}: no [[level]] entries")
        self.collection_specs = self.mapping.get("collection", [])
        self._members: dict[str, list[str]] = {}

    def _collect(self, row: dict[str, str]) -> None:
        for spec in self.collection_specs:
            cond = spec.get("when")
            if cond and row.get(cond["column"], "").strip() != cond["equals"]:
                continue
            member = _render(spec["member"], row)
            if member:
                self._members.setdefault(spec["id"], []).append(member)

    def collections(self) -> Iterable[CollectionRecord]:
        if not self._members:
            list(self.records())  # populate
        for spec in self.collection_specs:
            members = self._members.get(spec["id"], [])
            if members:
                yield CollectionRecord(
                    external_id=spec["id"],
                    name=spec.get("name", spec["id"]),
                    brick_class=spec["class"],
                    member_external_ids=tuple(dict.fromkeys(members)),
                    source_ref=self.csv_path.name,
                )

    def records(self) -> Iterable[LocationRecord]:
        seen: set[str] = set()
        self._members = {}
        with self.csv_path.open(newline="", encoding=self.encoding) as fh:
            for _ in range(self.skip_rows):
                next(fh)
            reader = csv.DictReader(fh)
            headers = [h.strip() for h in (reader.fieldnames or [])]
            for n, raw in enumerate(reader, start=self.skip_rows + 2):
                row = {h: (v or "") for h, v in zip(headers, raw.values(), strict=False)}
                if not any(v.strip() for v in row.values()):
                    continue
                if any(row.get(col, "").strip() in vals for col, vals in self.exclude.items()):
                    continue
                self._collect(row)
                parent_id: str | None = None
                for level in self.levels:
                    ext_id = _lookup(level["id"], row)
                    if not ext_id:
                        break  # this row carries no entity at this level or below
                    if ext_id not in seen:
                        seen.add(ext_id)
                        brick_class = _lookup(level["class"], row)
                        if not brick_class:
                            raise ValueError(f"{self.csv_path.name}:{n}: no class for {ext_id}")
                        yield LocationRecord(
                            external_id=ext_id,
                            name=_lookup(level.get("name", level["id"]), row)
                            or _lookup(level.get("name_fallback"), row)
                            or ext_id,
                            brick_class=brick_class,
                            parent_external_id=parent_id,
                            space_type=_lookup(level.get("space_type"), row),
                            attributes=tuple(_attributes(level.get("attributes", {}), row)),
                            source_ref=f"{self.csv_path.name}:{n}",
                        )
                    parent_id = ext_id
