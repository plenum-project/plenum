"""CSV location adapter.

The lowest common denominator: most owners can produce a spreadsheet of
their spaces even when they have no space-management system. Columns:

    external_id, name, brick_class, parent_external_id, space_type,
    area, area_unit, height, height_unit

`external_id`, `name` and `brick_class` are required. Any other column not
listed above is recorded as an attribute under its own name (e.g. a
`department` column becomes attribute key `department`).

See `examples/locations.csv`.
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path

from plenum.adapters.base import AttributeValue, LocationRecord

REQUIRED = ("external_id", "name", "brick_class")
RESERVED = {
    "external_id",
    "name",
    "brick_class",
    "parent_external_id",
    "space_type",
    "area",
    "area_unit",
    "height",
    "height_unit",
}


def _number(text: str) -> float | None:
    text = text.strip()
    if not text:
        return None
    return float(text.replace(",", ""))


class CsvLocationAdapter:
    source_system = "csv"

    def __init__(self, path: str | Path, source_system: str = "csv"):
        self.path = Path(path)
        self.source_system = source_system
        self.source_ref = self.path.name

    def collections(self):
        return ()

    def records(self) -> Iterable[LocationRecord]:
        with self.path.open(newline="", encoding="utf-8-sig") as fh:
            reader = csv.DictReader(fh)
            missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
            if missing:
                raise ValueError(f"{self.path}: missing required column(s) {missing}")
            for n, row in enumerate(reader, start=2):
                row = {k.strip(): (v or "").strip() for k, v in row.items() if k}
                attrs: list[AttributeValue] = []
                for key, unit_key in (("area", "area_unit"), ("height", "height_unit")):
                    value = _number(row.get(key, ""))
                    if value is not None:
                        attrs.append(AttributeValue(key, value, row.get(unit_key) or None))
                for key, value in row.items():
                    if key not in RESERVED and value:
                        attrs.append(AttributeValue(key, value))
                yield LocationRecord(
                    external_id=row["external_id"],
                    name=row["name"],
                    brick_class=row["brick_class"],
                    parent_external_id=row.get("parent_external_id") or None,
                    space_type=row.get("space_type") or None,
                    attributes=tuple(attrs),
                    source_ref=f"{self.path.name}:{n}",
                )
