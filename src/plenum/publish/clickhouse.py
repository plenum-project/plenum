"""ClickHouse as the data foundation. The only ClickHouse-specific code (R-25).

Plenum makes its own tables: the store's administrator makes an empty
database and an account with full rights on it alone (runbook), and
everything else is done from here.

A table is never changed in place. Its new contents are written to
`<table>__new`, built from the current design, and swapped in with
`EXCHANGE TABLES`, which is atomic: a reader sees the old table or the new
one, never half of each, and a change to the design needs no `ALTER`. The
database must use the Atomic engine for that, which is ClickHouse's default.

The one exception is a table that is added to (`Table.append`: point_data,
0.19.0). It is made once and rows are inserted. Two things keep a row sent
twice from being counted twice:

- a sender that did not hear back asks what the store holds of the batch
  (`sent_already`) and does not send what is there;
- the table remembers the batches it has taken (`non_replicated_
  deduplication_window`) and drops one it is given again, byte for byte,
  on arrival: a reader never sees it;
- it is a ReplacingMergeTree on the table's order, so a repeat that is not
  byte for byte the same (a later `sent_at`) still ends as one row, the
  later one, when ClickHouse next merges.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Protocol

from plenum.publish.design import Column, Table

TYPES = {
    "id": "UUID",
    "text": "String",
    "word": "LowCardinality(String)",  # text with few different values (a unit, a sender)
    "number": "Float64",
    "int": "Int64",
    "bool": "Bool",
    "time": "DateTime64(3, 'UTC')",
}
_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SWAP_ENGINES = ("Atomic", "Replicated")
# How many of its latest batches an added-to table remembers, to refuse one
# sent again. The streaming job retries only its last batch for a building.
DEDUP_WINDOW = 1000


class StoreError(RuntimeError):
    """The store refused or could not be reached; the message is for a person."""


@dataclass
class StoreCheck:
    ok: bool = False
    version: str | None = None
    database: str | None = None
    problems: list[str] = field(default_factory=list)


@dataclass
class Given:
    """A small table sent along with a query, for it to join to: what Plenum
    knows about each point that the store does not (data quality, 0.20.0).
    `columns` are (name, ClickHouse type); `rows` are tuples in that order.
    It lives for the one query and is never stored."""

    name: str
    columns: tuple[tuple[str, str], ...]
    rows: list[tuple]


@dataclass
class Answer:
    """What a read-only query gave (`ClickHouseStore.read_only`): the
    columns by name and store type, the rows, whether rows were left out at
    the limit, and how much the store read to answer."""

    columns: list[str]
    types: list[str]
    rows: list[tuple]
    truncated: bool = False
    rows_read: int = 0
    elapsed_ms: int = 0


def _tsv(v: Any) -> str:
    if v is None:
        return "\\N"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, dt.datetime):
        if v.tzinfo is not None:
            v = v.astimezone(dt.UTC)
        return v.strftime("%Y-%m-%d %H:%M:%S.%f")
    text = str(v)
    return text.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n")


class Store(Protocol):
    """What a publish needs from a store."""

    def check(self) -> StoreCheck: ...

    def replace_table(self, table: Table, rows: list[dict[str, Any]]) -> int: ...

    def append_rows(self, table: Table, rows: list[tuple], dedupe: bool = True) -> int: ...

    def change(self, sql: str, parameters: dict[str, Any] | None = None) -> None: ...

    def sent_already(
        self, table: Table, sent_at: dt.datetime, after: dt.datetime, through: dt.datetime
    ) -> dict[str, tuple[dt.datetime, int]]: ...

    def query(
        self,
        sql: str,
        parameters: dict[str, Any] | None = None,
        given: Given | None = None,
    ) -> list[tuple]: ...

    def close(self) -> None: ...


def _q(name: str) -> str:
    if not _NAME.match(name):
        raise StoreError(f"not a usable name: {name!r} (letters, digits and _ only)")
    return f"`{name}`"


def _lit(text: str) -> str:
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def column_sql(c: Column) -> str:
    t = TYPES[c.type]
    if c.nullable:
        t = "LowCardinality(Nullable(String))" if c.type == "word" else f"Nullable({t})"
    default = f" DEFAULT {c.default}" if c.default else ""
    return f"{_q(c.name)} {t}{default} COMMENT {_lit(c.description)}"


def create_sql(database: str, table: Table, name: str | None = None) -> str:
    cols = ",\n    ".join(column_sql(c) for c in table.columns)
    order = ", ".join(_q(c) for c in table.order)
    if not table.append:
        return (
            f"CREATE TABLE {_q(database)}.{_q(name or table.name)} (\n    {cols}\n) "
            f"ENGINE = MergeTree ORDER BY ({order}) COMMENT {_lit(table.description)}"
        )
    engine = f"ReplacingMergeTree({_q(table.latest_by)})" if table.latest_by else "MergeTree"
    by_month = f" PARTITION BY toYYYYMM({_q(table.month_of)})" if table.month_of else ""
    return (
        f"CREATE TABLE IF NOT EXISTS {_q(database)}.{_q(name or table.name)} (\n    {cols}\n) "
        f"ENGINE = {engine}{by_month} ORDER BY ({order}) "
        f"SETTINGS non_replicated_deduplication_window = {DEDUP_WINDOW} "
        f"COMMENT {_lit(table.description)}"
    )


def _utc(v: Any) -> Any:
    """A time with no zone is UTC here, and is told so (0.41.1). The store's
    client reads a time with no zone as the local time of the machine it runs
    on, so on a host that is not kept in UTC every such time was written
    shifted by the host's offset."""
    if isinstance(v, dt.datetime) and v.tzinfo is None:
        return v.replace(tzinfo=dt.UTC)
    return v


def _value(c: Column, v: Any) -> Any:
    if v is None:
        if not c.nullable:
            raise StoreError(f"{c.name} has no value and may not be empty")
        return None
    if c.type == "id":
        return v if isinstance(v, uuid.UUID) else uuid.UUID(str(v))
    if c.type == "time":
        return _utc(v if isinstance(v, dt.datetime) else dt.datetime.fromisoformat(str(v)))
    if c.type == "number":
        return float(v)
    if c.type == "int":
        return int(v)
    if c.type == "bool":
        return bool(v)
    return str(v)


class ClickHouseStore:
    """`client` is a clickhouse-connect client (or anything with its
    `command` and `insert`)."""

    def __init__(self, client: Any, database: str):
        _q(database)
        self.client = client
        self.database = database
        self._made: dict[str, bool] = {}  # added-to tables known to exist

    @classmethod
    def connect(
        cls,
        host: str,
        port: int,
        username: str,
        password: str,
        database: str,
        secure: bool = False,
    ) -> ClickHouseStore:
        _q(database)
        try:
            import clickhouse_connect
        except ImportError as exc:  # pragma: no cover - a dependency of the wheel
            raise StoreError(
                "the ClickHouse client is not installed (pip install clickhouse-connect)"
            ) from exc
        try:
            client = clickhouse_connect.get_client(
                host=host,
                port=port,
                username=username,
                password=password,
                secure=secure,
                connect_timeout=10,
                send_receive_timeout=300,
                client_name="plenum",
            )
        except Exception as exc:
            raise StoreError(_short(exc)) from exc
        return cls(client, database)

    def _command(self, sql: str, parameters: dict | None = None) -> Any:
        try:
            return self.client.command(sql, parameters=parameters)
        except Exception as exc:
            raise StoreError(_short(exc)) from exc

    def check(self) -> StoreCheck:
        """Can Plenum publish here: the store answers, the database is there
        and can swap tables, and this account can make and drop one."""
        r = StoreCheck(database=self.database)
        try:
            r.version = str(self._command("SELECT version()"))
            engine = self._command(
                "SELECT engine FROM system.databases WHERE name = {db:String}",
                {"db": self.database},
            )
            engine = engine if isinstance(engine, str) else ""
            if not engine:
                r.problems.append(
                    f"there is no database named {self.database} (or this account cannot see "
                    "it): the store's administrator makes it once, with Plenum's account "
                    "(runbook, Publishing)"
                )
                return r
            if engine not in _SWAP_ENGINES:
                r.problems.append(
                    f"database {self.database} uses the {engine} engine, which cannot swap "
                    "tables; make it with the default (Atomic) engine"
                )
                return r
            probe = f"{_q(self.database)}.`plenum_check__new`"
            self._command(f"DROP TABLE IF EXISTS {probe}")
            self._command(f"CREATE TABLE {probe} (x UInt8) ENGINE = MergeTree ORDER BY x")
            self._command(f"DROP TABLE {probe}")
        except StoreError as exc:
            r.problems.append(str(exc))
            return r
        r.ok = True
        return r

    def replace_table(self, table: Table, rows: list[dict[str, Any]]) -> int:
        """Make `table` hold exactly `rows`, in one atomic swap."""
        db, live, new = _q(self.database), _q(table.name), _q(table.name + "__new")
        self._command(f"DROP TABLE IF EXISTS {db}.{new}")
        self._command(create_sql(self.database, table, table.name + "__new"))
        if rows:
            data = [[_value(c, row.get(c.name)) for c in table.columns] for row in rows]
            try:
                self.client.insert(
                    table.name + "__new",
                    data,
                    column_names=table.column_names,
                    database=self.database,
                )
            except Exception as exc:
                raise StoreError(_short(exc)) from exc
        exists = self._command(
            "SELECT count() FROM system.tables WHERE database = {db:String} AND name = {t:String}",
            {"db": self.database, "t": table.name},
        )
        if int(exists or 0):
            self._command(f"EXCHANGE TABLES {db}.{live} AND {db}.{new}")
            self._command(f"DROP TABLE {db}.{new}")
        else:
            self._command(f"RENAME TABLE {db}.{new} TO {db}.{live}")
        return len(rows)

    def change(self, sql: str, parameters: dict[str, Any] | None = None) -> None:
        """Run one statement that changes rows (a correction's delete, or a
        copy from one table to another) and wait until it is done. `{db}` in
        `sql` is this store's database, quoted; values go in `parameters`.
        Rows added by it are never dropped as already seen."""
        try:
            self.client.command(
                sql.replace("{db}", _q(self.database)),
                parameters=parameters,
                settings={
                    "mutations_sync": 2,
                    "lightweight_deletes_sync": 2,
                    "insert_deduplicate": 0,
                },
            )
        except Exception as exc:
            raise StoreError(_short(exc)) from exc

    def append_rows(self, table: Table, rows: list[tuple], dedupe: bool = True) -> int:
        """Add `rows` (tuples in the table's column order) to a table that is
        added to, making it first if it is not there. The same rows in the
        same order sent again are dropped by the store, unless `dedupe` is
        off: a correction put back is rows the store has seen before."""
        if not table.append:
            raise StoreError(f"{table.name} is swapped whole, not added to")
        if not self._made.get(table.name):
            self._command(create_sql(self.database, table))
            self._made[table.name] = True
        if not rows:
            return 0
        times = [i for i, c in enumerate(table.columns) if c.type == "time"]
        if any(isinstance(r[i], dt.datetime) and r[i].tzinfo is None for r in rows for i in times):
            rows = [tuple(_utc(v) if i in times else v for i, v in enumerate(r)) for r in rows]
        try:
            self.client.insert(
                table.name,
                rows,
                column_names=table.column_names,
                database=self.database,
                settings={"insert_deduplicate": 1 if dedupe else 0},
            )
        except Exception as exc:
            raise StoreError(_short(exc)) from exc
        return len(rows)

    def sent_already(
        self, table: Table, sent_at: dt.datetime, after: dt.datetime, through: dt.datetime
    ) -> dict[str, tuple[dt.datetime, int]]:
        """What the store holds of one batch of an added-to table: for each
        thing (the first column of the table's order) the newest time it has
        and how many rows, among rows written at `sent_at` whose time is in
        (after, through]. Empty when the batch never arrived. How a sender
        that did not hear back learns whether to send again."""
        key, ts, mark = table.order[0], table.month_of, table.latest_by
        if not (table.append and ts and mark):
            raise StoreError(f"{table.name} keeps no batches")
        if not self._made.get(table.name):
            self._command(create_sql(self.database, table))
            self._made[table.name] = True

        def text(t: dt.datetime) -> str:
            if t.tzinfo is not None:
                t = t.astimezone(dt.UTC)
            return t.strftime("%Y-%m-%d %H:%M:%S.%f")

        try:
            got = self.client.query(
                # names are from the table design and quoted; values are parameters
                f"SELECT toString({_q(key)}), max({_q(ts)}), count() "  # noqa: S608
                f"FROM {_q(self.database)}.{_q(table.name)} "
                f"WHERE {_q(mark)} = toDateTime64({{s:String}}, 3, 'UTC') "
                f"AND {_q(ts)} > toDateTime64({{a:String}}, 6, 'UTC') "
                f"AND {_q(ts)} <= toDateTime64({{t:String}}, 6, 'UTC') "
                f"GROUP BY {_q(key)}",
                parameters={"s": text(sent_at)[:-3], "a": text(after), "t": text(through)},
            ).result_rows
        except Exception as exc:
            raise StoreError(_short(exc)) from exc
        return {k: (m, int(n)) for k, m, n in got}

    def query(
        self,
        sql: str,
        parameters: dict[str, Any] | None = None,
        given: Given | None = None,
    ) -> list[tuple]:
        """Rows of a read-only query. `{db}` in `sql` is this store's database,
        quoted; values go in `parameters`, never in the text. `given` is a
        small table the query may join to by its name."""
        external = None
        if given is not None:
            _q(given.name)
            from clickhouse_connect.driver.external import ExternalData

            body = "".join("\t".join(_tsv(v) for v in row) + "\n" for row in given.rows)
            external = ExternalData(
                file_name=given.name + ".tsv",
                data=body.encode(),
                fmt="TabSeparated",
                structure=[f"{_q(n)} {t}" for n, t in given.columns],
            )
        try:
            return list(
                self.client.query(
                    sql.replace("{db}", _q(self.database)),
                    parameters=parameters,
                    external_data=external,
                    settings={"readonly": 2},
                ).result_rows
            )
        except Exception as exc:
            raise StoreError(_short(exc)) from exc

    def read_only(
        self,
        sql: str,
        max_seconds: int,
        max_rows: int,
        max_rows_to_read: int,
        max_bytes: int = 0,
    ) -> Answer:
        """One query written by someone else (Ask, 0.46.0), held to reading
        and to fixed limits by the store itself. Plenum's own `query` allows
        `readonly: 2`, under which a query may change its own settings (and
        so lift a time limit); here it is `readonly: 1`, under which the
        limits sent with it cannot be changed by the query. Sent together in
        one request, the limits are set first and then locked: ClickHouse
        applies every setting a request carries before the query runs.

        Rows past `max_rows` are not sent (the store stops at a whole block,
        so a few more may come and are dropped here); `truncated` says so.
        Unqualified table names are this store's database's. The text is
        checked before it gets here (`plenum.ops.ask.check_sql`)."""
        settings: dict[str, Any] = {
            "database": self.database,
            "readonly": 1,
            "max_execution_time": int(max_seconds),
            "max_result_rows": int(max_rows) + 1,
            "result_overflow_mode": "break",
            "max_rows_to_read": int(max_rows_to_read),
        }
        if max_bytes:
            settings["max_result_bytes"] = int(max_bytes)
        try:
            r = self.client.query(sql, settings=settings)
            rows = r.result_rows
            names = list(r.column_names)
            types = [getattr(t, "name", str(t)) for t in r.column_types]
            summary = dict(r.summary or {})
        except Exception as exc:
            raise StoreError(_short(exc)) from exc
        truncated = len(rows) > max_rows
        return Answer(
            columns=names,
            types=types,
            rows=[tuple(row) for row in rows[:max_rows]],
            truncated=truncated,
            rows_read=int(summary.get("read_rows") or 0),
            elapsed_ms=int(int(summary.get("elapsed_ns") or 0) / 1_000_000),
        )

    def close(self) -> None:
        try:
            self.client.close()
        except Exception:  # noqa: BLE001, S110 - closing is best effort
            pass


def _short(exc: Exception) -> str:
    """A store's error in one line, without the stack it sends along."""
    text = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
    return text[:400]
