"""A bound point's value, adjusted and converted (0.21.0, migration 0059;
docs/data-integration.md, Scaling and unit conversion).

A device does not always send the number that is wanted: a register that
holds tenths, a temperature in °F where the building is kept in °C. This
is a setting of the point itself, not a second point beside it:

    adjust    multiply, divide, then add. "Divide by 10" is this.
    convert   the unit the device's value is in, and the unit to keep.

The adjustment comes first, because it puts the device's number right in
the device's own unit; the conversion follows. Both are applied in the
`sample` view, where a Modbus register's scale already is, so every reader
of a sample gets the finished value and `sample.raw` is still what the
device sent.

Two units convert when Plenum knows a factor for both (QUDT's) and they
measure the same thing: the same `quantity` in the units list and the same
dimension. °F to °C, W to kW, cfm to L/s. A pair that is not is refused.

Number points only. The adjustment is part of what a point's numbers mean
(`publish_points.setup_hash`), so a point that is streaming is held when it
changes, until the building's points are published again.

Like every edit, a dry run unless `commit=True`. The dry run says what the
point's latest sample reads before and after, so the effect is seen first.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import psycopg

from plenum.ops.edit import EditResult, _finish, _log
from plenum.ops.mechanical import _resolve
from plenum.ops.results import Sample
from plenum.ops.units import resolve as _resolve_unit


@dataclass
class Adjustment:
    """What is done to a point's number. None is "not done"."""

    multiply: float | None = None
    divide: float | None = None
    add: float | None = None
    convert_from: str | None = None  # the unit the device's value is in

    @property
    def any(self) -> bool:
        return (self.multiply, self.divide, self.add, self.convert_from) != (None,) * 4

    def key(self) -> list[Any] | None:
        """For the setup hash: nothing when there is no adjustment, so a point
        published before 0.21.0 reads as unchanged."""
        return [self.multiply, self.divide, self.add, self.convert_from] if self.any else None

    def words(self, unit: str | None = None) -> str:
        """ "divided by 10, °F to °C", or "" when nothing is done."""
        parts = []
        if self.multiply is not None:
            parts.append(f"multiplied by {_num(self.multiply)}")
        if self.divide is not None:
            parts.append(f"divided by {_num(self.divide)}")
        if self.add is not None:
            sign = "plus" if self.add >= 0 else "minus"
            parts.append(f"{sign} {_num(abs(self.add))}")
        if self.convert_from is not None:
            parts.append(f"{self.convert_from} to {unit or 'its unit'}")
        return ", ".join(parts)


def _num(v: float) -> str:
    return f"{v:g}"


# Quantities whose units name one and the same measure: a relative humidity is
# a percentage, whichever of the two a system wrote beside the number.
SAME_MEASURE = (frozenset({"ratio", "humidity"}),)


def _same_measure(a: str, b: str) -> bool:
    return a == b or any(a in group and b in group for group in SAME_MEASURE)


def convertible(cur: psycopg.Cursor, from_unit: str, to_unit: str) -> str | None:
    """None when a value in `from_unit` can be converted to `to_unit`, else why not."""
    cur.execute(
        "select symbol, quantity, dimension, to_si from unit where symbol = any(%s)",
        ([from_unit, to_unit],),
    )
    got = {r[0]: r[1:] for r in cur.fetchall()}
    for u in (from_unit, to_unit):
        if u not in got:
            return f"{u!r} is not in the units list"
        if got[u][2] is None:
            return f"Plenum has no conversion for {u}"
    if from_unit == to_unit:
        return f"it is already in {to_unit}: nothing to convert"
    same = _same_measure(got[from_unit][0], got[to_unit][0])
    if not same or got[from_unit][1] != got[to_unit][1]:
        return (
            f"{from_unit} ({got[from_unit][0]}) and {to_unit} ({got[to_unit][0]}) "
            "do not measure the same thing"
        )
    return None


def linear(cur: psycopg.Cursor, adj: Adjustment, unit: str | None) -> tuple[float, float]:
    """The whole adjustment as finished = a * value + b (what the store is
    asked to do when samples already there are put right)."""
    a = (adj.multiply if adj.multiply is not None else 1.0) / (
        adj.divide if adj.divide is not None else 1.0
    )
    b = adj.add or 0.0
    if adj.convert_from is not None and unit is not None:
        cur.execute(
            "select f.to_si, f.si_offset, t.to_si, t.si_offset from unit f, unit t "
            "where f.symbol = %s and t.symbol = %s",
            (adj.convert_from, unit),
        )
        row = cur.fetchone()
        if row and row[0] is not None and row[2] is not None:
            fm, fo, tm, to = row
            # ((a v + b) + fo) * fm / tm - to
            a, b = a * fm / tm, (b + fo) * fm / tm - to
    return a, b


def read(cur: psycopg.Cursor, point_id: str) -> tuple[Adjustment, str | None]:
    """A point's adjustment, and its unit."""
    cur.execute(
        "select adjust_mul, adjust_div, adjust_add, convert_from, unit from point where id = %s",
        (point_id,),
    )
    mul, div, add, conv, unit = cur.fetchone()
    return Adjustment(mul, div, add, conv), unit


def _latest(cur: psycopg.Cursor, point_id: str) -> tuple[str | None, float | None]:
    """(as the device sent it, the finished number) of the point's newest sample."""
    cur.execute(
        "select raw, value_num from sample where point_id = %s order by ts_stored desc limit 1",
        (point_id,),
    )
    row = cur.fetchone()
    return (row[0], row[1]) if row else (None, None)


def _part(given: float | None, neutral: float, what: str, problems: list[str]) -> float | None:
    """A number as given -> what is stored: None for "does nothing"."""
    if given is None:
        return None
    if not math.isfinite(given):
        problems.append(f"{what} must be a number")
        return None
    if given == 0 and neutral == 1:
        problems.append(f"{what} cannot be 0")
        return None
    return None if given == neutral else float(given)


def adjust_point(
    conn: psycopg.Connection,
    point: str,
    multiply: float | None = None,
    divide: float | None = None,
    add: float | None = None,
    convert_from: str | None = None,
    convert_to: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Change how a bound point's number is made from what its device sends.
    Only what is given changes.

    - `multiply`, `divide`, `add`: the value is multiplied, divided, then
      added to. 1, 1 and 0 take that step away.
    - `convert_from`: the unit the device's value is in. The value is then
      converted to the point's unit; "" stops converting.
    - `convert_to`: the unit to keep it in, which becomes the point's unit
      (as `set_point` with a unit does). Given with `convert_from`, or alone
      for a point already converting.

    The result's `before` and `after` hold the adjustment in words and what
    the point's latest sample reads under each (`reads`)."""
    result = EditResult(action="adjust_point")
    with conn.cursor() as cur:
        try:
            pid, name, curie = _resolve(cur, point, kinds=("point",))
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        result.target = Sample(pid, name, curie)
        cur.execute("select kind, unit_origin, topic from point where id = %s", (pid,))
        kind, unit_origin, topic = cur.fetchone()
        old, old_unit = read(cur, pid)
        cur.execute("select 1 from virtual_point where point_id = %s", (pid,))
        if cur.fetchone():
            result.problems.append(
                f"{name} is a virtual point: its number is its formula. Change the formula"
            )
            return _finish(conn, result, commit)
        if kind != "number":
            result.problems.append(
                f"{name} is a {kind} point: only a number can be adjusted or converted"
            )
            return _finish(conn, result, commit)

        new = Adjustment(old.multiply, old.divide, old.add, old.convert_from)
        if multiply is not None:
            new.multiply = _part(multiply, 1, "multiply", result.problems)
        if divide is not None:
            new.divide = _part(divide, 1, "divide", result.problems)
        if add is not None:
            new.add = _part(add, 0, "add", result.problems)
        new_unit, new_origin = old_unit, unit_origin
        if convert_to is not None and convert_to.strip():
            new_unit, _ = _resolve_unit(cur, convert_to)
            new_origin = "operator"
            if new_unit is None:
                result.problems.append(f"{convert_to.strip()!r} is not in the units list")
        if convert_from is not None:
            if convert_from.strip() == "":
                new.convert_from = None
            else:
                new.convert_from, _ = _resolve_unit(cur, convert_from)
                if new.convert_from is None:
                    result.problems.append(f"{convert_from.strip()!r} is not in the units list")
        if result.problems:
            return _finish(conn, result, commit)
        if new.convert_from is not None:
            if new_unit is None:
                result.problems.append(
                    f"{name} has no unit to convert to: say which unit to keep it in"
                )
            else:
                why = convertible(cur, new.convert_from, new_unit)
                if why:
                    result.problems.append(why)
        if result.problems:
            return _finish(conn, result, commit)
        if new == old and new_unit == old_unit:
            result.problems.append("nothing to change")
            return _finish(conn, result, commit)

        raw, was = _latest(cur, pid)
        cur.execute(
            "update point set adjust_mul = %s, adjust_div = %s, adjust_add = %s, "
            "convert_from = %s, unit = %s, unit_origin = %s where id = %s",
            (new.multiply, new.divide, new.add, new.convert_from, new_unit, new_origin, pid),
        )
        _, now = _latest(cur, pid)
        result.before = {"adjustment": old.words(old_unit) or None, "unit": old_unit}
        result.after = {"adjustment": new.words(new_unit) or None, "unit": new_unit}
        if raw is not None:
            result.before["reads"], result.after["reads"] = was, now
            result.after["device_sent"] = raw
        _log(cur, pid, "adjust", result.before, result.after, by, note)
        cur.execute(
            "select exists (select 1 from point_stream where point_id = %s and removed_at is null)",
            (pid,),
        )
        if cur.fetchone()[0]:
            result.notes.append(
                "its samples are held from the analytics store until the building's points "
                "are published again; samples already there are as they were sent"
            )
    return _finish(conn, result, commit)
