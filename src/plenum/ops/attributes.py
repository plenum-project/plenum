"""Facts the operator types in, and the vocabulary that says which facts a
location or an equipment is expected to have.

`attribute_def` is the standard set (Brick/REC properties, Haystack names
only where both are silent — migration 0009) plus the owner's own keys.
`set_attribute` writes an attribute row with provenance `operator` /
confidence 1.0 into the same table a load writes into, so the detail pane
can show the operator's value beside the source's and the Brick/Haystack
exports see one key. Dry run unless `commit=True`, like every edit.

An equipment takes facts the same way (0.17.9; a meter is equipment): its
standard keys are REC's Asset properties plus `manufacturer` and
`control_type` (migration 0044), and it is named the way Mechanical names
one: by id, by name, or as `Building/Name`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops.edit import EditResult, _finish, _log
from plenum.ops.results import Result, Sample

OPERATOR = "operator"


@dataclass
class AttributeDef:
    key: str
    label: str
    datatype: str
    unit: str | None
    applies_to: list[str]
    brick_property: str | None
    haystack_tag: str | None
    grp: str
    ordinal: int
    origin: str
    quantity_kind: str | None = None  # the QUDT quantity kind a number is, as its IRI
    aspects: list[str] = field(default_factory=list)  # ASHRAE 223 aspects: Nominal, Rated…
    not_for: list[str] = field(default_factory=list)  # classes under applies_to it leaves out
    choices: list[str] | None = None  # a standard list the value must come from


@dataclass
class AttributeDefsResult(Result):
    defs: list[AttributeDef] = field(default_factory=list)


_DEF_COLS = (
    "key, label, datatype, unit, applies_to, brick_property, haystack_tag, grp, ordinal, origin, "
    "quantity_kind, aspects, not_for"
)


def _ancestors_curies(cur: psycopg.Cursor, curie: str) -> list[str]:
    """The class and every superclass, as CURIEs (rec:Hospital -> rec:Building ...)."""
    cur.execute(
        """
        with recursive up as (
            select iri from brick_class where curie = %s
            union
            select s.parent_iri from brick_subclass s join up on up.iri = s.class_iri
        )
        select b.curie from up join brick_class b on b.iri = up.iri
        """,
        (curie,),
    )
    return [r[0] for r in cur.fetchall()]


def _choices(cur: psycopg.Cursor, keys: list[str]) -> dict[str, list[str]]:
    if not keys:
        return {}
    cur.execute(
        "select key, value from attribute_choice where key = any(%s) order by key, ordinal, value",
        (keys,),
    )
    out: dict[str, list[str]] = {}
    for k, v in cur.fetchall():
        out.setdefault(k, []).append(v)
    return out


def defs_for(cur: psycopg.Cursor, curie: str | None) -> list[AttributeDef]:
    """The standard and owner-defined keys that apply to a class (or all)."""
    if curie is None:
        cur.execute(f"select {_DEF_COLS} from attribute_def order by grp, ordinal, key")  # noqa: S608
    else:
        classes = _ancestors_curies(cur, curie) or [curie]
        cur.execute(
            f"select {_DEF_COLS} from attribute_def where applies_to && %s::text[] "  # noqa: S608
            "and not (not_for && %s::text[]) order by grp, ordinal, key",
            (classes, classes),
        )
    defs = [AttributeDef(*row) for row in cur.fetchall()]
    choices = _choices(cur, [d.key for d in defs])
    for d in defs:
        d.choices = choices.get(d.key)
    return defs


def attribute_defs(conn: psycopg.Connection, curie: str | None = None) -> AttributeDefsResult:
    with conn.cursor() as cur:
        result = AttributeDefsResult(defs=defs_for(cur, curie))
    conn.rollback()
    return result


def _coerce(datatype: str, value: Any) -> Any:
    """A typed value from what the screen or the CLI sent."""
    if value is None:
        return None
    if datatype == "text":
        s = str(value).strip()
        return s or None
    if datatype == "boolean":
        if isinstance(value, bool):
            return value
        s = str(value).strip().lower()
        if s in ("true", "yes", "1"):
            return True
        if s in ("false", "no", "0"):
            return False
        raise ValueError(f"not a yes/no: {value!r}")
    s = str(value).strip().replace(",", "")
    if not s:
        return None
    if datatype == "integer":
        return int(float(s))
    return float(s)


def _target(cur: psycopg.Cursor, target: str) -> tuple[str, str, str]:
    """What a fact is about -> (id, name, curie): a location, or an equipment
    given the way Mechanical takes one (`Building/Name` when the name is in
    more than one building)."""
    from plenum.ops.mechanical import _resolve as resolve  # it imports edit, as this does

    return resolve(cur, target, kinds=("location", "equipment"))


def def_for(cur: psycopg.Cursor, key: str) -> AttributeDef | None:
    """A key's definition with its choices, or None for a key nobody defined."""
    cur.execute(f"select {_DEF_COLS} from attribute_def where key = %s", (key,))  # noqa: S608
    row = cur.fetchone()
    if row is None:
        return None
    d = AttributeDef(*row)
    d.choices = _choices(cur, [key]).get(key)
    return d


def typed_value(d: AttributeDef | None, value: Any) -> Any:
    """`value` as the key's definition types it; a key with a standard list
    takes one of its values, in the list's own spelling. A key nobody defined
    is a number if it reads as one, else text. Raises ValueError."""
    if d is None:
        try:
            return _coerce("number", value) if value is not None else None
        except ValueError:
            return _coerce("text", value)
    typed = _coerce(d.datatype, value)
    if typed is not None and d.choices:
        match = next((c for c in d.choices if c.lower() == str(typed).lower()), None)
        if match is None:
            shown = ", ".join(d.choices[:3]) + ("…" if len(d.choices) > 3 else "")
            raise ValueError(f"not one of the {len(d.choices)} standard values ({shown})")
        typed = match
    return typed


# what a design schedule writes that means something else elsewhere: to a BACnet
# device "tons" is a mass, so it is not a spelling on the unit list. Read only
# for a fact that is itself a power.
_SCHEDULE_SPELLINGS = {"power": {"ton": "tonref", "tons": "tonref"}}


def fact_unit(cur: psycopg.Cursor, d: AttributeDef | None, unit: str | None) -> str | None:
    """The unit a value of this fact is recorded in (0.49.0): the one given, in
    the unit list's own spelling, else the fact's. A fact whose own unit is on
    the list takes another unit of the same kind (kW for tons, L/s for cfm)
    and no other, so a number is never kept under a unit that cannot be its.
    A fact with no unit, or a key nobody defined, keeps what was given.
    Raises ValueError."""
    given = (unit or "").strip() or None
    if d is not None and not d.unit and d.quantity_kind and given:
        raise ValueError(f"{d.label} is a ratio and has no unit")
    if d is None or not d.unit:
        return given
    if given is None:
        return d.unit
    cur.execute(
        "select u.symbol, u.quantity from unit u where u.symbol = resolve_unit(%s)", (d.unit,)
    )
    own = cur.fetchone()
    if own is None:  # the fact's unit is the site's own word: nothing to hold another against
        return given
    given = _SCHEDULE_SPELLINGS.get(own[1], {}).get(given.lower(), given)
    cur.execute(
        "select u.symbol, u.quantity from unit u where u.symbol = resolve_unit(%s)", (given,)
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"{given!r} is not a unit Plenum knows ({d.label} is in {own[0]})")
    if row[1] != own[1]:
        raise ValueError(
            f"{row[0]} is a unit of {row[1]}, and {d.label} is a {own[1]} (in {own[0]})"
        )
    return row[0]


def equipment_defs(cur: psycopg.Cursor) -> list[AttributeDef]:
    """Every key that applies to equipment of some class: brick:Equipment's
    own, and any an owner defined for a class of equipment."""
    cur.execute(
        f"select {_DEF_COLS} from attribute_def d where exists ("  # noqa: S608
        """
            with recursive up as (
                select b.iri from brick_class b where b.curie = any(d.applies_to)
                union
                select s.parent_iri from brick_subclass s join up on up.iri = s.class_iri
            )
            select 1 from up join brick_class e on e.iri = up.iri
            where e.curie = 'brick:Equipment'
        ) order by grp, ordinal, key"""
    )
    defs = [AttributeDef(*row) for row in cur.fetchall()]
    choices = _choices(cur, [d.key for d in defs])
    for d in defs:
        d.choices = choices.get(d.key)
    return defs


def set_attribute(
    conn: psycopg.Connection,
    target: str,
    key: str,
    value: Any,
    unit: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Record a fact the operator knows. A standard key is typed by its
    definition; any other key is stored as given (text, or a number if it
    parses as one). An empty value clears the operator's row instead."""
    key = key.strip()
    result = EditResult(action="set_attribute")
    if not key:
        result.problems.append("key is empty")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        eid, name, curie = _target(cur, target)
        result.target = Sample(eid, name, curie)
        d = def_for(cur, key)
        try:
            typed = typed_value(d, value)
        except ValueError as exc:
            result.problems.append(f"{key}: {exc}")
            return _finish(conn, result, commit)
        try:
            unit = fact_unit(cur, d, unit)
        except ValueError as exc:
            result.problems.append(f"{key}: {exc}")
            return _finish(conn, result, commit)
        cur.execute(
            "select value, unit from attribute where entity_id = %s and key = %s "
            "and source_system = %s",
            (eid, key, OPERATOR),
        )
        prev = cur.fetchone()
        result.before = {"value": prev[0], "unit": prev[1]} if prev else {}
        if typed is None:
            if prev is None:
                result.problems.append(f"{key} has no operator value to clear")
                return _finish(conn, result, commit)
            cur.execute(
                "delete from attribute where entity_id = %s and key = %s and source_system = %s",
                (eid, key, OPERATOR),
            )
            result.action = "clear_attribute"
            result.after = {}
            _log(cur, eid, "clear_attribute", {key: result.before}, {}, by, note)
            return _finish(conn, result, commit)
        if d is not None and d.grp == "design" and curie:
            mine = set(_ancestors_curies(cur, curie)) | {curie}
            if not mine & set(d.applies_to) or mine & set(d.not_for):
                result.notes.append(
                    f"{d.label} is a design fact of {', '.join(d.applies_to)}, which {name} "
                    "is not: recorded all the same, and not shown as one of its fields"
                )
        result.after = {"value": typed, "unit": unit}
        if prev and prev[0] == typed and prev[1] == unit:
            result.problems.append("unchanged")
            return _finish(conn, result, commit)
        cur.execute(
            """
            insert into attribute
                (entity_id, key, value, unit, source_system, source_ref, confidence, recorded_by)
            values (%s, %s, %s::jsonb, %s, %s, 'operator', 1.0, %s)
            on conflict (entity_id, key, source_system) do update
                set value = excluded.value, unit = excluded.unit,
                    observed_at = now(), recorded_by = excluded.recorded_by
            """,
            (eid, key, json.dumps(typed), unit, OPERATOR, by),
        )
        _log(cur, eid, "set_attribute", {key: result.before}, {key: result.after}, by, note)
    return _finish(conn, result, commit)


def clear_attribute(
    conn: psycopg.Connection,
    target: str,
    key: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Drop the operator's value for a key; a source's value, if any, shows again."""
    return set_attribute(conn, target, key, None, by=by, note=note, commit=commit)


def define_attribute(
    conn: psycopg.Connection,
    key: str,
    label: str,
    applies_to: list[str],
    datatype: str = "text",
    unit: str | None = None,
    haystack_tag: str | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Add a key to the owner's standard set, so every location or equipment
    of those classes shows it as a field (`brick:Equipment` for every
    equipment, or one class of it). Keys are snake_case; a Haystack tag can
    be given so the Haystack export carries it."""
    key = key.strip().lower().replace(" ", "_").replace("-", "_")
    result = EditResult(action="define_attribute")
    if not key or not key.replace("_", "").isalnum():
        result.problems.append("key must be letters, digits and underscores")
        return _finish(conn, result, commit)
    if datatype not in ("text", "number", "integer", "boolean"):
        result.problems.append(f"unknown datatype {datatype!r}")
        return _finish(conn, result, commit)
    with conn.cursor() as cur:
        for c in applies_to:
            cur.execute("select 1 from brick_class where curie = %s", (c,))
            if cur.fetchone() is None:
                result.problems.append(f"unknown class: {c}")
        if not applies_to:
            result.problems.append("applies_to is empty")
        cur.execute("select origin from attribute_def where key = %s", (key,))
        row = cur.fetchone()
        if row:
            result.problems.append(
                f"{key} is already defined" + (" by Plenum" if row[0] == "plenum" else "")
            )
        if not result.ok:
            return _finish(conn, result, commit)
        result.after = {
            "key": key,
            "label": label.strip() or key,
            "datatype": datatype,
            "unit": unit,
            "applies_to": applies_to,
            "haystack_tag": haystack_tag,
        }
        cur.execute(
            "insert into attribute_def (key, label, datatype, unit, applies_to, haystack_tag, "
            "grp, ordinal, origin) values (%s, %s, %s, %s, %s, %s, 'owner', 200, 'operator')",
            (key, label.strip() or key, datatype, unit, applies_to, haystack_tag),
        )
    return _finish(conn, result, commit)


@dataclass
class SiteFact:
    """A fact the site defined for itself (0.45.0): a design fact, say."""

    key: str
    label: str
    datatype: str
    unit: str | None
    applies_to: list[dict[str, str]]  # [{curie, label}]: the classes it is a field of
    values: int  # how many things have a value for it
    created_at: Any = None


@dataclass
class SiteFactsResult(Result):
    """Every fact the site defined (origin not Plenum's), by class."""

    facts: list[SiteFact] = field(default_factory=list)


def site_facts(conn: psycopg.Connection) -> SiteFactsResult:
    """The facts this site defined for itself, with the classes each is a
    field of and how many values each has: one place to review them, and to
    remove one defined by mistake (`remove_attribute_def`). Plenum's own keys
    are not listed: they are `attribute_defs`."""
    result = SiteFactsResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select d.key, d.label, d.datatype, d.unit, d.applies_to, d.created_at,
                   (select count(distinct a.entity_id) from attribute a where a.key = d.key)
            from attribute_def d where d.origin <> 'plenum'
            order by d.applies_to, d.label, d.key
            """
        )
        rows = cur.fetchall()
        curies = sorted({c for r in rows for c in r[4]})
        cur.execute(
            "select curie, coalesce(label, replace(local_name, '_', ' ')) from brick_class "
            "where curie = any(%s)",
            (curies,),
        )
        labels = dict(cur.fetchall())
        for key, label, datatype, unit, applies, created, values in rows:
            result.facts.append(
                SiteFact(
                    key,
                    label,
                    datatype,
                    unit,
                    [{"curie": c, "label": labels.get(c, c)} for c in applies],
                    values,
                    created,
                )
            )
    conn.rollback()
    return result


def remove_attribute_def(
    conn: psycopg.Connection,
    key: str,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
) -> EditResult:
    """Take away a fact the site defined, when it was a mistake (0.45.0). It
    stops being a field of its classes. Values already recorded for it are
    kept, as facts nobody defined (shown under the other facts, published
    and exported as before), so nothing typed is lost; clear them one by one
    if they are wrong too. The dry run says how many there are. Plenum's own
    keys cannot be removed."""
    key = key.strip()
    result = EditResult(action="remove_attribute_def")
    with conn.cursor() as cur:
        d = def_for(cur, key)
        if d is None:
            result.problems.append(f"no fact {key!r} is defined")
            return _finish(conn, result, commit)
        if d.origin == "plenum":
            result.problems.append(f"{key} is one of Plenum's standard facts: it cannot be removed")
            return _finish(conn, result, commit)
        cur.execute("select count(distinct entity_id) from attribute where key = %s", (key,))
        things = cur.fetchone()[0]
        result.before = {
            "key": d.key,
            "label": d.label,
            "datatype": d.datatype,
            "unit": d.unit,
            "applies_to": d.applies_to,
            "values": things,
        }
        result.after = {}
        if things:
            result.notes.append(
                f"{things} thing{'s' if things != 1 else ''} ha{'ve' if things != 1 else 's'} "
                f"a value for {d.label}: kept, shown under the other facts"
            )
        cur.execute("delete from attribute_choice where key = %s", (key,))
        cur.execute("delete from attribute_def where key = %s", (key,))
    return _finish(conn, result, commit)
