"""Location adapters: how spatial data gets into the model.

An adapter reads one source system (a CSV, Archibus, Revit, a CMMS ...) and
yields `LocationRecord`s in the canonical shape. The loader does the rest:
matching on (source_system, external_id), creating or updating the entity,
resolving parents, and recording attributes with provenance.

Adapters never write to the database and never know what Postgres is. Keeping
that boundary is what lets a site swap its source without touching the core.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class AttributeValue:
    """A fact about a location, as the source states it."""

    key: str
    value: object
    unit: str | None = None
    confidence: float = 1.0


@dataclass(frozen=True)
class LocationRecord:
    """One location, in Plenum's canonical shape.

    external_id        the source system's own key for this location
    name               display name
    brick_class        class CURIE (`rec:Room`, `brick:AHU`) or a bare local name when
                       it is unambiguous among current classes (`Room`, `Level`)
    parent_external_id the source system's key for the containing location
    space_type         code from `space_type`; None if the source doesn't say
    attributes         anything else the source knows (area, height, department ...)
    source_ref         where in the source this came from (file name, row, record id)
    """

    external_id: str
    name: str
    brick_class: str
    parent_external_id: str | None = None
    space_type: str | None = None
    attributes: tuple[AttributeValue, ...] = field(default_factory=tuple)
    source_ref: str | None = None


@dataclass(frozen=True)
class CollectionRecord:
    """A grouping of entities by business meaning (rec:Portfolio, rec:Campus ...).

    Not a space: it has no place in the location tree. Membership is a
    `rec:includes` relationship from the collection to each member, matched
    by the member's external id in the same source.
    """

    external_id: str
    name: str
    brick_class: str
    member_external_ids: tuple[str, ...] = field(default_factory=tuple)
    source_ref: str | None = None


class LocationAdapter(Protocol):
    """The contract every spatial source implements."""

    source_system: str
    """Code registered in `source_system` (e.g. 'csv', 'archibus')."""

    def records(self) -> Iterable[LocationRecord]:
        """Yield every location the source knows about, parents in any order."""
        ...

    def collections(self) -> Iterable[CollectionRecord]:
        """Yield groupings over those locations. May yield nothing."""
        ...
