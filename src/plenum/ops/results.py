"""Result types shared by every operation.

An operation returns a dataclass, never prose. `to_dict()` gives the JSON
shape the CLI prints with `--json` and the MCP server returns as-is. Every
result that describes the model carries its counts against the whole
population (`Count`), so a caller cannot report a site complete without the
number in hand (N-10).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from dataclasses import dataclass, field
from typing import Any


def _plain(value: Any) -> Any:
    if isinstance(value, Count):
        return value.to_dict()
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (dt.datetime, dt.date)):
        return value.isoformat()
    return value


@dataclass
class Result:
    """Base for every operation result; `to_dict()` is JSON-ready."""

    def to_dict(self) -> dict[str, Any]:
        return _plain(self)


@dataclass
class Count:
    """`have` of `population` things satisfy a check; `gap` is the rest."""

    have: int
    population: int

    @property
    def gap(self) -> int:
        return self.population - self.have

    def to_dict(self) -> dict[str, int]:
        return {"have": self.have, "population": self.population, "gap": self.gap}


@dataclass
class Sample:
    """One entity named in a gap list: enough to find it, not the whole row."""

    id: str
    name: str
    curie: str
    external_id: str | None = None


@dataclass
class RunResult(Result):
    """A load-type operation: what would change, or did.

    `committed` says which. On a dry run `run_id` is None because the
    `load_run` row was rolled back with everything else.
    """

    committed: bool = False
    run_id: int | None = None
    source_system: str = ""
    source_ref: str | None = None
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)  # worth reading, not a failure

    @property
    def ok(self) -> bool:
        return not self.problems
