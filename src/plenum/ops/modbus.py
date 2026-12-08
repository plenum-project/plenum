"""Modbus points: built, not learned.

A Modbus device cannot list its registers, so its points are made here —
one at a time, each checked against what the device answers right now — and
then sit on the device exactly as learned points do (`connection_point`),
unbound and unpolled until they are bound into the model. The parameters a
point is read with live in `connection_point.attributes -> 'modbus'`; see
`plenum.connectors.modbus` for what each means.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.connectors import modbus
from plenum.ops.acquisition import WriteResult, _connection, _finish
from plenum.ops.results import Result
from plenum.ops.units import resolve as resolve_unit


@dataclass
class ModbusPoint:
    id: str
    register: str  # its name in the node's register map; fixed once made
    name: str
    table: str
    address: int
    data_type: str
    byte_order: str
    word_swap: bool
    scale: float
    unit: str | None
    writable: bool
    description: str | None
    bound_to: str | None  # the model point, when bound
    value: Any = None  # filled by a live read
    raw: list[int] | None = None
    problem: str | None = None


@dataclass
class ModbusPointsResult(Result):
    connection: str = ""
    address: str = ""
    live: bool = False
    points: list[ModbusPoint] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class ModbusReadResult(Result):
    """One read of a point that may not be saved yet."""

    connection: str = ""
    value: Any = None
    raw: list[int] = field(default_factory=list)
    interpretations: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _device(cur: psycopg.Cursor, connection: str) -> tuple[str, str, str]:
    """A Modbus connection -> (id, label, address)."""
    cid, label, _ = _connection(cur, connection)
    cur.execute("select kind, address from connection where id = %s", (cid,))
    kind, address = cur.fetchone()
    if kind != "modbus":
        raise ValueError(f"{label} is a {kind} device, not Modbus")
    return cid, label, address


def _rows(cur: psycopg.Cursor, cid: str) -> list[ModbusPoint]:
    cur.execute(
        """
        select cp.id::text, cp.external_id, cp.name, cp.attributes -> 'modbus', cp.unit,
               cp.writable, cp.description, p.id::text
        from connection_point cp
        left join point p on p.connection_point_id = cp.id
        where cp.connection_id = %s
        order by cp.name
        """,
        (cid,),
    )
    out = []
    for pid, register, name, m, unit, writable, description, bound in cur.fetchall():
        m = m or {}
        out.append(
            ModbusPoint(
                id=pid,
                register=register,
                name=name,
                table=m.get("table", "holding_register"),
                address=int(m.get("address", 0)),
                data_type=m.get("data_type", "uint16"),
                byte_order=m.get("byte_order", "big"),
                word_swap=bool(m.get("word_swap", False)),
                scale=float(m.get("scale", 1.0)),
                unit=unit,
                writable=writable,
                description=description,
                bound_to=bound,
            )
        )
    return out


def modbus_points(
    conn: psycopg.Connection, connection: str, live: bool = False, timeout_s: float = 3.0
) -> ModbusPointsResult:
    """A Modbus device's points with the parameters each is read with. With
    `live`, each is read from the device now: its value, or why not."""
    result = ModbusPointsResult(live=live)
    with conn.cursor() as cur:
        try:
            cid, result.connection, result.address = _device(cur, connection)
        except ValueError as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
        result.points = _rows(cur, cid)
    conn.rollback()
    if not live or not result.points:
        return result
    try:
        target = modbus.Target.parse(result.address)
        with modbus.Reader(target, timeout_s) as reader:
            dead = None
            for p in result.points:
                if dead:  # the device is not answering: do not wait once per point
                    p.problem = dead
                    continue
                try:
                    p.value, p.raw = modbus.read_point(
                        reader, p.table, p.address, p.data_type, p.byte_order, p.word_swap, p.scale
                    )
                except modbus.ModbusReadError as exc:
                    p.problem = str(exc)
                    if exc.code is None:
                        dead = p.problem
    except (ImportError, ValueError) as exc:
        result.problems.append(str(exc))
    return result


def read_modbus(
    conn: psycopg.Connection,
    connection: str,
    table: str,
    address: int,
    data_type: str,
    byte_order: str = "big",
    word_swap: bool = False,
    scale: float = 1.0,
    timeout_s: float = 3.0,
) -> ModbusReadResult:
    """Read the device with a point's parameters as they are being edited —
    nothing is saved. Returns the value, the raw registers, and the same
    registers read every common way (and one address lower, for register
    lists that count from 1), so the right setup can be picked by eye."""
    result = ModbusReadResult()
    with conn.cursor() as cur:
        try:
            _, result.connection, addr = _device(cur, connection)
        except ValueError as exc:
            conn.rollback()
            result.problems.append(str(exc))
            return result
    conn.rollback()
    result.problems += modbus.check_point(table, address, data_type, byte_order)
    if result.problems:
        return result
    try:
        target = modbus.Target.parse(addr)
        with modbus.Reader(target, timeout_s) as reader:
            try:
                result.value, result.raw = modbus.read_point(
                    reader, table, address, data_type, byte_order, word_swap, scale
                )
            except modbus.ModbusReadError as exc:
                result.problems.append(str(exc))
                if exc.code is None:  # nobody answered: the other readings would only wait too
                    return result
            result.interpretations = modbus.interpretations(reader, table, address)
    except (ImportError, ValueError) as exc:
        result.problems.append(str(exc))
    return result


def _register_name(cur: psycopg.Cursor, cid: str, name: str) -> str:
    """A register-map name for a new point: the point's name made safe, and
    made distinct on this device."""
    base = re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()).strip("_") or "point"
    candidate, n = base, 1
    while True:
        cur.execute(
            "select 1 from connection_point where connection_id = %s and external_id = %s",
            (cid, candidate),
        )
        if cur.fetchone() is None:
            return candidate
        n += 1
        candidate = f"{base}_{n}"


def set_modbus_point(
    conn: psycopg.Connection,
    connection: str,
    name: str,
    table: str,
    address: int,
    data_type: str,
    byte_order: str = "big",
    word_swap: bool = False,
    scale: float = 1.0,
    unit: str | None = None,
    writable: bool = False,
    description: str | None = None,
    point: str | None = None,
    commit: bool = False,
) -> WriteResult:
    """Make a point on a Modbus device, or change one (`point`: its id). It
    then sits on the device like a learned point: bind it to bring it into
    the model. `unit` is a unit of Plenum's list, by symbol or any spelling
    Plenum knows; anything else is refused, not stored. Nothing here contacts
    the device — read it first."""
    result = WriteResult(action="set-modbus-point")
    name = name.strip()
    if not name:
        result.problems.append("the point needs a name")
    result.problems += modbus.check_point(table, address, data_type, byte_order)
    if table in ("discrete_input", "input_register") and writable:
        result.problems.append(f"a {table} is read-only on the device: it cannot be writable")
    if result.problems:
        return result
    params = {
        "table": table,
        "address": address,
        "data_type": data_type,
        "byte_order": byte_order,
        "word_swap": bool(word_swap) and modbus.TYPES[data_type][1] > 1,
        "scale": float(scale) if data_type != "bool" else 1.0,
    }
    kind = "bool" if data_type == "bool" else "number"
    with conn.cursor() as cur:
        try:
            cid, _, _ = _device(cur, connection)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        if unit is not None and unit.strip():
            symbol, _ = resolve_unit(cur, unit)
            if symbol is None:
                result.problems.append(
                    f"{unit.strip()!r} is not a unit in the list: pick one from it"
                )
                return _finish(conn, result, commit)
            unit = symbol
        else:
            unit = None
        cur.execute(
            "select id::text from connection_point where connection_id = %s and name = %s "
            "and (%s::uuid is null or id <> %s::uuid)",
            (cid, name, point, point),
        )
        if cur.fetchone():
            result.problems.append(f"this device already has a point named {name!r}")
            return _finish(conn, result, commit)
        if point:
            cur.execute(
                """
                update connection_point set name = %s, description = %s, kind = %s, unit = %s,
                    writable = %s,
                    attributes = attributes || jsonb_build_object('modbus', %s::jsonb),
                    last_seen = now()
                where id = %s and connection_id = %s returning id::text, external_id
                """,
                (name, description, kind, unit, writable, json.dumps(params), point, cid),
            )
            row = cur.fetchone()
            if row is None:
                result.problems.append("no such point on this device")
                return _finish(conn, result, commit)
            result.id, register = row
            # a bound model point follows what it is read as
            cur.execute(
                "update point set kind = %s, "
                "unit = case when unit_origin = 'operator' then unit else %s end, writable = %s "
                "where connection_point_id = %s",
                (kind, unit, writable, result.id),
            )
        else:
            register = _register_name(cur, cid, name)
            cur.execute(
                """
                insert into connection_point (connection_id, external_id, name, description,
                    kind, unit, writable, attributes)
                values (%s, %s, %s, %s, %s, %s, %s, jsonb_build_object('modbus', %s::jsonb))
                returning id::text
                """,
                (cid, register, name, description, kind, unit, writable, json.dumps(params)),
            )
            result.id = cur.fetchone()[0]
            # the device has points now: the Tree's device pane lists them
            cur.execute("update connection set learned_at = now() where id = %s", (cid,))
        result.after = {"name": name, "register": register, "unit": unit, **params}
    return _finish(conn, result, commit)


def remove_modbus_point(conn: psycopg.Connection, point: str, commit: bool = False) -> WriteResult:
    """Delete a point from a Modbus device. A point bound into the model is
    kept: unbind it first, so history is not cut off by accident."""
    result = WriteResult(action="remove-modbus-point")
    with conn.cursor() as cur:
        cur.execute(
            """
            select cp.id::text, cp.name, c.kind, p.id is not null
            from connection_point cp
            join connection c on c.id = cp.connection_id
            left join point p on p.connection_point_id = cp.id
            where cp.id::text = %s
            """,
            (point,),
        )
        row = cur.fetchone()
        if row is None:
            result.problems.append("no such point")
        elif row[2] != "modbus":
            result.problems.append("learned points are not removed one by one: learn again")
        elif row[3]:
            result.problems.append(f"{row[1]} is bound into the model: unbind it first")
        else:
            result.id, result.before = row[0], {"name": row[1]}
            result.after = None
            cur.execute("delete from connection_point where id = %s", (row[0],))
    return _finish(conn, result, commit)


# --- templates: one device's points, for the next device of that model ---------


@dataclass
class TemplatePoint:
    name: str
    table: str
    address: int
    data_type: str
    byte_order: str
    word_swap: bool
    scale: float
    unit: str | None
    writable: bool
    description: str | None


@dataclass
class ModbusTemplate:
    id: str
    name: str
    description: str | None
    vendor: str | None
    model: str | None
    point_count: int
    updated_at: Any = None
    points: list[TemplatePoint] = field(default_factory=list)  # filled when one is asked for


@dataclass
class ModbusTemplatesResult(Result):
    templates: list[ModbusTemplate] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


@dataclass
class ApplyTemplateResult(Result):
    template: str = ""
    committed: bool = False
    created: int = 0
    skipped: int = 0
    devices: list[dict[str, Any]] = field(default_factory=list)  # one line per device
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _template(cur: psycopg.Cursor, ref: str) -> tuple[str, str] | None:
    cur.execute(
        "select id::text, name from modbus_template where id::text = %s or name = %s",
        (ref, ref),
    )
    return cur.fetchone()


def modbus_templates(
    conn: psycopg.Connection, template: str | None = None
) -> ModbusTemplatesResult:
    """The saved templates; with `template` (a name or id), that one with its points."""
    out = ModbusTemplatesResult()
    with conn.cursor() as cur:
        cur.execute(
            """
            select t.id::text, t.name, t.description, t.vendor, t.model,
                   (select count(*)::int from modbus_template_point p where p.template_id = t.id),
                   t.updated_at
            from modbus_template t
            where %(t)s::text is null or t.id::text = %(t)s or t.name = %(t)s
            order by t.name
            """,
            {"t": template},
        )
        out.templates = [ModbusTemplate(*row) for row in cur.fetchall()]
        if template is not None:
            if not out.templates:
                out.problems.append(f"no template {template!r}")
            for t in out.templates:
                cur.execute(
                    'select name, "table", address, data_type, byte_order, word_swap, scale, '
                    "unit, writable, description from modbus_template_point "
                    "where template_id = %s order by name",
                    (t.id,),
                )
                t.points = [TemplatePoint(*row) for row in cur.fetchall()]
    conn.rollback()
    return out


def save_modbus_template(
    conn: psycopg.Connection,
    connection: str,
    name: str,
    description: str | None = None,
    replace: bool = False,
    by: str | None = None,
    commit: bool = False,
) -> WriteResult:
    """Save a Modbus device's points as a template named `name`. A template
    of that name is left alone unless `replace` — then its points become this
    device's. Devices the old template was applied to are not changed."""
    result = WriteResult(action="save-modbus-template")
    name = name.strip()
    if not name:
        result.problems.append("the template needs a name")
        return result
    with conn.cursor() as cur:
        try:
            cid, label, _ = _device(cur, connection)
        except ValueError as exc:
            result.problems.append(str(exc))
            return _finish(conn, result, commit)
        points = _rows(cur, cid)
        if not points:
            result.problems.append(f"{label} has no points to save")
            return _finish(conn, result, commit)
        existing = _template(cur, name)
        if existing and not replace:
            result.problems.append(
                f"a template named {name!r} exists: choose another name, or replace it"
            )
            return _finish(conn, result, commit)
        cur.execute("select vendor, model from connection where id = %s", (cid,))
        vendor, model = cur.fetchone()
        if existing:
            result.id = existing[0]
            cur.execute(
                "update modbus_template set description = coalesce(%s, description), "
                "vendor = coalesce(%s, vendor), model = coalesce(%s, model) where id = %s",
                (description, vendor, model, result.id),
            )
            cur.execute("delete from modbus_template_point where template_id = %s", (result.id,))
        else:
            cur.execute(
                "insert into modbus_template (name, description, vendor, model, created_by) "
                "values (%s, %s, %s, %s, %s) returning id::text",
                (name, description, vendor, model, by),
            )
            result.id = cur.fetchone()[0]
        for p in points:
            cur.execute(
                'insert into modbus_template_point (template_id, name, "table", address, '
                "data_type, byte_order, word_swap, scale, unit, writable, description) "
                "values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    result.id,
                    p.name,
                    p.table,
                    p.address,
                    p.data_type,
                    p.byte_order,
                    p.word_swap,
                    p.scale,
                    p.unit,
                    p.writable,
                    p.description,
                ),
            )
        result.after = {
            "name": name,
            "from": label,
            "points": len(points),
            "replaced": bool(existing),
        }
    return _finish(conn, result, commit)


def apply_modbus_template(
    conn: psycopg.Connection, template: str, connections: list[str], commit: bool = False
) -> ApplyTemplateResult:
    """Copy a template's points onto Modbus devices. A device that already
    has a point of the same name keeps its own (reported as skipped), so
    applying twice changes nothing. The points are ordinary built points
    afterwards: check them with a live read, then bind."""
    result = ApplyTemplateResult()
    if not connections:
        result.problems.append("name the devices to apply it to")
        return result
    with conn.cursor() as cur:
        found = _template(cur, template)
        if not found:
            result.problems.append(f"no template {template!r}")
            conn.rollback()
            return result
        tid, result.template = found
        cur.execute(
            'select name, "table", address, data_type, byte_order, word_swap, scale, unit, '
            "writable, description from modbus_template_point where template_id = %s order by name",
            (tid,),
        )
        points = [TemplatePoint(*row) for row in cur.fetchall()]
        for ref in connections:
            line: dict[str, Any] = {"connection": ref, "created": 0, "skipped": [], "problem": None}
            result.devices.append(line)
            try:
                cid, line["connection"], _ = _device(cur, ref)
            except ValueError as exc:
                line["problem"] = str(exc)
                continue
            cur.execute("select name from connection_point where connection_id = %s", (cid,))
            have = {row[0] for row in cur.fetchall()}
            for p in points:
                if p.name in have:
                    line["skipped"].append(p.name)
                    continue
                params = {
                    "table": p.table,
                    "address": p.address,
                    "data_type": p.data_type,
                    "byte_order": p.byte_order,
                    "word_swap": p.word_swap,
                    "scale": p.scale,
                }
                cur.execute(
                    """
                    insert into connection_point (connection_id, external_id, name, description,
                        kind, unit, writable, attributes)
                    values (%s, %s, %s, %s, %s, %s, %s, jsonb_build_object('modbus', %s::jsonb))
                    """,
                    (
                        cid,
                        _register_name(cur, cid, p.name),
                        p.name,
                        p.description,
                        "bool" if p.data_type == "bool" else "number",
                        p.unit,
                        p.writable,
                        json.dumps(params),
                    ),
                )
                line["created"] += 1
            if line["created"]:
                cur.execute("update connection set learned_at = now() where id = %s", (cid,))
            result.created += line["created"]
            result.skipped += len(line["skipped"])
    if any(d["problem"] for d in result.devices) and not result.created:
        result.problems.append("; ".join(d["problem"] for d in result.devices if d["problem"]))
    if commit and result.created:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result


def remove_modbus_template(
    conn: psycopg.Connection, template: str, commit: bool = False
) -> WriteResult:
    """Delete a template. Devices it was applied to keep their points."""
    result = WriteResult(action="remove-modbus-template")
    with conn.cursor() as cur:
        found = _template(cur, template)
        if not found:
            result.problems.append(f"no template {template!r}")
            return _finish(conn, result, commit)
        result.id, name = found
        result.before, result.after = {"name": name}, None
        cur.execute("delete from modbus_template where id = %s", (result.id,))
    return _finish(conn, result, commit)
