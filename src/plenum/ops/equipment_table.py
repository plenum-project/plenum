"""Equipment from a table (0.11.3; decisions 2026-11-11).

One piece of equipment at a time is right for a plant and wrong for two
hundred terminal units. This reads a whole table — a file, or rows given
inline — and builds every row in one transaction: the equipment, what it is
a part of, what feeds it, the loops it is on, the rooms it feeds, its
Historian ID, and its exhaust partner where it has one.

- **A row is an equipment.** `name` and `type` are needed; everything else
  is optional. A cell that names several things separates them with `;`.
- **A type is answered once.** The `type` column says what the owner calls
  it ("VAV", "ASHP"). Each distinct value is resolved to a class — by the
  caller's `types` map, by what was answered before, or because it already
  is a class name. What is left is listed once, with how many rows say it,
  never asked per row. An answer given in `types` is remembered.
- **Names are local to their building.** A reference (`fed_by`, a loop, a
  room) is looked up among the file's own rows first, then in the row's
  building, then everywhere — where a name that matches several is refused,
  not guessed.
- **A supply box and its exhaust box are two equipment.** `exhaust_name`
  (or `exhaust_prefixes`: VAV- becomes EAV-) makes the partner in the same
  row: the rooms the supply box feeds feed the exhaust box, which feeds
  what `exhaust_feeds` names.
- **A fact is a column.** A column headed with a fact's key or its label
  (`model_number`, "Manufacturer", "Asset tag": the keys `attribute_defs`
  lists for equipment) is recorded on the row's equipment (0.17.9), typed by
  its definition and under the `source` the table is said to come from (the
  operator's word when none is given). An exhaust partner that has facts of
  its own is given a row of its own.
- **Whole or not at all.** A dry run reports every row against the whole
  table. Nothing is written while any row has a problem or any type is
  unanswered.
- **Run again safely.** A row whose equipment already exists in that
  building is not made twice: missing links and a missing Historian ID are
  added, a different class or Historian ID is a problem. A fact is set, or
  changed to what the table now says.
"""

from __future__ import annotations

import csv
import json
import re
import secrets
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.ops.attributes import (
    AttributeDef,
    _ancestors_curies,
    equipment_defs,
    fact_unit,
    typed_value,
)
from plenum.ops.edit import OPERATOR, Ambiguous, _log
from plenum.ops.mechanical import (
    _COLL,
    _EQ,
    _EQ_OR_LOC,
    _LOOPS,
    HISTORIAN,
    PART,
    PARTS,
    _buildings,
    _class,
    _reaches,
    _resolve,
    part_predicate,
)
from plenum.ops.results import Count, Result

ALIAS_KIND = "equipment_class"
MAX_ROWS = 20000
MAX_ID = 100

# canonical column -> the headers that mean it (compared lower-case, with
# spaces for _ and -). A caller's `columns` overrules these.
HEADERS: dict[str, tuple[str, ...]] = {
    "name": ("name", "equipment", "equipment name", "equip", "tag"),
    "type": ("type", "class", "brick class", "equipment type", "kind"),
    "historian_id": ("historian id", "historian", "historian ref", "ref", "record id"),
    "located_in": ("located in", "building", "location", "building name"),
    "part_of": ("part of", "parent", "plant"),
    "fed_by": ("fed by", "source", "upstream", "ahu", "served by"),
    "on": ("on", "loops", "loop"),
    "feeds": ("feeds", "rooms", "room", "serves", "spaces", "space"),
    "exhaust_name": ("exhaust name", "exhaust", "exhaust box", "exhaust valve"),
    "exhaust_type": ("exhaust type", "exhaust class"),
    "exhaust_feeds": ("exhaust feeds", "exhaust to", "exhaust fan"),
    "exhaust_historian_id": ("exhaust historian id", "exhaust historian"),
}
COLUMNS = tuple(HEADERS)
MULTI = ("fed_by", "on", "feeds", "exhaust_feeds")
_SPLIT = re.compile(r"[;\n]")

TEMPLATE = (
    "name,type,historian_id,located_in,part_of,fed_by,on,feeds,"
    "exhaust_name,exhaust_type,exhaust_feeds\n"
    "AHU-1,Air Handling Unit,,Main Building,,Chiller Plant,Chilled Water Loop;Hot Water Loop,,,,\n"
    "VAV-101,Variable Air Volume Box With Reheat,,Main Building,,AHU-1,"
    "Hot Water Loop,101;102,EAV-101,Variable Air Volume Box,EF-1\n"
)


@dataclass
class RowResult:
    row: int  # 1 is the first data row
    name: str
    status: str = "created"  # created | updated | unchanged | problem
    type: str | None = None  # the class it resolved to
    building: str | None = None
    links: int = 0  # links this row adds
    historian_id: str | None = None
    exhaust: str | None = None  # its exhaust partner, if the row makes or finds one
    attributes: int = 0  # facts this row sets or changes
    problems: list[str] = field(default_factory=list)


@dataclass
class UnresolvedType:
    value: str  # what the table says
    rows: int  # how many rows say it
    candidates: list[dict[str, Any]] = field(default_factory=list)  # classes it might mean


@dataclass
class EquipmentImportResult(Result):
    """What the table would build, or did. Every count is against the whole
    table; `rows` is a page of it (problem rows first)."""

    committed: bool = False
    plan: str | None = None  # commit this id to build exactly what this dry run read
    source_ref: str | None = None
    columns: dict[str, str] = field(default_factory=dict)  # canonical -> the header used
    attribute_columns: dict[str, str] = field(default_factory=dict)  # fact key -> the header used
    attribute_units: dict[str, str] = field(default_factory=dict)  # fact key -> its header's unit
    source: str | None = None  # where the table's facts are said to come from
    ignored_columns: list[str] = field(default_factory=list)
    table_rows: int = 0
    ready: Count = field(default_factory=lambda: Count(0, 0))  # rows with no problem
    created: int = 0  # rows whose equipment is new
    updated: int = 0  # rows that add to an equipment already there
    unchanged: int = 0
    exhaust_created: int = 0  # exhaust partners made (not rows)
    links: int = 0
    historian_ids: int = 0
    attributes: int = 0  # facts set or changed
    by_type: dict[str, int] = field(default_factory=dict)  # class -> equipment it makes
    unresolved_types: list[UnresolvedType] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # about the table as a whole
    notes: list[str] = field(default_factory=list)
    rows: list[RowResult] = field(default_factory=list)
    rows_shown: Count = field(default_factory=lambda: Count(0, 0))

    @property
    def ok(self) -> bool:
        return not self.problems and not self.unresolved_types and self.ready.gap == 0


def _norm(header: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_\-]+", " ", header.strip().lower()))


# "Design airflow (L/s)", "design_flow [gal/min]": a fact's header that says its unit
_WITH_UNIT = re.compile(r"^(.*\S)\s*[(\[]\s*([^()\[\]]+?)\s*[)\]]$")


def _read(file: str | Path) -> tuple[list[str], list[dict[str, str]]]:
    """A CSV (comma, or tab when the header has tabs and no comma) or an
    .xlsx's first sheet -> the header and one dict per row, cells as text."""
    path = Path(file)
    if not path.is_file():
        raise FileNotFoundError(f"no file at {path}")
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        try:
            import openpyxl
        except ImportError as exc:  # optional, as for register lists
            raise ValueError("reading a spreadsheet needs openpyxl; save it as CSV") from exc
        sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
        table = [
            ["" if c is None else str(c) for c in r] for r in sheet.iter_rows(values_only=True)
        ]
    else:
        raw = path.read_bytes()
        text = raw.decode("utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8", "replace")
        lines = text.splitlines()
        first = next((ln for ln in lines if ln.strip()), "")
        delimiter = "\t" if "\t" in first and "," not in first else ","
        table = list(csv.reader(lines, delimiter=delimiter))
    table = [r for r in table if any(c.strip() for c in r)]
    if not table:
        raise ValueError(f"{path.name}: empty file")
    header = [c.strip() for c in table[0]]
    rows = [
        {h: (r[i].strip() if i < len(r) else "") for i, h in enumerate(header) if h}
        for r in table[1:]
    ]
    return [h for h in header if h], rows


def _map_columns(
    header: list[str],
    columns: dict[str, str] | None,
    result: EquipmentImportResult,
    defs: dict[str, AttributeDef] | None = None,
) -> dict[str, str]:
    """canonical column -> the header that is it. A header that is a fact's
    key or label (or is named as one in `columns`) goes to
    `result.attribute_columns` instead."""
    by_norm = {_norm(h): h for h in reversed(header)}
    defs = defs or {}
    mapping: dict[str, str] = {}
    facts: dict[str, str] = {}
    for col, given in (columns or {}).items():
        if col not in COLUMNS and col not in defs:
            result.problems.append(
                f"columns: {col!r} is not one of {', '.join(COLUMNS)}, nor a fact's key "
                "(attribute_defs lists them)"
            )
        elif given not in header and _norm(given) not in by_norm:
            result.problems.append(f"columns: the table has no column {given!r}")
        else:
            used = given if given in header else by_norm[_norm(given)]
            (mapping if col in COLUMNS else facts)[col] = used
    for col, names in HEADERS.items():
        if col in mapping:
            continue
        for candidate in (col, *names):
            if _norm(candidate) in by_norm and by_norm[_norm(candidate)] not in mapping.values():
                mapping[col] = by_norm[_norm(candidate)]
                break
    taken = set(mapping.values()) | set(facts.values())
    # a header that ends with a unit in brackets is the fact before the brackets, in that unit
    with_unit: dict[str, tuple[str, str]] = {}
    for h in reversed(header):
        m = _WITH_UNIT.match(h)
        if m and _norm(h) not in {_norm(c) for d in defs.values() for c in (d.key, d.label)}:
            with_unit[_norm(m.group(1))] = (h, m.group(2))
    units: dict[str, str] = {}
    for key, h in facts.items():  # a column named in `columns` says its unit the same way
        m = _WITH_UNIT.match(h)
        if m and _norm(h) not in (_norm(key), _norm(defs[key].label)):
            units[key] = m.group(2)
    for key, d in defs.items():
        if key in facts:
            continue
        for candidate in (key, d.label):
            h = by_norm.get(_norm(candidate))
            unit = None
            if h is None or h in taken:
                h, unit = with_unit.get(_norm(candidate), (None, None))
            if h is not None and h not in taken:
                facts[key] = h
                taken.add(h)
                if unit:
                    units[key] = unit
                break
    result.attribute_units = units
    result.columns = mapping
    result.attribute_columns = facts
    result.ignored_columns = [h for h in header if h not in taken]
    return mapping


class _Types:
    """Each distinct `type` value resolved once: the caller's answer, an
    earlier answer, a class name, or a class label — else unanswered."""

    def __init__(self, cur: psycopg.Cursor, answers: dict[str, str] | None):
        self.cur = cur
        self.answers = {k.strip().lower(): v for k, v in (answers or {}).items()}
        self.done: dict[str, tuple[str, str] | None] = {}  # token -> (iri, curie)
        self.problems: dict[str, str] = {}  # token -> why the given answer is wrong
        self.to_remember: dict[str, str] = {}  # token -> curie

    def resolve(self, value: str) -> tuple[str, str] | None:
        token = value.strip().lower()
        if token in self.done:
            return self.done[token]
        found = self._find(value.strip(), token)
        self.done[token] = found
        return found

    def _find(self, value: str, token: str) -> tuple[str, str] | None:
        cur = self.cur
        if token in self.answers:
            try:
                iri, curie, _ = _class(cur, self.answers[token])
            except ValueError as exc:
                self.problems[token] = (
                    f"types: {value!r} is mapped to {self.answers[token]!r}: {exc}"
                )
                return None
            self.to_remember[token] = curie
            return iri, curie
        cur.execute(
            "select canonical from alias where kind = %s and scope = '' and token = %s "
            "and confirmations > rejections",
            (ALIAS_KIND, token),
        )
        row = cur.fetchone()
        for name in ([row[0].get("class")] if row else []) + [value, value.replace(" ", "_")]:
            if not name:
                continue
            try:
                iri, curie, _ = _class(cur, name)
                return iri, curie
            except ValueError:
                continue
        cur.execute(
            "select iri, curie from brick_class where kind = 'Equipment' and not deprecated "
            "and lower(coalesce(label, local_name)) = %s",
            (token,),
        )
        rows = cur.fetchall()
        return (rows[0][0], rows[0][1]) if len(rows) == 1 else None

    def candidates(self, value: str, limit: int = 5) -> list[dict[str, Any]]:
        """Classes the value might mean, to put in front of the operator:
        those whose name has the most of its words, shortest name first."""
        words = [w for w in _norm(value).split() if len(w) > 1]
        if not words:
            return []
        self.cur.execute(
            """
            select b.curie, coalesce(b.label, b.local_name), b.definition
            from brick_class b
            cross join lateral (
                select count(*) as hits from unnest(%s::text[]) w
                where lower(replace(coalesce(b.label, ''), '_', ' ')) like '%%' || w || '%%'
                   or lower(replace(b.local_name, '_', ' ')) like '%%' || w || '%%'
            ) m
            where b.kind = 'Equipment' and not b.deprecated and m.hits > 0
            order by m.hits desc, length(coalesce(b.label, b.local_name)), 2 limit %s
            """,
            (words, limit),
        )
        return [{"curie": c, "label": lb, "definition": d} for c, lb, d in self.cur.fetchall()]

    def remember(self) -> None:
        for token, curie in self.to_remember.items():
            self.cur.execute(
                """
                insert into alias (kind, scope, token, canonical, confirmations, last_confirmed_at)
                values (%s, '', %s, %s::jsonb, 1, now())
                on conflict (kind, scope, token) do update set
                    canonical = excluded.canonical,
                    confirmations = case when alias.canonical = excluded.canonical
                                         then alias.confirmations + 1 else 1 end,
                    rejections = case when alias.canonical = excluded.canonical
                                      then alias.rejections else 0 end,
                    last_confirmed_at = now()
                """,
                (ALIAS_KIND, token, json.dumps({"class": curie})),
            )


_IN_SCOPE = """
    select e.id::text, e.name, e.kind
    from entity e
    left join equipment q on q.id = e.id
    left join collection c on c.id = e.id
    where e.kind = any(%(kinds)s) and e.origin <> 'operator-removed'
      and (e.name = %(ref)s or e.id::text = %(ref)s
           or exists (select 1 from identifier i
                      where i.entity_id = e.id and i.external_id = %(ref)s))
      and (coalesce(q.location_id, c.location_id, e.id) = %(scope)s
           or coalesce(q.location_id, c.location_id, e.id) in
              (select location_id from location_ancestor where ancestor_id = %(scope)s))
"""


_SOURCE = re.compile(r"[a-z0-9][a-z0-9_\-]{0,62}")


class _Builder:
    def __init__(
        self,
        cur: psycopg.Cursor,
        by: str | None,
        note: str | None,
        source: str | None = None,
        source_ref: str | None = None,
    ):
        self.cur = cur
        self.by, self.note = by, note
        # where the table's facts come from: a named source, else the operator's word
        self.source, self.source_ref = source or OPERATOR, source_ref
        self.ancestors: dict[str, set[str]] = {}  # class curie -> it and its superclasses
        if source:
            cur.execute(
                "insert into source_system (code, label, kind) values (%s, %s, 'document') "
                "on conflict (code) do nothing",
                (source, source),
            )
        self.local: dict[tuple[str | None, str], str] = {}  # (scope, name) -> equipment id
        self.places: dict[str, tuple[str, str | None, str | None] | str] = {}
        self.made: set[str] = set()  # equipment ids this run inserted

    def place(self, ref: str) -> tuple[str, str | None, str | None]:
        """A location by name -> (its id, the id that scopes names, the
        building's name). Raises ValueError with the reason."""
        if ref not in self.places:
            try:
                loc_id, loc_name, _ = _resolve(self.cur, ref)
            except ValueError as exc:
                self.places[ref] = str(exc)
            else:
                building = _buildings(self.cur, {loc_id}).get(loc_id)
                self.places[ref] = (
                    loc_id,
                    building.id if building else loc_id,
                    building.name if building else loc_name,
                )
        found = self.places[ref]
        if isinstance(found, str):
            raise ValueError(found)
        return found

    def find(self, ref: str, scope: str | None, kinds: tuple[str, ...]) -> tuple[str, str]:
        """A reference -> (id, kind): among this table's rows, then in the
        row's building, then anywhere (an ambiguous name is refused)."""
        if "equipment" in kinds and (scope, ref.lower()) in self.local:
            return self.local[(scope, ref.lower())], "equipment"
        if scope:
            self.cur.execute(_IN_SCOPE, {"kinds": list(kinds), "ref": ref, "scope": scope})
            rows = self.cur.fetchall()
            if len(rows) == 1:
                return rows[0][0], rows[0][2]
            if len(rows) > 1:
                raise Ambiguous(f"{ref!r} matches {len(rows)} in that building: use an id")
        eid, _, _ = _resolve(self.cur, ref, kinds=kinds)
        self.cur.execute("select kind from entity where id = %s", (eid,))
        return eid, self.cur.fetchone()[0]

    def existing(self, name: str, scope: str | None) -> list[tuple[str, str]]:
        """Equipment of that name in that building -> [(id, curie)]."""
        if scope:
            self.cur.execute(
                "select x.id, b.curie from (" + _IN_SCOPE + ") x "  # noqa: S608
                "join entity e on e.id::text = x.id join brick_class b on b.iri = e.brick_class "
                "where x.name = %(ref)s",
                {"kinds": ["equipment"], "ref": name, "scope": scope},
            )
        else:
            self.cur.execute(
                "select e.id::text, b.curie from entity e "
                "join brick_class b on b.iri = e.brick_class "
                "where e.kind = 'equipment' and e.name = %s",
                (name,),
            )
        return self.cur.fetchall()

    def ensure(
        self,
        name: str,
        iri: str,
        curie: str,
        location_id: str | None,
        scope: str | None,
        problems: list[str],
    ) -> tuple[str | None, bool]:
        """The equipment of that name in that building, made if it is not
        there -> (id, made). A different class, or two of that name, is a
        problem and gives no id."""
        key = (scope, name.lower())
        if key in self.local:
            problems.append(f"{name} is in the table twice for that building")
            return None, False
        found = self.existing(name, scope)
        if len(found) > 1:
            problems.append(f"{len(found)} equipment are already named {name} there")
            return None, False
        if found:
            eid, has = found[0]
            if has != curie:
                problems.append(
                    f"{name} is already there as {has}, not {curie}: change it on the "
                    "equipment, or the table"
                )
                return None, False
            self.local[key] = eid
            return eid, False
        self.cur.execute(
            "insert into entity (kind, brick_class, name, origin, name_origin) "
            "values ('equipment', %s, %s, 'operator', 'operator') returning id::text",
            (iri, name),
        )
        eid = self.cur.fetchone()[0]
        self.cur.execute(
            "insert into equipment (id, location_id) values (%s, %s)", (eid, location_id)
        )
        _log(
            self.cur,
            eid,
            "create",
            {},
            {"name": name, "class": curie, "location_id": location_id},
            self.by,
            self.note,
        )
        self.local[key] = eid
        self.made.add(eid)
        return eid, True

    def link(self, subject: str, predicate: str, obj: str) -> bool:
        said = [predicate]
        if predicate == PART:  # stored the way Brick says it for this subject
            said, predicate = list(PARTS), part_predicate(self.cur, subject)
        self.cur.execute(
            "select 1 from relationship where subject_id = %s and predicate = any(%s) "
            "and object_id = %s",
            (subject, said, obj),
        )
        if self.cur.fetchone():
            return False
        self.cur.execute(
            "insert into relationship (subject_id, predicate, object_id, source_system) "
            "values (%s, %s, %s, %s)",
            (subject, predicate, obj, OPERATOR),
        )
        return True

    def applies(self, d: AttributeDef, curie: str) -> bool:
        """Is this fact one for equipment of that class?"""
        if curie not in self.ancestors:
            self.ancestors[curie] = set(_ancestors_curies(self.cur, curie)) | {curie}
        mine = self.ancestors[curie]
        return bool(mine & set(d.applies_to)) and not mine & set(d.not_for)

    def fact(self, eid: str, key: str, value: Any, unit: str | None) -> bool:
        """Record a fact from this table's source -> was it new or changed?"""
        self.cur.execute(
            "select value, unit from attribute where entity_id = %s and key = %s "
            "and source_system = %s",
            (eid, key, self.source),
        )
        prev = self.cur.fetchone()
        if prev and prev[0] == value and prev[1] == unit:
            return False
        self.cur.execute(
            """
            insert into attribute
                (entity_id, key, value, unit, source_system, source_ref, confidence, recorded_by)
            values (%s, %s, %s::jsonb, %s, %s, %s, 1.0, %s)
            on conflict (entity_id, key, source_system) do update
                set value = excluded.value, unit = excluded.unit,
                    source_ref = excluded.source_ref, observed_at = now(),
                    recorded_by = excluded.recorded_by
            """,
            (
                eid,
                key,
                json.dumps(value),
                unit,
                self.source,
                self.source_ref or self.source,
                self.by,
            ),
        )
        if eid not in self.made:  # a new equipment's facts are part of its `create`
            _log(
                self.cur,
                eid,
                "set_attribute",
                {key: {"value": prev[0], "unit": prev[1]} if prev else {}},
                {key: {"value": value, "unit": unit, "source": self.source}},
                self.by,
                self.note,
            )
        return True

    def historian(self, eid: str, name: str, value: str, problems: list[str]) -> bool:
        if len(value) > MAX_ID:
            problems.append(f"a Historian ID is at most {MAX_ID} characters")
            return False
        self.cur.execute(
            "select external_id from identifier where entity_id = %s and source_system = %s",
            (eid, HISTORIAN),
        )
        row = self.cur.fetchone()
        if row:
            if row[0] != value:
                problems.append(f"{name} already has Historian ID {row[0]}, not {value}")
            return False
        self.cur.execute(
            "select e.name from identifier i join entity e on e.id = i.entity_id "
            "where i.source_system = %s and i.external_id = %s",
            (HISTORIAN, value),
        )
        taken = self.cur.fetchone()
        if taken:
            problems.append(f"Historian ID {value} is already on {taken[0]}")
            return False
        self.cur.execute(
            "insert into identifier (entity_id, source_system, external_id) values (%s, %s, %s)",
            (eid, HISTORIAN, value),
        )
        return True


def _exhaust_name(name: str, prefixes: dict[str, str]) -> str | None:
    for old, new in sorted(prefixes.items(), key=lambda kv: -len(kv[0])):
        if old and name.lower().startswith(old.lower()):
            return new + name[len(old) :]
    return None


PLAN_KIND = "equipment_table"
PLAN_HOURS = 24
_READING = ("columns", "types", "defaults", "exhaust_prefixes")


def _load_plan(cur: psycopg.Cursor, plan: str, kind: str = PLAN_KIND) -> dict[str, Any]:
    cur.execute(
        "select payload, expires_at < now(), committed_at from import_plan "
        "where id = %s and kind = %s",
        (plan.strip(), kind),
    )
    row = cur.fetchone()
    if row is None:
        raise ValueError(f"no plan {plan!r}: run the table again without commit")
    payload, expired, committed_at = row
    if committed_at is not None:
        raise ValueError(f"plan {plan} was already built ({committed_at:%Y-%m-%d %H:%M})")
    if expired:
        raise ValueError(
            f"plan {plan} is more than {PLAN_HOURS} hours old: run the table again without commit"
        )
    return payload


def _save_plan(
    conn: psycopg.Connection,
    plan: str | None,
    payload: dict[str, Any],
    by: str | None,
    kind: str = PLAN_KIND,
) -> str:
    """Keep what a dry run read, under a new id or the one it came in on.
    Its own transaction: the dry run itself has been rolled back."""
    with conn.cursor() as cur:
        cur.execute("delete from import_plan where expires_at < now() - interval '7 days'")
        if plan is None:
            plan = "p-" + secrets.token_hex(4)
            cur.execute(
                "insert into import_plan (id, kind, payload, created_by, expires_at) "
                "values (%s, %s, %s, %s, now() + make_interval(hours => %s))",
                (plan, kind, json.dumps(payload), by or OPERATOR, PLAN_HOURS),
            )
        else:
            cur.execute(
                "update import_plan set payload = %s where id = %s", (json.dumps(payload), plan)
            )
    conn.commit()
    return plan


def import_equipment(
    conn: psycopg.Connection,
    file: str | Path | None = None,
    rows: list[dict[str, Any]] | None = None,
    columns: dict[str, str] | None = None,
    types: dict[str, str] | None = None,
    defaults: dict[str, str] | None = None,
    exhaust_prefixes: dict[str, str] | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    show: int = 25,
    offset: int = 0,
    plan: str | None = None,
    source: str | None = None,
) -> EquipmentImportResult:
    """Build equipment from a table: `file` (CSV or .xlsx) or `rows` (a list
    of {column: value}). Dry run unless `commit`.

    Columns: name, type, historian_id, located_in, part_of, fed_by, on,
    feeds, exhaust_name, exhaust_type, exhaust_feeds, exhaust_historian_id —
    found by header (`columns` = {column: header} for any that are named
    otherwise). `fed_by`, `on`, `feeds` and `exhaust_feeds` take several
    values separated by `;`.

    Any other column headed with a fact's key or label (`model_number`,
    "Manufacturer"; `attribute_defs('brick:Equipment')` lists them) is
    recorded on the row's equipment; `columns` may name one too
    ({"model_number": "Model #"}), and `defaults` may give one for every row.
    `source` names where the table's facts come from (a short code: "cmms",
    "tab-report-2015"), and they are recorded as that source's; without it
    they are the operator's word.

    `types` answers what a `type` value means ({"VAV": "brick:…"}), once for
    every row that says it. `defaults` fills blank cells ({"located_in":
    "Main Building", "exhaust_type": "…"}). `exhaust_prefixes` names each
    row's exhaust partner from its own name ({"VAV-": "EAV-"}).

    A dry run keeps the table as a plan and returns its id. `plan` instead of
    `file` or `rows` works on that copy: with `commit` it builds what was
    shown, as it was read; without, `columns`, `types`, `defaults` and
    `exhaust_prefixes` add to how it is read and it is shown again.

    Nothing is written unless every row is clean. `rows` in the result is a
    page (`show`, `offset`), problem rows first; the counts are the whole
    table."""
    result = EquipmentImportResult()
    given = sum(x is not None for x in (file, rows, plan))
    if given != 1:
        result.problems.append("give a file, rows or a plan, one of them")
        return result
    reading = {
        "columns": columns,
        "types": types,
        "defaults": defaults,
        "exhaust_prefixes": exhaust_prefixes,
    }
    try:
        if plan is not None:
            plan = plan.strip()
            changed = [k for k in _READING if reading[k]] + (["source"] if source else [])
            if commit and changed:
                raise ValueError(
                    f"a plan is built as it was shown: run it without commit to change "
                    f"{', '.join(changed)}, read the result, then commit"
                )
            with conn.cursor() as cur:
                kept = _load_plan(cur, plan)
            conn.rollback()
            header, data = kept["header"], kept["rows"]
            result.source_ref = kept.get("source_ref")
            source = source or kept.get("source")
            for k in _READING:
                reading[k] = {**(kept.get(k) or {}), **(reading[k] or {})}
        elif file is not None:
            header, data = _read(file)
            result.source_ref = Path(file).name
        else:
            data = [
                {str(k): "" if v is None else str(v).strip() for k, v in r.items()} for r in rows
            ]
            header = list(dict.fromkeys(k for r in data for k in r))
    except (OSError, ValueError) as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    result.plan = plan
    source = (source or "").strip().lower() or None
    if source is not None and (source == OPERATOR or not _SOURCE.fullmatch(source)):
        result.problems.append(
            "source is a short code for where the facts come from: lower-case letters, "
            "digits, - and _ (cmms, tab-report-2015)"
        )
        return result
    result.source = source
    _build(conn, result, header, data, reading, by, note, commit, show, offset)
    if result.committed:
        return result
    if data and len(data) <= MAX_ROWS:
        payload = {
            "header": header,
            "rows": data,
            "source_ref": result.source_ref,
            "source": source,
            **{k: {str(a): str(b) for a, b in (reading[k] or {}).items()} for k in _READING},
        }
        result.plan = _save_plan(conn, plan, payload, by)
        if result.ok:
            result.notes.append(
                f"to build this, commit plan {result.plan} (no need to send the table again); "
                f"it lasts {PLAN_HOURS} hours"
            )
        else:
            result.notes.append(
                f"the table is kept as plan {result.plan}: answer what is missing with it "
                "instead of sending the table again"
            )
    return result


def _build(
    conn: psycopg.Connection,
    result: EquipmentImportResult,
    header: list[str],
    data: list[dict[str, str]],
    reading: dict[str, dict[str, str] | None],
    by: str | None,
    note: str | None,
    commit: bool,
    show: int,
    offset: int,
) -> EquipmentImportResult:
    columns, types = reading["columns"], reading["types"]
    defaults, exhaust_prefixes = reading["defaults"], reading["exhaust_prefixes"]
    plan = result.plan
    result.table_rows = len(data)
    if not data:
        result.problems.append("the table has no rows")
    if len(data) > MAX_ROWS:
        result.problems.append(f"{len(data)} rows: at most {MAX_ROWS} in one table")
    with conn.cursor() as cur:
        defs = {d.key: d for d in equipment_defs(cur)}
    conn.rollback()
    mapping = _map_columns(header, columns, result, defs)
    facts = dict(result.attribute_columns)  # fact key -> header
    units = dict(result.attribute_units)  # fact key -> the unit its header gives
    fill = {}
    for col, value in (defaults or {}).items():
        if col not in COLUMNS and col not in defs:
            result.problems.append(
                f"defaults: {col!r} is not one of {', '.join(COLUMNS)}, nor a fact's key"
            )
        else:
            fill[col] = str(value).strip()
    if "name" not in mapping:
        result.problems.append(
            "no name column: say which with columns={'name': '<header>'}; "
            f"the table's columns are {', '.join(header) or '(none)'}"
        )
    if "type" not in mapping and "type" not in fill:
        result.problems.append(
            "no type column: say which with columns={'type': '<header>'}, or give one type "
            "for every row with defaults={'type': '<class>'}"
        )
    if result.problems:
        return result

    def cell(row: dict[str, str], col: str) -> str:
        at = mapping.get(col) or facts.get(col)
        value = row.get(at, "") if at else ""
        return value or fill.get(col, "")

    fact_keys = [k for k in defs if k in facts or k in fill]

    def cells(row: dict[str, str], col: str) -> list[str]:
        return list(dict.fromkeys(v.strip() for v in _SPLIT.split(cell(row, col)) if v.strip()))

    prefixes = exhaust_prefixes or {}
    out = [RowResult(row=i + 1, name=cell(r, "name")) for i, r in enumerate(data)]
    made_by_class: Counter[str] = Counter()
    on_system: dict[str, str] = {}  # the systems rows were put on directly, by id
    try:
        with conn.cursor() as cur:
            types_ = _Types(cur, types)
            build = _Builder(cur, by, note, result.source, result.source_ref)
            unanswered: Counter[str] = Counter()
            ids: list[tuple[str | None, str | None, str | None]] = []  # eid, exhaust id, scope

            # pass 1: every equipment, so rows can name one another in any order
            for row, rr in zip(data, out, strict=True):
                eid = xid = scope = location_id = None
                if not rr.name:
                    rr.problems.append("no name")
                value = cell(row, "type")
                klass = types_.resolve(value) if value else None
                if not value:
                    rr.problems.append("no type")
                elif klass is None:
                    token = value.strip().lower()
                    if token in types_.problems:
                        rr.problems.append(types_.problems[token])
                    else:
                        unanswered[value.strip()] += 1
                        rr.problems.append(f"type {value!r} is not answered")
                else:
                    rr.type = klass[1]
                where = cell(row, "located_in")
                if where:
                    try:
                        location_id, scope, rr.building = build.place(where)
                    except ValueError as exc:
                        rr.problems.append(f"located_in: {exc}")
                xname = cell(row, "exhaust_name") or (_exhaust_name(rr.name, prefixes) or "")
                xclass = None
                if xname:
                    xvalue = cell(row, "exhaust_type")
                    xclass = types_.resolve(xvalue) if xvalue else None
                    if not xvalue:
                        rr.problems.append(
                            f"exhaust partner {xname} has no type: add an exhaust_type column "
                            "or defaults={'exhaust_type': '<class>'}"
                        )
                    elif xclass is None:
                        unanswered[xvalue.strip()] += 1
                        rr.problems.append(f"exhaust type {xvalue!r} is not answered")
                    rr.exhaust = xname
                if not rr.problems and klass:
                    eid, made = build.ensure(
                        rr.name, klass[0], klass[1], location_id, scope, rr.problems
                    )
                    if made:
                        made_by_class[klass[1]] += 1
                    else:
                        rr.status = "unchanged"
                    if eid and xname and xclass:
                        xid, xmade = build.ensure(
                            xname, xclass[0], xclass[1], location_id, scope, rr.problems
                        )
                        if xmade:
                            made_by_class[xclass[1]] += 1
                            result.exhaust_created += 1
                ids.append((eid, xid, scope))

            # pass 2: what each is part of, fed by, on, and feeds
            for row, rr, (eid, xid, scope) in zip(data, out, ids, strict=True):
                if eid is None or rr.problems:
                    continue
                added = 0
                changed = False  # something other than a link was added to one already there

                def target(ref, kinds, what, rr=rr, scope=scope):
                    try:
                        return build.find(ref, scope, kinds)
                    except ValueError as exc:
                        rr.problems.append(f"{what}: {exc}")
                        return None

                parent = cell(row, "part_of")
                if parent:
                    found = target(parent, _EQ, "part_of")
                    if found and found[0] == eid:
                        rr.problems.append(f"{rr.name} cannot be a part of itself")
                    elif found:
                        cur.execute(
                            "select e.id::text, e.name from relationship r "
                            "join entity e on e.id = r.subject_id "
                            "where r.predicate = any(%s) and r.object_id = %s "
                            "and e.kind = 'equipment'",
                            (list(PARTS), eid),
                        )
                        whole = cur.fetchone()
                        if whole and whole[0] != found[0]:
                            rr.problems.append(f"{rr.name} is already a part of {whole[1]}")
                        elif _reaches(cur, eid, found[0], "hasPart"):
                            rr.problems.append(f"{parent} is itself a part of {rr.name}")
                        else:
                            added += build.link(found[0], "hasPart", eid)
                for ref in cells(row, "fed_by"):
                    found = target(ref, _EQ_OR_LOC, "fed_by")
                    if found and found[0] == eid:
                        rr.problems.append(f"{rr.name} cannot feed itself")
                    elif found:
                        added += build.link(found[0], "feeds", eid)
                for ref in cells(row, "on"):
                    found = target(ref, _COLL, "on")
                    if found:
                        added += build.link(found[0], "hasPart", eid)
                        cur.execute(
                            f"select e.name, e.brick_class in ({_LOOPS}) from entity e "  # noqa: S608
                            "where e.id = %s",
                            (found[0],),
                        )
                        cname, is_loop = cur.fetchone()
                        if not is_loop:
                            on_system[found[0]] = cname
                rooms = []
                for ref in cells(row, "feeds"):
                    found = target(ref, _EQ_OR_LOC, "feeds")
                    if found and found[0] == eid:
                        rr.problems.append(f"{rr.name} cannot feed itself")
                    elif found:
                        added += build.link(eid, "feeds", found[0])
                        if found[1] == "location":
                            rooms.append(found[0])
                if xid:
                    for room in rooms:  # the rooms the supply box feeds feed the exhaust box
                        added += build.link(room, "feeds", xid)
                    for ref in cells(row, "exhaust_feeds"):
                        found = target(ref, _EQ, "exhaust_feeds")
                        if found and found[0] != xid:
                            added += build.link(xid, "feeds", found[0])
                    xhist = cell(row, "exhaust_historian_id")
                    if xhist and build.historian(xid, rr.exhaust or "", xhist, rr.problems):
                        result.historian_ids += 1
                for key in fact_keys:
                    raw = cell(row, key)
                    if not raw:
                        continue
                    d = defs[key]
                    if rr.type and not build.applies(d, rr.type):
                        rr.problems.append(
                            f"{d.label} ({key}) is not a fact for {rr.type}: it is defined "
                            f"for {', '.join(d.applies_to)}"
                        )
                        continue
                    try:
                        typed = typed_value(d, raw)
                    except ValueError as exc:
                        rr.problems.append(f"{key}: {exc}")
                        continue
                    try:
                        unit = fact_unit(build.cur, d, units.get(key))
                    except ValueError as exc:
                        rr.problems.append(f"{key}: {exc}")
                        continue
                    if typed is not None and build.fact(eid, key, typed, unit):
                        rr.attributes += 1
                        result.attributes += 1
                        changed = True
                hist = cell(row, "historian_id")
                if hist:
                    rr.historian_id = hist
                    if build.historian(eid, rr.name, hist, rr.problems):
                        result.historian_ids += 1
                        changed = True
                rr.links = added
                result.links += added
                if rr.status == "unchanged" and (added or changed or xid in build.made):
                    rr.status = "updated"

            for rr in out:
                if rr.problems:
                    rr.status = "problem"
            statuses = Counter(rr.status for rr in out)
            result.created = statuses["created"]
            result.updated = statuses["updated"]
            result.unchanged = statuses["unchanged"]
            result.ready = Count(len(out) - statuses["problem"], len(out))
            result.by_type = dict(sorted(made_by_class.items()))
            result.unresolved_types = [
                UnresolvedType(value, n, types_.candidates(value))
                for value, n in sorted(unanswered.items(), key=lambda kv: (-kv[1], kv[0]))
            ]
            if result.ignored_columns:
                result.notes.append("columns not used: " + ", ".join(result.ignored_columns))
            # The diagram draws one loop at a time: equipment on a system alone
            # is in the tree but in no drawing
            if on_system:
                result.notes.append(
                    f"equipment put on {', '.join(sorted(on_system.values()))} (a system, "
                    "not a loop): "
                    "the Mechanical diagram draws loops, so add a loop under the system "
                    "and put the equipment on it (the `on` column)"
                )
            if commit and result.ok:
                types_.remember()
                if plan is not None:
                    cur.execute(
                        "update import_plan set committed_at = now() "
                        "where id = %s and committed_at is null",
                        (plan,),
                    )
                    if cur.rowcount != 1:  # two commits of one plan at once
                        result.problems.append(f"plan {plan} was already built")
    except psycopg.Error:
        conn.rollback()
        raise
    if commit and result.ok:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
        if statuses["problem"] and not commit:
            result.notes.append("nothing is built while any row has a problem")
    ordered = sorted(out, key=lambda rr: (rr.status != "problem", rr.row))
    result.rows = ordered[max(0, offset) : max(0, offset) + max(0, show)]
    result.rows_shown = Count(len(result.rows), len(out))
    return result


def equipment_table_template() -> dict[str, Any]:
    """The table's columns, what each means, and a two-row example."""
    return {
        "csv": TEMPLATE,
        "columns": {
            "name": "the equipment's name, as it should read in the model (required)",
            "type": "what it is: a class (brick:AHU, or its label) or the owner's word for "
            "it, answered once (required)",
            "historian_id": "its record id in the system that holds its history today",
            "located_in": "its building (or a floor or room in it)",
            "part_of": "the equipment it is a part of (a chiller of a plant)",
            "fed_by": "what feeds it; several separated by ;",
            "on": "the loops it is on; several separated by ;",
            "feeds": "the rooms (or equipment) it feeds; several separated by ;",
            "exhaust_name": "its exhaust partner's name, where a supply box has one",
            "exhaust_type": "the partner's type",
            "exhaust_feeds": "what the partner feeds (the exhaust fan); several separated by ;",
            "exhaust_historian_id": "the partner's own Historian ID, if it has one",
            "(a fact)": "any other column headed with a fact's key or label (model_number, "
            "Manufacturer, Asset tag, Control, and the design facts of its type: Design "
            "airflow, Design cooling capacity, Motor power; attribute_defs('<class>') lists "
            "them) is recorded on the equipment. A design fact is in its own unit unless the "
            "header ends with another in brackets: 'Design airflow (L/s)'",
        },
        "separator": ";",
    }
