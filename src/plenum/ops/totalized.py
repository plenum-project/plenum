"""Which points are running totals (0.49.1; docs/publish.md, the `point` table).

An energy or usage point can be a running total, like a meter's dial that
only rises, or the amount used in each interval. Both carry the same Brick
class, so the class alone does not tell a reader whether to subtract or to
sum. A point says so itself:

- `point.totalized` true or false is somebody's word on the point.
- Null is nobody's, and the default rule applies. A number point whose class
  is Energy Sensor or Usage Sensor, or any class under them, is a running
  total when Plenum reads it from a device. When another system sends it, it
  is relayed from a historian or Plenum works it out, it is unknown (None)
  until somebody says, since those are as often amounts for an interval.
  Every other point is not a running total.

Everything that asks goes through `effective`: what is published, what the
data quality checks take for a counter, and what the screens and the tools
show. Unknown is said as unknown, never as false; a check that needs a counter
does not take it for one. It is a mark. Plenum converts nothing: a reader does the subtraction.
"""

from __future__ import annotations

from typing import NamedTuple

import psycopg

CLASSES = ("brick:Energy_Sensor", "brick:Usage_Sensor")  # and every class under them
DEFAULT = "default"  # what clears a point's own mark

_UNDER = """
    with recursive t as (
        select iri from brick_class where curie = any(%s)
        union
        select s.class_iri from brick_subclass s join t on s.parent_iri = t.iri
    )
    select iri from t
"""


def by_default(kind: str, origin: str, metered: bool) -> bool | None:
    """The default rule; None is unknown. `metered`: its class is one of `CLASSES`
    or under one."""
    if kind != "number" or not metered:
        return False
    return True if origin == "device" else None


def effective(mark: bool | None, kind: str, origin: str, metered: bool) -> bool | None:
    """Whether a point is a running total: its own mark, else the default. None:
    nobody has said and the rule cannot. Only a number can be one."""
    if mark is None:
        return by_default(kind, origin, metered)
    return mark and kind == "number"


def origin(virtual: bool, protocol: str | None) -> str:
    """Where a point of the model gets its samples, as `point.origin` says it."""
    return "generated" if virtual else "sync" if protocol == "sync" else "device"


def metered_classes(cur: psycopg.Cursor) -> set[str]:
    """The iris of `CLASSES` and of every class under them."""
    cur.execute(_UNDER, (list(CLASSES),))
    return {r[0] for r in cur.fetchall()}


class Mark(NamedTuple):
    kind: str
    mark: bool | None  # the point's own; None: the default decides
    origin: str
    iri: str  # its class

    def value(self, metered: set[str], iri: str | None = None) -> bool | None:
        return effective(self.mark, self.kind, self.origin, (iri or self.iri) in metered)


def of(cur: psycopg.Cursor, point: str) -> Mark:
    """What decides for one point of the model."""
    cur.execute(
        "select p.kind, p.totalized, v.point_id is not null, k.kind, e.brick_class "
        "from point p join entity e on e.id = p.id "
        "left join virtual_point v on v.point_id = p.id "
        "left join connection_point cp on cp.id = p.connection_point_id "
        "left join connection k on k.id = cp.connection_id where p.id = %s",
        (point,),
    )
    kind, mark, virtual, protocol, iri = cur.fetchone()
    return Mark(kind, mark, origin(virtual, protocol), iri)


def parse(value: bool | str) -> bool | None:
    """true, false or 'default' as a tool or a page gives it -> the mark to
    keep, None for the default. Anything else is refused."""
    if isinstance(value, bool):
        return value
    said = {"true": True, "false": False, DEFAULT: None}
    key = str(value).strip().lower()
    if key not in said:
        raise ValueError(f"totalized is true, false or '{DEFAULT}', not {value!r}")
    return said[key]
