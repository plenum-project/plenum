"""Every point of a building in one list, and a change to many at once
(0.21.0; docs/data-integration.md, the Points tab).

Until now a point could only be reached through the equipment it is on, so
there was nowhere to see that forty points have no unit. `model_points`
lists them with what a person integrating data asks of each: what it is,
its unit, what it belongs to, where it is read from, how its number is
adjusted, and whether it is flowing to the data foundation.

`set_points` gives several points the same class, unit or Totalized mark. It
is checked for every point before any is changed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import adjust, publish_points
from plenum.ops import publish_mechanical as pm
from plenum.ops.edit import EditResult, _resolve
from plenum.ops.points import set_point
from plenum.ops.results import Result, Sample

MAX_POINTS = 5000  # one answer lists at most this many


@dataclass
class PointRow:
    id: str
    name: str
    curie: str
    class_label: str
    kind: str
    unit: str | None
    unit_origin: str  # source: the device's; operator: set on the point
    owner_id: str
    owner: str
    owner_kind: str  # equipment, meter, room, loop, system
    building_id: str
    building: str
    device: str | None  # the device it is read from
    device_name: str | None  # what the device calls it
    device_unit: str | None
    adjustment: str | None  # in words; None when its number is as the device sends it
    store: str  # flowing, held (changed since it was published), not published
    # 0.45.4: why a number point with no unit is not missing one: "point" (a
    # person said it has none), "class" (its class has none by nature: a
    # count), or None
    unitless: str | None = None
    # 0.49.1: a running total, like a meter's dial; and who says so: "point"
    # (its own mark) or "default" (its class and where it comes from). None: an
    # energy or usage point no device sends, and nobody has said
    totalized: bool | None = False
    totalized_from: str = "default"


@dataclass
class PointsResult(Result):
    building: Sample | None = None  # the building asked for; None is every building
    total: int = 0  # points that match, whatever the limit
    points: list[PointRow] = field(default_factory=list)
    no_unit: int = 0
    held: int = 0
    unplaced: list[str] = field(default_factory=list)  # points whose owner is in no building
    problems: list[str] = field(default_factory=list)
    # 0.45.0: each point as its id, name, class and unit only, so that a long
    # list (an agent giving units in bulk) costs little to read
    compact: bool = False

    @property
    def ok(self) -> bool:
        return not self.problems

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        if self.compact:
            out["points"] = [
                {"id": p.id, "name": p.name, "class": p.curie, "unit": p.unit} for p in self.points
            ]
        return out


def unitless_classes(cur: psycopg.Cursor) -> set[str]:
    """The iris of the classes that have no unit by nature (0.45.4): each
    class the ontology says is a count, or an owner added saying so
    (`brick_class.no_unit`), and every class under one of them."""
    cur.execute(
        "with recursive t as (select iri from brick_class where no_unit "
        "union select s.class_iri from brick_subclass s join t on s.parent_iri = t.iri) "
        "select iri from t"
    )
    return {r[0] for r in cur.fetchall()}


def wants_unit(p: PointRow) -> bool:
    """A number point with no unit, that nobody said has none and whose class
    is not a count: the points `no_unit` counts."""
    return not p.unit and p.kind == "number" and p.unitless is None


def model_points(
    conn: psycopg.Connection,
    building: str | None = None,
    query: str | None = None,
    missing: str | None = None,
    limit: int = MAX_POINTS,
    compact: bool = False,
) -> PointsResult:
    """The points of a building (or of every building), by owner then name.

    - `query`: only points whose name, owner, device or device name holds it.
    - `missing`: "unit" for the number points with no unit, the ones `no_unit`
      counts. An on/off or a state never has a unit, so it is not missing one
      (0.45.0: it was listed, and the list hardly narrowed). Nor is a point a
      person said has none, or one whose class has none by nature (0.45.4,
      `unitless`).
    - `compact`: `to_dict` gives each point its id, name, class and unit only."""
    result = PointsResult(compact=compact)
    if missing not in (None, "", "unit"):
        result.problems.append("missing is 'unit' or nothing")
        return result
    with conn.cursor() as cur:
        places = pm._places(cur)
        if building:
            try:
                bid, name, curie = _resolve(cur, building)
            except ValueError as exc:
                result.problems.append(str(exc))
                conn.rollback()
                return result
            if bid not in places or places[bid].kind != "building":
                result.problems.append(f"{name} is not a building")
                conn.rollback()
                return result
            result.building = Sample(bid, name, curie)
            asked = [bid]
        else:
            asked = [p.id for p in places.values() if p.kind == "building"]
        model = publish_points.load(cur, asked)
        result.unplaced = sorted(model.unplaced)
        rows = [r for b in asked for r in model.scopes[b].rows.get("point", [])]
        ids = [r["point_id"] for r in rows]
        cur.execute(
            """
            select p.id::text, p.unit_origin, c.label, cp.name, cp.unit,
                   p.adjust_mul, p.adjust_div, p.adjust_add, p.convert_from,
                   ps.setup_hash, ps.removed_at is null and ps.point_id is not null,
                   p.no_unit, e.brick_class, p.totalized
            from point p
            join entity e on e.id = p.id
            left join connection_point cp on cp.id = p.connection_point_id
            left join connection c on c.id = cp.connection_id
            left join point_stream ps on ps.point_id = p.id
            where p.id = any(%s::uuid[])
            """,
            (ids,),
        )
        more = {r[0]: r[1:] for r in cur.fetchall()}
        no_unit_classes = unitless_classes(cur)
    conn.rollback()
    needle = (query or "").strip().lower()
    out: list[PointRow] = []
    for r in rows:
        pid = r["point_id"]
        (
            origin,
            device,
            device_name,
            device_unit,
            mul,
            div,
            add,
            conv,
            was,
            published,
            said_none,
            iri,
            mark,
        ) = more[pid]
        live = model.setups[r["building_id"]][pid]
        row = PointRow(
            id=pid,
            name=r["point_name"],
            curie=r["class_id"],
            class_label=r["class_label"],
            kind=r["kind"],
            unit=r["unit"],
            unit_origin=origin,
            owner_id=r["owner_id"],
            owner=r["owner_name"],
            owner_kind=r["owner_kind"],
            building_id=r["building_id"],
            building=r["building_name"],
            device=device,
            device_name=device_name,
            device_unit=device_unit,
            adjustment=adjust.Adjustment(mul, div, add, conv).words(r["unit"]) or None,
            store="not published" if not published else "flowing" if was == live else "held",
            unitless="point" if said_none else "class" if iri in no_unit_classes else None,
            totalized=r["totalized"],
            totalized_from="default" if mark is None else "point",
        )
        if needle and not any(
            needle in (v or "").lower()
            for v in (row.name, row.owner, row.device, row.device_name, row.curie)
        ):
            continue
        if missing == "unit" and not wants_unit(row):
            continue
        out.append(row)
    out.sort(key=lambda p: (p.building.lower(), p.owner.lower(), p.name.lower(), p.id))
    result.total = len(out)
    result.no_unit = sum(1 for p in out if wants_unit(p))
    result.held = sum(1 for p in out if p.store == "held")
    result.points = out[: max(limit, 0)]
    return result


@dataclass
class SetPointsResult(Result):
    committed: bool = False
    changed: list[Sample] = field(default_factory=list)
    unchanged: int = 0  # already what was asked
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def set_points(
    conn: psycopg.Connection,
    points: list[str],
    brick_class: str | None = None,
    unit: str | None = None,
    by: str | None = None,
    commit: bool = False,
    no_unit: bool | None = None,
    totalized: bool | str | None = None,
) -> SetPointsResult:
    """Give several points the same class, or the same unit (a label, as in
    `set_point`: it converts nothing). `no_unit` (0.45.4): True says each
    rightly has no unit, False asks again. `totalized` (0.49.1): True, False
    or "default", as in `set_point`. Every point is checked first; if one is
    refused, none is changed."""
    result = SetPointsResult()
    if brick_class is None and unit is None and no_unit is None and totalized is None:
        result.problems.append(
            "say what to set: a class, a unit, that they have no unit, or whether they are "
            "running totals"
        )
        return result
    if not points:
        result.problems.append("no points were given")
        return result

    def each(write: bool) -> list[EditResult]:
        return [
            set_point(
                conn,
                p,
                brick_class=brick_class,
                unit=unit,
                no_unit=no_unit,
                totalized=totalized,
                by=by,
                commit=write,
            )
            for p in dict.fromkeys(points)
        ]

    def refused(r: EditResult) -> list[str]:
        return [p for p in r.problems if p != "nothing to change"]

    try:
        dry = each(False)
    except ValueError as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    for r in dry:
        name = r.target.name if r.target else "a point"
        result.problems += [f"{name}: {p}" for p in refused(r)]
    result.unchanged = sum(1 for r in dry if r.problems and not refused(r))
    result.changed = [r.target for r in dry if r.ok and r.target]
    if result.problems or not commit:
        return result
    done = [r for r in each(True) if r.committed]
    result.changed = [r.target for r in done if r.target]
    result.committed = True
    return result
