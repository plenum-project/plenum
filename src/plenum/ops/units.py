"""Units: one list for every data source (migration 0021).

A point's unit is a row of `unit` — the symbol is what is stored and shown —
never free text. What a source calls a unit ("degrees-fahrenheit", "°F",
"DegreesFahrenheit", "degF") is resolved to it through `unit_alias`; a
spelling Plenum does not know leaves the unit empty and the source's text in
`connection_point.unit_raw`, shown as unmapped until an operator maps it.
Nothing is guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import psycopg

from plenum.ops.results import Result

# what sources send for "this point has no unit": not a unit, and not unmapped
NO_UNIT = {"", "nounits", "none", "null", "na"}


def unit_key(raw: str | None) -> str:
    """The same folding as the database's unit_key(): case, spaces, hyphens,
    underscores and dots do not tell two spellings apart."""
    return re.sub(r"[\s_.\-]+", "", (raw or "").strip()).lower()


@dataclass
class Unit:
    symbol: str
    name: str
    quantity: str
    qudt_iri: str | None


@dataclass
class UnitsResult(Result):
    query: str | None = None
    total: int = 0  # units in the list, whatever the query
    units: list[Unit] = field(default_factory=list)


@dataclass
class Unmapped:
    raw: str  # what the source calls it
    points: int  # learned points that say it
    devices: int


@dataclass
class UnmappedResult(Result):
    unmapped: list[Unmapped] = field(default_factory=list)


@dataclass
class MapUnitResult(Result):
    raw: str = ""
    unit: str | None = None
    committed: bool = False
    points: int = 0  # learned points that now have the unit
    model_points: int = 0  # bound model points among them
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def resolve(cur: psycopg.Cursor, raw: str | None) -> tuple[str | None, str | None]:
    """What a source said -> (the unit's symbol or None, the text to keep as
    unit_raw or None). "No units" is (None, None); an unknown spelling is
    (None, the spelling)."""
    text = (raw or "").strip()
    if unit_key(text) in NO_UNIT:
        return None, None
    cur.execute("select resolve_unit(%s)", (text,))
    return cur.fetchone()[0], text


def units(conn: psycopg.Connection, query: str | None = None, limit: int = 50) -> UnitsResult:
    """The list, or the units a few typed characters could mean — by symbol,
    name, quantity or any known spelling — closest first."""
    q = (query or "").strip()
    out = UnitsResult(query=q or None)
    with conn.cursor() as cur:
        cur.execute("select count(*) from unit")
        out.total = cur.fetchone()[0]
        if not q:
            cur.execute(
                "select symbol, name, quantity, qudt_iri from unit "
                "order by quantity, name limit %s",
                (limit,),
            )
        else:
            cur.execute(
                """
                select u.symbol, u.name, u.quantity, u.qudt_iri
                from unit u
                where u.symbol ilike %(any)s or u.name ilike %(any)s or u.quantity ilike %(any)s
                   or exists (select 1 from unit_alias a
                               where a.symbol = u.symbol and a.key like %(key)s)
                order by
                    case when u.symbol = %(q)s then 0
                         when lower(u.symbol) = lower(%(q)s) then 1
                         when exists (select 1 from unit_alias a
                                       where a.symbol = u.symbol and a.key = %(k)s) then 2
                         when u.symbol ilike %(pre)s then 3
                         when u.name ilike %(pre)s then 4
                         when u.name ilike %(word)s then 5
                         else 6 end,
                    length(u.symbol), u.name
                limit %(limit)s
                """,
                {
                    "q": q,
                    "k": unit_key(q),
                    "any": f"%{q}%",
                    "pre": f"{q}%",
                    "word": f"% {q}%",
                    "key": f"%{unit_key(q)}%" if unit_key(q) else "\x00",
                    "limit": limit,
                },
            )
        out.units = [Unit(*row) for row in cur.fetchall()]
    conn.rollback()
    return out


def unmapped_units(conn: psycopg.Connection) -> UnmappedResult:
    """Spellings sources use that Plenum has no unit for, most used first."""
    with conn.cursor() as cur:
        cur.execute(
            """
            select min(unit_raw), count(*)::int, count(distinct connection_id)::int
            from connection_point
            where unit is null and unit_raw is not null
            group by unit_key(unit_raw) order by 2 desc, 1
            """
        )
        out = UnmappedResult(unmapped=[Unmapped(*row) for row in cur.fetchall()])
    conn.rollback()
    return out


def map_unit(
    conn: psycopg.Connection, raw: str, unit: str, by: str | None = None, commit: bool = False
) -> MapUnitResult:
    """Teach Plenum a spelling: from now on `raw` means `unit` (a symbol from
    the list), on every device — the learned points that already say it get
    the unit, and so do their model points."""
    result = MapUnitResult(raw=raw.strip())
    key = unit_key(raw)
    if key in NO_UNIT:
        result.problems.append("that is how a source says a point has no unit")
        return result
    with conn.cursor() as cur:
        cur.execute("select resolve_unit(%s)", (unit,))
        symbol = cur.fetchone()[0]
        if symbol is None:
            result.problems.append(f"{unit!r} is not a unit in the list: pick one from it")
            conn.rollback()
            return result
        result.unit = symbol
        cur.execute("select resolve_unit(%s)", (raw,))
        known = cur.fetchone()[0]
        if known and known != symbol:
            result.problems.append(f"{raw.strip()!r} already means {known}")
            conn.rollback()
            return result
        cur.execute(
            "insert into unit_alias (key, symbol, origin, added_by) "
            "values (%s, %s, 'operator', %s) on conflict (key) do nothing",
            (key, symbol, by),
        )
        cur.execute(
            "update connection_point set unit = %s where unit is null and unit_key(unit_raw) = %s "
            "returning id",
            (symbol, key),
        )
        ids = [r[0] for r in cur.fetchall()]
        result.points = len(ids)
        if ids:
            cur.execute(
                "update point set unit = %s where connection_point_id = any(%s) and unit is null",
                (symbol, ids),
            )
            result.model_points = cur.rowcount
    if commit:
        conn.commit()
        result.committed = True
    else:
        conn.rollback()
    return result
