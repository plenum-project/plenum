"""Needs attention: what wants a person on a building's points, in one list
(0.45.4; docs/data-integration.md, Point check). The web app shows it on its
own Point check page since 0.46.1, under Point data.

0.45.3 put two checks above the Points tab of Data integration under titles
of their own, and the titles were new words a person had to learn. Here
they are one list of plain sentences, each saying what is wrong and asking
the fix, the suggestion already chosen, as Data quality's Clean tab does:

- **Wrong type** (`too_general`): a point whose class says less than its
  names do, or something else.
- **Setpoint not matched** (`setpoints_to_link`): a setpoint a reader cannot
  pair with its sensor on its own. The page calls a link a match; the ops
  keep their names.
- **No unit** (`model_points`, `missing="unit"`): a number point with no
  unit, that nobody said has none and whose class is not a count.

A unit is suggested only from what the model already says, in no vendor's
dialect: the unit the other points of the same class on the same kind of
owner carry, or else the unit the other points of the same Brick quantity
carry; each only when nearly all of them agree. No suggestion is better
than a guess.

Lines that are the same case (the same point name and class, the same
suggestion) are put together, so 108 boxes with one unmatched setpoint each
are one line with "Match all 108 like this".

`needs_attention` reads only. `leave_as_is` keeps a person's "leave it" for
a Wrong type line, and takes it back.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import _log
from plenum.ops.point_list import PointRow, model_points, wants_unit
from plenum.ops.results import Result, Sample
from plenum.ops.setpoints import setpoint_links, setpoints_to_link
from plenum.ops.too_general import left_points, too_general

KINDS = ("type", "setpoint", "unit")
# a suggestion needs this share of the points it is read from to agree
AGREE = 0.75
# Brick's own dimensionless quantities hold things as unalike as a contact
# sensor and an energy usage sensor: they say nothing about a unit
NO_EVIDENCE = {"Dimensionless", "DimensionlessRatio"}


def _label(curie: str | None) -> str:
    return (curie or "").split(":", 1)[-1].replace("_", " ")


def _words(name: str) -> str:
    """`VolumeFlowRate` -> `volume flow rate`; `Dew_Point` -> `dew point`."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", name).replace("_", " ").lower()


def _a(word: str) -> str:
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


@dataclass
class Line:
    kind: str  # type | setpoint | unit
    point_id: str
    point: str
    owner: str
    owner_id: str
    building: str
    curie: str
    class_label: str
    text: str  # what is wrong, in a sentence
    ask: str  # the fix, as a question (or what to do when there is no suggestion)
    # type: {"how": "class"|"part", "curie", "label", "part_name"}; setpoint: the
    # sensor {id, name}; unit: {"unit", "why"}. None: no suggestion.
    suggest: dict[str, Any] | None = None
    candidates: list[dict[str, str]] = field(default_factory=list)  # setpoint: its sensors
    finding: str | None = None  # type: "valve on its equipment" | "name and class disagree"
    store: str = ""  # unit: flowing, held, not published (a unit set holds a flowing point)
    device_unit: str | None = None


@dataclass
class Group:
    key: str
    kind: str
    lines: list[Line] = field(default_factory=list)


@dataclass
class AttentionResult(Result):
    building: Sample | None = None
    counts: dict[str, int] = field(default_factory=dict)  # type, setpoint, unit
    groups: list[Group] = field(default_factory=list)
    matched: list[dict[str, str]] = field(default_factory=list)  # setpoint_links' rows
    # what a person answered: {kind: "type"|"unit", point_id, point, owner, building}
    left: list[dict[str, str]] = field(default_factory=list)
    # number points with no unit whose class has none by nature: never asked
    not_asked: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _owner_classes(cur: psycopg.Cursor, ids: list[str]) -> dict[str, tuple[str, str]]:
    """Each owner -> (its class iri, its class label)."""
    cur.execute(
        "select e.id::text, e.brick_class, coalesce(b.label, replace(b.local_name, '_', ' ')) "
        "from entity e left join brick_class b on b.iri = e.brick_class "
        "where e.id = any(%s::uuid[])",
        (ids,),
    )
    return {r[0]: (r[1], r[2]) for r in cur.fetchall()}


def _quantities(cur: psycopg.Cursor) -> dict[str, str]:
    """Each class iri -> its Brick quantity: its own, else the nearest one a
    class above it has (an owner's class takes its parent's)."""
    cur.execute("select iri, quantity from brick_class where kind = 'Point'")
    own = dict(cur.fetchall())
    cur.execute("select class_iri, parent_iri from brick_subclass")
    parents: dict[str, list[str]] = {}
    for c, p in cur.fetchall():
        parents.setdefault(c, []).append(p)
    out: dict[str, str] = {}
    for iri in own:
        seen, todo = set(), [iri]
        while todo:
            nxt = []
            got = sorted({own[c] for c in todo if own.get(c)})
            if len(got) == 1:
                out[iri] = got[0]
                break
            if got:  # two parents with different quantities: Plenum does not choose
                break
            for c in todo:
                for p in parents.get(c, ()):
                    if p not in seen:
                        seen.add(p)
                        nxt.append(p)
            todo = nxt
    return out


def _agreed(counts: dict[str, int], least: int) -> tuple[str, int] | None:
    total = sum(counts.values())
    if total < least:
        return None
    unit, n = max(counts.items(), key=lambda kv: (kv[1], kv[0]))
    return (unit, total) if n >= AGREE * total else None


def _unit_evidence(cur: psycopg.Cursor) -> tuple[dict, dict, dict[str, str]]:
    """What units the model's points already carry: by (class, owner class),
    and by Brick quantity; and each class's quantity."""
    quantity = _quantities(cur)
    cur.execute(
        """
        select e.brick_class, o.brick_class, p.unit, count(*)::int
        from point p
        join entity e on e.id = p.id
        join entity o on o.id = coalesce(p.equipment_id, p.location_id, p.collection_id)
        where p.unit is not null and e.origin <> 'operator-removed'
        group by 1, 2, 3
        """
    )
    peers: dict[tuple[str, str], dict[str, int]] = {}
    by_q: dict[str, dict[str, int]] = {}
    for cls, owner_cls, unit, n in cur.fetchall():
        d = peers.setdefault((cls, owner_cls), {})
        d[unit] = d.get(unit, 0) + n
        q = quantity.get(cls)
        if q and q not in NO_EVIDENCE:
            d = by_q.setdefault(q, {})
            d[unit] = d.get(unit, 0) + n
    return peers, by_q, quantity


def suggest_unit(
    iri: str | None,
    owner_cls: tuple[str, str] | None,
    class_label: str,
    peers: dict,
    by_q: dict,
    quantity: dict[str, str],
) -> dict[str, str] | None:
    """The unit to suggest for a point with none, with why, or None."""
    oc, oc_label = owner_cls or (None, None)
    got = _agreed(peers.get((iri, oc), {}), 2)
    if got:
        unit, n = got
        where = f" on {_a(oc_label)}" if oc_label else ""
        return {"unit": unit, "why": f"the other {class_label} points{where} are in {unit}"}
    q = quantity.get(iri or "")
    if q and q not in NO_EVIDENCE:
        got = _agreed(by_q.get(q, {}), 3)
        if got:
            unit, n = got
            return {
                "unit": unit,
                "why": f"the other {_words(q)} points in this model are in {unit}",
            }
    return None


def needs_attention(conn: psycopg.Connection, building: str | None = None) -> AttentionResult:
    """What wants a person on the points of `building` (or of every building),
    as sentences put together by case. Reads only."""
    result = AttentionResult()
    listed = model_points(conn, building, limit=10**9)
    if listed.problems:
        result.problems = list(listed.problems)
        return result
    result.building = listed.building
    rows: dict[str, PointRow] = {p.id: p for p in listed.points}
    tg = too_general(conn, building, listed=listed)
    sp = setpoints_to_link(conn, building, listed=listed)
    made = setpoint_links(conn, building, listed=listed)
    for r in (tg, sp, made):
        if r.problems:
            result.problems = list(r.problems)
            return result
    with conn.cursor() as cur:
        owners = _owner_classes(cur, sorted({p.owner_id for p in listed.points}))
        cur.execute(
            "select id::text, brick_class from entity where id = any(%s::uuid[])",
            (list(rows),),
        )
        iri_of = dict(cur.fetchall())
        peers, by_q, quantity = _unit_evidence(cur)
        left_type = left_points(cur, "type")
    conn.rollback()

    lines: list[tuple[str, Line]] = []
    for f in tg.findings:
        p = rows[f.point_id]
        owner_label = owners.get(p.owner_id, (None, ""))[1]
        if f.kind == "valve on its equipment":
            text = f"{f.point} on {f.owner} is a valve's point, but {f.owner} is not a valve."
            if f.suggest:
                part = f"{f.owner} {_label(f.suggest)}"
                ask = f"Put it on {_a(_label(f.suggest))} that is part of {f.owner}?"
                suggest = {"how": "part", "curie": f.suggest, "label": _label(f.suggest)}
                suggest["part_name"] = part
            else:
                text += " Its names do not say which valve."
                ask = "Pick the kind of valve it is on."
                suggest = None
        else:
            device = f" ({f.device_name})" if f.device_name else ""
            said = f.says.split(";")[0].replace("name says ", "")
            text = (
                f"{f.point} on {f.owner} is set as {_a(_label(f.curie))}, but its name on the "
                f"device{device} reads like {said}."
            )
            ask = "Pick the type it really is."
            suggest = None
        key = f"type|{f.kind}|{f.point}|{f.curie}|{f.suggest}|{owner_label}"
        lines.append(
            (
                key,
                Line(
                    "type",
                    f.point_id,
                    f.point,
                    f.owner,
                    p.owner_id,
                    f.building,
                    f.curie,
                    p.class_label,
                    text,
                    ask,
                    suggest,
                    finding=f.kind,
                ),
            )
        )
    for f in sp.findings:
        p = rows[f.point_id]
        owner_label = owners.get(p.owner_id, (None, ""))[1]
        s = f.suggest
        ask = f"Match it to {s['name']}?" if s else "Pick the sensor it is for."
        bare = {c["id"]: rows[c["id"]].name if c["id"] in rows else c["name"] for c in f.candidates}
        cands = "|".join(sorted(bare.values()))
        to = bare.get(s["id"], "") if s else ""
        key = f"setpoint|{f.point}|{f.curie}|{to}|{cands}|{owner_label}"
        lines.append(
            (
                key,
                Line(
                    "setpoint",
                    f.point_id,
                    f.point,
                    f.owner,
                    p.owner_id,
                    f.building,
                    f.curie,
                    p.class_label,
                    f"{f.point} on {f.owner} is not matched to a sensor.",
                    ask,
                    s,
                    candidates=list(f.candidates),
                ),
            )
        )
    for p in listed.points:
        if not p.unit and p.kind == "number" and p.unitless == "class":
            result.not_asked += 1
        if not wants_unit(p):
            continue
        oc = owners.get(p.owner_id)
        s = suggest_unit(iri_of.get(p.id), oc, p.class_label, peers, by_q, quantity)
        ask = f"Set it to {s['unit']}?" if s else "Set its unit, or say it has none."
        key = f"unit|{p.name}|{p.curie}|{oc[1] if oc else ''}|{s['unit'] if s else ''}"
        lines.append(
            (
                key,
                Line(
                    "unit",
                    p.id,
                    p.name,
                    p.owner,
                    p.owner_id,
                    p.building,
                    p.curie,
                    p.class_label,
                    f"{p.name} on {p.owner} has no unit.",
                    ask,
                    s,
                    store=p.store,
                    device_unit=p.device_unit,
                ),
            )
        )

    groups: dict[str, Group] = {}
    for key, line in lines:
        g = groups.get(key)
        if g is None:
            g = groups[key] = Group(key, line.kind)
        g.lines.append(line)
    order = {k: i for i, k in enumerate(KINDS)}
    result.groups = sorted(
        groups.values(),
        key=lambda g: (order[g.kind], -len(g.lines), g.lines[0].owner.lower(), g.lines[0].point),
    )
    for g in result.groups:
        g.lines.sort(key=lambda x: (x.building.lower(), x.owner.lower(), x.point))
    result.counts = {k: sum(len(g.lines) for g in result.groups if g.kind == k) for k in KINDS}
    result.matched = made.links
    for p in listed.points:
        if p.id in left_type:
            result.left.append(_left("type", p))
        if p.unitless == "point":
            result.left.append(_left("unit", p))
    return result


def _left(kind: str, p: PointRow) -> dict[str, str]:
    return {
        "kind": kind,
        "point_id": p.id,
        "point": p.name,
        "owner": p.owner,
        "building": p.building,
    }


@dataclass
class LeaveResult(Result):
    committed: bool = False
    changed: list[Sample] = field(default_factory=list)
    unchanged: int = 0
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def leave_as_is(
    conn: psycopg.Connection,
    points: list[str],
    leave: bool = True,
    kind: str = "type",
    by: str | None = None,
    commit: bool = False,
) -> LeaveResult:
    """Leave points as they are for a check (`leave`), so Needs attention does
    not list them for it again; or ask again (`leave=False`). Only the Wrong
    type check (`kind="type"`) is left this way: a point with no unit is
    answered on the point (`set_point(no_unit=True)`). Dry run unless commit."""
    from plenum.ops.edit import _resolve

    result = LeaveResult()
    if kind != "type":
        result.problems.append("only a Wrong type line is left as it is (kind 'type')")
        return result
    with conn.cursor() as cur:
        for ref in dict.fromkeys(points):
            try:
                pid, name, curie = _resolve(cur, ref, kinds=("point",))
            except ValueError as exc:
                result.problems.append(str(exc))
                continue
            if leave:
                cur.execute(
                    "insert into point_check_left (point_id, check_kind, left_by) "
                    "values (%s, %s, %s) on conflict do nothing",
                    (pid, kind, by),
                )
            else:
                cur.execute(
                    "delete from point_check_left where point_id = %s and check_kind = %s",
                    (pid, kind),
                )
            if not cur.rowcount:
                result.unchanged += 1
                continue
            action = "leave_check" if leave else "ask_again"
            _log(cur, pid, action, {"left": not leave}, {"left": leave, "check": kind}, by, None)
            result.changed.append(Sample(pid, name, curie))
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
