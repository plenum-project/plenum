"""Points from a table: one row a point, a whole building in one go (0.18.2).

Controllers of one kind run one program, so their points are the same
objects under the same numbers. Nobody discovers each of two hundred boxes
to bind them: the first is worked out, and the rest are the same table with
another device in the first column. A row says which device, which object
on it, what it goes on and what it is:

    device,object,target,brick_class,qualifier,historian_id
    VAV-201,AV5,VAV-201,Discharge Air Flow Sensor,,p:site:r:2daabc6b-424ebe48
    VAV-201,AV51,EAV-201,Exhaust Air Flow Setpoint,,p:site:r:2da993d2-0b0653d0

- **No learn is needed.** A device that was never learned takes the row's
  object as given: the point is *declared* on it. A device that was learned
  is checked instead: a row naming an object the device does not have is a
  problem, not a point.
- **The model follows the equipment, not the controller.** One controller
  often runs two pieces of equipment (a supply box and its exhaust box):
  `target` is per row, so its points are divided between them here.
- **All or nothing.** A dry run reads every row and says what is wrong with
  each; nothing is written while any row has a problem. A row whose point
  is already on that target as that class is counted and left alone, so a
  table can be run again.
- **`historian_id`** is the point's record id in the system that holds its
  history today, kept the way an equipment's is.

Like every edit, a dry run unless `commit=True`; like the equipment table,
a dry run returns a `plan` that is built with `plan=<id>, commit=True`.
"""

from __future__ import annotations

import csv
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import psycopg

from plenum.ops.acquisition import _bind_one, _connection
from plenum.ops.edit import Ambiguous, _log, _resolve
from plenum.ops.equipment_table import _load_plan, _save_plan
from plenum.ops.mechanical import HISTORIAN
from plenum.ops.points import (
    Owner,
    _names_on,
    _owner,
    _point_class,
    _remember,
    standard_name,
)
from plenum.ops.results import Result, Sample
from plenum.ops.units import resolve as _resolve_unit

PLAN_KIND = "bind_table"
MAX_ROWS = 50_000
COLUMNS = {
    "device": "The device the point is read from: its name on Data sources, or its device path.",
    "object": "The object on that device: AV5, BI-3, MSV 1, or in full analogValue,5.",
    "target": (
        "The equipment (or space) the point goes on, as Mechanical names it. A point that is "
        "no single equipment's (a duct pressure two fans share, a loop's differential "
        "pressure) goes on its loop or system."
    ),
    "brick_class": "What the point is: a Brick point class, in words or as brick:Name.",
    "qualifier": "Optional. A short word when the target has two of that class: 1, 2, North.",
    "historian_id": "Optional. The point's record id in the system that holds its history today.",
    "name": "Optional. What the device calls the point, for a device that was never learned.",
    "unit": "Optional. Its unit, for a device that was never learned.",
}
_ALIASES = {"equipment": "target", "class": "brick_class", "point_class": "brick_class"}
_REQUIRED = ("device", "object", "target", "brick_class")

# BACnet object types as an operator writes them -> as a learn records them
_TYPES = {
    "ai": "analogInput", "ao": "analogOutput", "av": "analogValue",
    "bi": "binaryInput", "bo": "binaryOutput", "bv": "binaryValue",
    "mi": "multiStateInput", "mo": "multiStateOutput", "mv": "multiStateValue",
    "msi": "multiStateInput", "mso": "multiStateOutput", "msv": "multiStateValue",
}  # fmt: skip
_FULL = {t.lower(): t for t in set(_TYPES.values())}
_OBJECT = re.compile(r"^\s*([A-Za-z][A-Za-z\- ]*?)[\s,:#\-]*(\d+)\s*$")
_DECLARABLE = ("bacnet", "distech-rest")


def object_id(text: str) -> str | None:
    """'AV5', 'AV-5', 'analog-value 5', 'analogValue,5' -> 'analogValue,5';
    None when it is not a BACnet object written one of those ways."""
    m = _OBJECT.match(text or "")
    if not m:
        return None
    kind = re.sub(r"[\- ]", "", m.group(1)).lower()
    full = _TYPES.get(kind) or _FULL.get(kind)
    return f"{full},{int(m.group(2))}" if full else None


def _kind(external_id: str) -> str:
    t = external_id.partition(",")[0]
    return "bool" if t.startswith("binary") else "enum" if t.startswith("multi") else "number"


@dataclass
class TableRow:
    row: int  # 1 is the first row under the header
    device: str = ""
    object: str = ""
    target: str = ""
    name: str = ""  # the model point's name, once worked out
    state: str = "ready"  # ready | already | problem
    declared: bool = False  # the device was never learned: the object is taken as given
    problem: str | None = None


@dataclass
class BindTableResult(Result):
    action: str = "bind-table"
    committed: bool = False
    plan: str | None = None
    total: int = 0
    ready: int = 0  # rows that would be (or were) bound
    already: int = 0  # rows whose point is already on that target as that class
    declared: int = 0  # of `ready`: on a device that was never learned
    devices: int = 0
    targets: int = 0
    by_class: dict[str, int] = field(default_factory=dict)
    rows: list[TableRow] = field(default_factory=list)  # a page, problem rows first
    offset: int = 0
    problem_rows: int = 0
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and not self.problem_rows


def bind_table_template() -> dict[str, Any]:
    return {
        "columns": COLUMNS,
        "required": list(_REQUIRED),
        "example_csv": (
            "device,object,target,brick_class,qualifier,historian_id\n"
            "VAV-201,AV5,VAV-201,Discharge Air Flow Sensor,,\n"
            "VAV-201,AV51,EAV-201,Exhaust Air Flow Setpoint,,\n"
        ),
        "note": (
            "One row a point. Give the building with `under` so a bare name means that "
            "building's equipment or loop, or else a room in it. A device that was never "
            "learned takes the object as written; a learned device is checked for it."
        ),
    }


def _read(file: str | Path) -> list[dict[str, Any]]:
    path = Path(file)
    if not path.is_file():
        raise ValueError(f"no file {path.name!r}")
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = []
        for i, r in enumerate(reader):
            if i >= MAX_ROWS:
                raise ValueError(f"more than {MAX_ROWS} rows: split the table")
            rows.append(r)
        return rows


def _canonical(raw: dict[str, Any], columns: dict[str, str]) -> dict[str, str]:
    """A row as given -> the columns this reads, by `columns` (ours: theirs),
    then by header, case and spacing aside."""
    by_header = {
        re.sub(r"[\s\-]+", "_", str(k).strip().lower()): v for k, v in raw.items() if k is not None
    }
    out: dict[str, str] = {}
    for ours in COLUMNS:
        theirs = columns.get(ours)
        if theirs is not None:
            value = raw.get(theirs)
        else:
            value = by_header.get(ours)
            if value is None:
                for alias, to in _ALIASES.items():
                    if to == ours and alias in by_header:
                        value = by_header[alias]
        out[ours] = str(value).strip() if value is not None else ""
    return out


def bind_table(
    conn: psycopg.Connection,
    file: str | Path | None = None,
    rows: list[dict[str, Any]] | None = None,
    under: str | None = None,
    columns: dict[str, str] | None = None,
    by: str | None = None,
    note: str | None = None,
    commit: bool = False,
    plan: str | None = None,
    show: int = 25,
    offset: int = 0,
) -> BindTableResult:
    """Bind the points of a table (module docstring). `under` is a building:
    a bare `target` means that building's equipment or loop, else a room or
    other space in it by name. `columns` maps this
    table's headers onto ours ({'object': 'bacnetCur'}).

    A dry run returns `plan`; `plan=<id>, commit=True` builds what that dry
    run read, without the rows being sent again."""
    result = BindTableResult()
    try:
        with conn.cursor() as cur:
            if plan is not None:
                payload = _load_plan(cur, plan, PLAN_KIND)
                raw_rows, under, columns = payload["rows"], payload["under"], payload["columns"]
            else:
                raw_rows = _read(file) if file is not None else list(rows or [])
                if len(raw_rows) > MAX_ROWS:
                    raise ValueError(f"more than {MAX_ROWS} rows: split the table")
                columns = dict(columns or {})
            unknown = [k for k in columns if k not in COLUMNS]
            if unknown:
                raise ValueError(
                    f"unknown column(s) {', '.join(sorted(unknown))}: `columns` maps "
                    f"{', '.join(COLUMNS)} onto the table's own headers"
                )
    except ValueError as exc:
        conn.rollback()
        result.problems.append(str(exc))
        return result
    if not raw_rows:
        conn.rollback()
        result.problems.append("the table has no rows")
        return result

    result.total = len(raw_rows)
    out: list[TableRow] = []
    work: list[tuple[TableRow, dict[str, Any]]] = []
    with conn.cursor() as cur:
        devices: dict[str, Any] = {}
        targets: dict[str, Any] = {}
        classes: dict[str, Any] = {}
        taken: dict[str, set[str]] = {}
        seen_points: dict[tuple[str, str], int] = {}
        seen_historian: dict[str, int] = {}
        for i, raw in enumerate(raw_rows, start=1):
            r = _canonical(raw, columns)
            tr = TableRow(row=i, device=r["device"], object=r["object"], target=r["target"])
            out.append(tr)

            def bad(why: str, tr: TableRow = tr) -> None:
                tr.state, tr.problem = "problem", why

            missing = [c for c in _REQUIRED if not r[c]]
            if missing:
                bad(f"no {', '.join(missing)}")
                continue
            # --- the device
            if r["device"] not in devices:
                try:
                    cid, label, _node = _connection(cur, r["device"])
                    cur.execute(
                        "select c.kind, c.device_path, c.learned_at is not null, a.code, a.label "
                        "from connection c join acquisition_node a on a.id = c.node_id "
                        "where c.id = %s",
                        (cid,),
                    )
                    devices[r["device"]] = (cid, label, *cur.fetchone())
                except ValueError as exc:
                    devices[r["device"]] = str(exc)
            dev = devices[r["device"]]
            if isinstance(dev, str):
                bad(dev)
                continue
            cid, label, kind, device_path, learned, node_code, node_label = dev
            # --- the object on it
            ext = object_id(r["object"]) or r["object"]
            if (cid, ext) in seen_points:
                bad(f"row {seen_points[(cid, ext)]} already names {r['object']} on {label}")
                continue
            seen_points[(cid, ext)] = i
            cur.execute(
                "select cp.id::text, cp.external_id, cp.name, cp.kind, cp.unit, cp.writable, "
                "p.id::text, coalesce(p.equipment_id, p.location_id, p.collection_id)::text, "
                "e.brick_class, e.name "
                "from connection_point cp left join point p on p.connection_point_id = cp.id "
                "left join entity e on e.id = p.id "
                "where cp.connection_id = %s and cp.external_id = %s",
                (cid, ext),
            )
            cp = cur.fetchone()
            if cp is None:
                if learned:
                    bad(f"{label} has no {r['object']} (it was learned: the object is not on it)")
                    continue
                if kind not in _DECLARABLE or object_id(r["object"]) is None:
                    bad(
                        f"{r['object']!r} is not an object Plenum can read on {label} without "
                        "a learn: write it as AV5 or analogValue,5, or learn the device"
                    )
                    continue
                tr.declared = True
            # --- what it goes on
            ref = r["target"]
            if under and "/" not in ref and not _is_uuid(ref):
                ref = f"{under}/{ref}"
            if ref not in targets:
                try:
                    targets[ref] = _owner(cur, ref)
                except Ambiguous as exc:
                    targets[ref] = str(exc)
                except ValueError as exc:
                    targets[ref] = str(exc)
                    if ref != r["target"]:
                        # not an equipment of the building: a room in it?
                        try:
                            targets[ref] = _space_under(cur, under, r["target"])
                        except ValueError as inner:
                            targets[ref] = str(inner)
            tgt = targets[ref]
            if isinstance(tgt, str):
                bad(tgt)
                continue
            owner, sample = tgt
            # --- what it is
            if r["brick_class"] not in classes:
                try:
                    classes[r["brick_class"]] = _class_in_words(cur, r["brick_class"])
                except ValueError as exc:
                    classes[r["brick_class"]] = str(exc)
            cls = classes[r["brick_class"]]
            if isinstance(cls, str):
                bad(cls)
                continue
            iri, curie, class_label = cls
            name = standard_name(class_label, r["qualifier"])
            tr.name = name
            if cp is not None and cp[6] is not None:
                if cp[7] == sample.id and cp[8] == iri and cp[9] == name:
                    tr.state = "already"
                    continue
                bad(f"{r['object']} on {label} is already in the model as {cp[9]}: unbind it first")
                continue
            if sample.id not in taken:
                taken[sample.id] = _names_on(cur, owner)
            if name.lower() in taken[sample.id]:
                bad(
                    f"{sample.name} already has a {name}: add a qualifier to tell them apart "
                    '("2", "North")'
                )
                continue
            taken[sample.id].add(name.lower())
            # --- its id where its history is kept today
            hist = r["historian_id"]
            if hist:
                if len(hist) > 100:
                    bad("a historian ID is at most 100 characters")
                    continue
                if hist in seen_historian:
                    bad(f"row {seen_historian[hist]} already carries historian ID {hist}")
                    continue
                seen_historian[hist] = i
                cur.execute(
                    "select e.name from identifier i join entity e on e.id = i.entity_id "
                    "where i.source_system = %s and i.external_id = %s",
                    (HISTORIAN, hist),
                )
                other = cur.fetchone()
                if other:
                    bad(f"historian ID {hist} is already on {other[0]}")
                    continue
            work.append(
                (
                    tr,
                    {
                        "cid": cid, "ext": ext, "cp": cp, "device_path": device_path,
                        "node": (node_code, node_label), "owner": owner,
                        "target_id": sample.id, "iri": iri,
                        "curie": curie, "name": name, "hist": hist,
                        "cp_name": r["name"] or r["object"], "unit": r["unit"],
                    },
                )
            )  # fmt: skip

        result.problem_rows = sum(1 for t in out if t.state == "problem")
        result.already = sum(1 for t in out if t.state == "already")
        result.ready = len(work)
        result.declared = sum(1 for t, _ in work if t.declared)
        result.devices = len({w["cid"] for _, w in work})
        result.targets = len({w["target_id"] for _, w in work})
        result.by_class = dict(Counter(w["curie"] for _, w in work).most_common())
        ordered = sorted(out, key=lambda t: (t.state != "problem", t.row))
        result.offset = max(0, offset)
        result.rows = ordered[result.offset : result.offset + max(0, show)]
        if result.declared:
            result.notes.append(
                f"{result.declared} point(s) are on devices that were never learned: each "
                "object is taken as written and is first checked when the device is polled"
            )

        if commit and plan is None:
            result.problems.append(
                "build a table from its dry run: run it without commit, then plan=<id>, commit=true"
            )
        if result.problem_rows:
            result.notes.append(
                f"{result.problem_rows} row(s) have a problem: nothing is written until none does"
            )
        if not commit or not result.ok:
            conn.rollback()
            if plan is None and not result.problems:
                result.plan = _save_plan(
                    conn,
                    None,
                    {"rows": raw_rows, "under": under, "columns": columns},
                    by,
                    PLAN_KIND,
                )
            else:
                result.plan = plan
            return result

        for _tr, w in work:
            cp = w["cp"]
            if cp is None:
                unit, unit_raw = _resolve_unit(cur, w["unit"])
                cur.execute(
                    "insert into connection_point (connection_id, external_id, name, kind, unit, "
                    "unit_raw, writable, attributes) values (%s, %s, %s, %s, %s, %s, false, "
                    "'{\"declared\": true}'::jsonb) "
                    "returning id::text, external_id, name, kind, unit, writable",
                    (w["cid"], w["ext"], w["cp_name"], _kind(w["ext"]), unit, unit_raw),
                )
                cp_row = (*cur.fetchone(), w["device_path"])
            else:
                cp_row = (*cp[:6], w["device_path"])
            sample = _bind_one(
                cur,
                cp_row,
                *w["node"],
                w["owner"].equipment_id,
                w["owner"].location_id,
                w["name"],
                w["iri"],
                collection_id=w["owner"].collection_id,
            )
            if w["hist"]:
                cur.execute(
                    "insert into identifier (entity_id, source_system, external_id) "
                    "values (%s, %s, %s)",
                    (sample.id, HISTORIAN, w["hist"]),
                )
            _log(
                cur,
                sample.id,
                "bind",
                {},
                {
                    "target": w["target_id"],
                    "topic": sample.external_id,
                    "was": cp_row[2],
                    "from": "table",
                    **({"historian": w["hist"]} if w["hist"] else {}),
                },
                by,
                note,
            )
            if cp is not None:
                _remember(cur, cp_row[2], w["curie"])  # what a device calls it; not a typed name
        cur.execute(
            "update import_plan set committed_at = now() where id = %s and kind = %s",
            (plan, PLAN_KIND),
        )
    conn.commit()
    result.committed = True
    result.plan = plan
    return result


def _space_under(cur: psycopg.Cursor, under: str, name: str) -> tuple[Owner, Sample]:
    """A floor, room or other space of the building `under`, by its name, one
    of its other names or its id at a source. An equipment is found as
    `building/name`; a space has no such id, only a place in the building."""
    bid, bname, _ = _resolve(cur, under)
    cur.execute(
        """
        select distinct e.id::text, e.name, b.curie
        from location_ancestor la
        join entity e on e.id = la.location_id
        join brick_class b on b.iri = e.brick_class
        left join identifier i on i.entity_id = e.id
        where la.ancestor_id = %(b)s and e.origin <> 'operator-removed'
          and (e.name = %(s)s or i.external_id = %(s)s
               or exists (select 1 from alt_name a
                          where a.entity_id = e.id and lower(a.name) = lower(%(s)s)))
        order by e.name
        """,
        {"b": bid, "s": name},
    )
    rows = cur.fetchall()
    if not rows:
        raise ValueError(f"no equipment, loop or space named {name!r} in {bname}")
    if len(rows) > 1:
        listing = ", ".join(f"{n} ({curie}, {eid[:8]})" for eid, n, curie in rows[:6])
        raise ValueError(f"{name!r} matches {len(rows)} spaces in {bname}: {listing}; use the id")
    lid, lname, curie = rows[0]
    return Owner(equipment_id=None, location_id=lid, collection_id=None), Sample(lid, lname, curie)


def _class_in_words(cur: psycopg.Cursor, text: str) -> tuple[str, str, str]:
    """A point class as a table gives it: brick:Zone_Air_Temperature_Sensor,
    or the same in words, as the screens show it and people type it."""
    try:
        return _point_class(cur, text)
    except ValueError:
        cur.execute(
            "select curie from brick_class where kind = 'Point' and not deprecated "
            "and lower(coalesce(label, replace(local_name, '_', ' '))) = lower(%s)",
            (re.sub(r"[\s_]+", " ", text).strip(),),
        )
        found = cur.fetchall()
        if len(found) != 1:
            raise
        return _point_class(cur, found[0][0])


_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)


def _is_uuid(text: str) -> bool:
    return bool(_UUID.match(text))
