"""Ask (0.46.0, docs/ask.md): questions answered from the data foundation.

Two operations, and nothing else, for an agent that reads the store:

- `store_tables`: the store's tables and their columns, with the
  descriptions Plenum writes on them, read from the store itself, so a
  table added later is listed the day it is there.
- `run_query`: one read-only SQL query, held by the store and by a check of
  its text before it is sent.

The guard, in the order a query meets it:

1. The text (`check_sql`). One statement. It begins with SELECT, WITH or
   DESCRIBE. It names no other database (system, information_schema and
   every other one the store has), calls no function that reaches outside
   the store or into another table by name (url, remote, s3, file, mysql,
   dictionaries, joinGet and the like), and has no FORMAT, INTO OUTFILE or
   SETTINGS clause. Comments are read past; `#` and `$` heredocs are
   refused outright rather than parsed.
2. The store (`ClickHouseStore.read_only`). `readonly: 1`: nothing can be
   written, made or dropped, and no setting can be changed by the query.
   The limits go with it in the same request: a time limit, a cap on the
   rows returned, and a cap on the rows read.

The store's account Plenum uses can write (it makes the tables), so the
first is what keeps a query to Plenum's own tables and the second is what
keeps it from changing anything. Either alone would leave a gap; the tests
(tests/test_ask.py) run each refusal against a real ClickHouse.
"""

from __future__ import annotations

import datetime as dt
import decimal
import ipaddress
import math
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops.results import Result
from plenum.publish import design
from plenum.publish.clickhouse import StoreError

# --- the limits ---------------------------------------------------------------

MAX_SECONDS = 30  # a query is stopped after this long
MAX_ROWS = 1000  # rows returned; the rest are left out and the answer says so
MAX_ROWS_TO_READ = 100_000_000  # rows the store may read to answer one query
MAX_RESULT_BYTES = 50_000_000  # bytes returned, past which the rest are left out
MODEL_CHARS = 20_000  # what the model is shown of a result; the page gets every row
MAX_SQL = 20_000  # characters in one query
LABEL_CHARS = 300  # what Activity keeps of a question or a query

# An admin may move them, within bounds, in the environment (docs/ask.md).
_ENV = {
    "PLENUM_ASK_MAX_SECONDS": ("max_seconds", MAX_SECONDS, 1, 600),
    "PLENUM_ASK_MAX_ROWS": ("max_rows", MAX_ROWS, 1, 100_000),
    "PLENUM_ASK_MAX_ROWS_TO_READ": ("max_rows_to_read", MAX_ROWS_TO_READ, 1, 10**12),
}


@dataclass
class Limits:
    max_seconds: int = MAX_SECONDS
    max_rows: int = MAX_ROWS
    max_rows_to_read: int = MAX_ROWS_TO_READ


def limits(env: dict[str, str] | None = None) -> Limits:
    """The limits, with any the environment sets that are whole numbers in
    bounds. One out of bounds is ignored, never stretched."""
    env = os.environ if env is None else env
    out = Limits()
    for key, (attr, _default, low, high) in _ENV.items():
        raw = (env.get(key) or "").strip()
        if raw.isdigit() and low <= int(raw) <= high:
            setattr(out, attr, int(raw))
    return out


# --- the check of the text ----------------------------------------------------


class Refused(ValueError):
    """A query Ask does not send; the text says why, for a person."""


_FIRST_WORDS = frozenset({"select", "with", "describe", "desc"})
# Words that are refused wherever they stand outside a string.
_REFUSED_WORDS = {
    "outfile": "writing to a file is not allowed",
    "settings": "a query cannot change its own settings here: the limits are fixed",
    "format": "the answer's format is set by Plenum",
}
# Functions and table functions that reach outside the store, read another
# table by its name, or call out to a service. Lower case: ClickHouse matches
# some names in any case, and refusing more is safe.
_REFUSED_FUNCTIONS = frozenset(
    name.lower()
    for name in (
        "url urlCluster remote remoteSecure cluster clusterAllReplicas file fileCluster "
        "filesystem s3 s3Cluster gcs cosn oss ossCluster azureBlobStorage "
        "azureBlobStorageCluster hdfs hdfsCluster hive mysql postgresql sqlite mongodb redis "
        "jdbc odbc input executable executablePool dictionary merge loop "
        "mergeTreeIndex mergeTreeProjection mergeTreeAnalyzeIndexes mergeTreeAnalyzeIndexesUUID "
        "mergeTreeCodecBlockCounts mergeTreeTextIndex mergeTreePartInfo "
        "iceberg icebergS3 icebergAzure icebergHDFS icebergLocal icebergCluster "
        "icebergS3Cluster icebergAzureCluster icebergHDFSCluster icebergLocalCluster "
        "deltaLake deltaLakeS3 deltaLakeAzure deltaLakeLocal deltaLakeCluster "
        "deltaLakeS3Cluster deltaLakeAzureCluster hudi hudiCluster paimon paimonS3 "
        "paimonAzure paimonHDFS paimonLocal paimonCluster paimonS3Cluster paimonAzureCluster "
        "paimonHDFSCluster arrowFlight ytsaurus bigquery kafka nats rabbitmq "
        "prometheusQuery prometheusQueryRange timeSeriesData timeSeriesMetrics "
        "timeSeriesSamples timeSeriesSelector timeSeriesTags viewIfPermitted "
        "joinGet joinGetOrNull hasColumnInTable catboostEvaluate naiveBayesClassifier "
        "getMacro getServerSetting getClientHTTPHeader filesystemAvailable "
        "filesystemCapacity filesystemUnreserved"
    ).split()
)
# Whole families, by how their names begin: dictionaries (which may be
# loaded from anywhere) and the functions that call a model service.
_REFUSED_PREFIXES = ("dict", "ai")
# Databases that are never Plenum's, whatever the store holds.
_ALWAYS_OTHER = frozenset({"system", "information_schema", "default"})


@dataclass
class _Token:
    kind: str  # word (a bare name), name (a quoted name), text, number, mark
    value: str


def _tokens(sql: str) -> list[_Token]:
    """The query in pieces: names, quoted names, strings, numbers and marks,
    with comments dropped. Raises Refused on what it does not read."""
    out: list[_Token] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                raise Refused("a comment is not closed")
            if "/*" in sql[i + 2 : j]:
                raise Refused("a comment inside a comment is not allowed")
            i = j + 2
        elif c in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == "\\":
                    j += 2
                    continue
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:  # doubled: the mark itself
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                raise Refused("a quoted string or name is not closed")
            body = sql[i + 1 : j]
            out.append(_Token("text" if c == "'" else "name", body))
            i = j + 1
        elif c.isalpha() or c == "_":
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] == "_"):
                j += 1
            out.append(_Token("word", sql[i:j]))
            i = j
        elif c.isdigit():
            j = i + 1
            while j < n and (sql[j].isalnum() or sql[j] in "._"):
                if sql[j] in "eE" and j + 1 < n and sql[j + 1] in "+-":
                    j += 1
                j += 1
            out.append(_Token("number", sql[i:j]))
            i = j
        elif c in "#$":
            raise Refused(f"the character {c} is not allowed outside a string")
        else:
            out.append(_Token("mark", c))
            i += 1
    return out


def check_sql(sql: str, database: str, databases: list[str] | tuple[str, ...] = ()) -> str:
    """The query as it will be sent, or Refused with why. `database` is
    Plenum's; `databases` every database the store has (any other one named
    is refused; system, information_schema and default always are)."""
    text = (sql or "").strip()
    if not text:
        raise Refused("the query is empty")
    if len(text) > MAX_SQL:
        raise Refused(f"the query is longer than {MAX_SQL:,} characters")
    toks = _tokens(text)
    while toks and toks[-1].kind == "mark" and toks[-1].value == ";":
        toks.pop()
        text = text.rstrip().removesuffix(";").rstrip()
    if any(t.kind == "mark" and t.value == ";" for t in toks):
        raise Refused("one statement at a time")
    first = next((t for t in toks if not (t.kind == "mark" and t.value == "(")), None)
    if first is None or first.kind != "word" or first.value.lower() not in _FIRST_WORDS:
        raise Refused("only a query that reads is sent: it begins with SELECT, WITH or DESCRIBE")
    others = {d.lower() for d in databases} | _ALWAYS_OTHER
    others.discard(database.lower())
    for k, t in enumerate(toks):
        after = toks[k + 1] if k + 1 < len(toks) else None
        if t.kind not in ("word", "name"):
            continue
        low = t.value.lower()
        called = after is not None and after.kind == "mark" and after.value == "("
        if t.kind == "word" and low in _REFUSED_WORDS and not called:
            raise Refused(f"{t.value.upper()}: {_REFUSED_WORDS[low]}")
        if called and (low in _REFUSED_FUNCTIONS or low.startswith(_REFUSED_PREFIXES)):
            raise Refused(
                f"{t.value}() is not allowed: Ask reads Plenum's own tables and nothing "
                "outside them"
            )
        if after is not None and after.kind == "mark" and after.value == "." and low in others:
            raise Refused(
                f"{t.value} is another database: Ask reads only Plenum's ({database}). "
                "list_store_tables lists its tables."
            )
    return text


# --- the tables ---------------------------------------------------------------


@dataclass
class StoreColumn:
    name: str
    type: str
    description: str = ""


@dataclass
class StoreTable:
    name: str
    description: str = ""
    rows: int | None = None
    columns: list[StoreColumn] = field(default_factory=list)


@dataclass
class StoreTables(Result):
    action: str = "store_tables"
    database: str = ""
    tables: list[StoreTable] = field(default_factory=list)
    source: str = "store"  # store: read from the store itself; design: Plenum's own list
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _hidden(name: str, description: str) -> bool:
    """Tables a reader is told to leave alone: Plenum's working tables (their
    description says "Not for reading") and a half-made swap."""
    return "not for reading" in description.lower() or name.endswith("__new")


def store_tables(
    conn: psycopg.Connection,
    tables: list[str] | None = None,
    store: Any = None,
) -> StoreTables:
    """The tables of Plenum's database in the store, as the store has them,
    with each table's and column's description. `tables` names the tables
    to give, each column described in full; without it every table is given
    and each column by name and type only, which keeps the whole list short
    enough for a model to read at once. If the store will not list its own tables, Plenum's own
    design is given instead, and the result says so."""
    wanted = {t.lower() for t in tables or []}
    result = StoreTables()
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "ask")
        except StoreError as exc:
            result.problems.append(str(exc))
            return result
    result.database = store.database
    try:
        try:
            listed = store.query(
                "SELECT name, comment, total_rows FROM system.tables "
                "WHERE database = {d:String} ORDER BY name",
                {"d": store.database},
            )
            cols = store.query(
                "SELECT table, name, type, comment FROM system.columns "
                "WHERE database = {d:String} ORDER BY table, position",
                {"d": store.database},
            )
        except StoreError as exc:
            result.source = "design"
            result.notes.append(
                "The store would not list its own tables, so this is Plenum's own list of "
                f"what it publishes; a table added by anyone else is not in it ({exc})."
            )
            listed = [
                (t.name, t.description, None)
                for t in design.BY_ALL.values()
                if not _hidden(t.name, t.description)
            ]
            cols = [
                (t.name, c.name, c.type, c.description)
                for t in design.BY_ALL.values()
                for c in t.columns
            ]
    finally:
        if opened is not None:
            opened.close()
    by_table: dict[str, list[StoreColumn]] = {}
    for table, name, typ, comment in cols:
        full = table.lower() in wanted
        by_table.setdefault(table, []).append(
            StoreColumn(name, str(typ), (comment or "") if full else "")
        )
    for name, comment, rows in listed:
        if _hidden(name, comment or "") or (wanted and name.lower() not in wanted):
            continue
        result.tables.append(
            StoreTable(
                name,
                comment or "",
                None if rows is None else int(rows),
                by_table.get(name, []),
            )
        )
    if not result.tables and not wanted:
        result.notes.append(
            "The store has none of Plenum's tables yet: nothing has been published. A person "
            "publishes a building on the Publish page."
        )
    missing = wanted - {t.name.lower() for t in result.tables}
    if missing:
        result.notes.append("No such table: " + ", ".join(sorted(missing)))
    return result


def tables_text(r: StoreTables) -> str:
    """The list as a model reads it best: a line or two a table, and a line a
    column only for the tables asked for by name. JSON of the same is twice
    as long and no clearer."""
    if r.problems:
        return "The store could not be read: " + " ".join(r.problems)
    out = [f"Plenum's database in the store: {r.database}. Unqualified names are its tables."]
    out += r.notes
    for t in r.tables:
        rows = "" if t.rows is None else f" ({t.rows:,} rows)"
        out.append(f"\n{t.name}{rows}: {t.description}")
        if any(c.description for c in t.columns):
            out += [f"  - {c.name} {c.type}: {c.description}" for c in t.columns]
        else:
            out.append("  columns: " + ", ".join(f"{c.name} {c.type}" for c in t.columns))
    return "\n".join(out)


def _databases(store: Any) -> list[str]:
    """Every database the store has, to refuse a query that names another.
    When the store will not say, the fixed list is still refused."""
    try:
        return [r[0] for r in store.query("SELECT name FROM system.databases")]
    except StoreError:
        return []


# --- a query ------------------------------------------------------------------


@dataclass
class QueryResult(Result):
    action: str = "query_store"
    sql: str = ""
    columns: list[str] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    rows: list[list[Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False  # rows past the limit were left out
    rows_read: int = 0
    elapsed_ms: int = 0
    limits: dict[str, int] = field(default_factory=dict)
    refused: bool = False  # the text was not sent
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _plain(v: Any) -> Any:
    """A value as JSON can carry it."""
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        # the store's times are UTC, and the client gives them without a zone
        return (v if v.tzinfo else v.replace(tzinfo=dt.UTC)).isoformat()
    if isinstance(v, (dt.date, dt.time)):
        return v.isoformat()
    if isinstance(v, (uuid.UUID, ipaddress.IPv4Address, ipaddress.IPv6Address)):
        return str(v)
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    if isinstance(v, dict):
        return {str(k): _plain(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_plain(x) for x in v]
    return str(v)


def record(conn: psycopg.Connection, kind: str, text: str) -> None:
    """Keep in Activity that a person asked (`question`) or that a query was
    run for them (`query`): the words or the SQL, never what came back. Only
    for a connection that says who it is working for, as with every change
    Activity keeps (docs/activity.md); Plenum's own work is not recorded."""
    label = " ".join((text or "").split())[:LABEL_CHARS]
    try:
        with conn.cursor() as cur:
            cur.execute(
                "insert into activity (txid, at, actor, via, tbl, kind, op, n, labels) "
                "select txid_current(), transaction_timestamp(), a, "
                "coalesce(nullif(current_setting('plenum.via', true), ''), 'unknown'), "
                "'ask', %s, 'I', 1, jsonb_build_array(%s::text) "
                "from (select nullif(current_setting('plenum.actor', true), '') as a) w "
                "where a is not null",
                (kind, label),
            )
        conn.commit()
    except psycopg.Error:
        conn.rollback()  # a record that could not be kept does not stop the answer


def run_query(
    conn: psycopg.Connection,
    sql: str,
    store: Any = None,
    lim: Limits | None = None,
) -> QueryResult:
    """One read-only query against Plenum's database in the store (the
    module's note says how it is held to reading). Every query that is sent
    is kept in Activity under the person it was run for; its rows are not."""
    lim = lim or limits()
    result = QueryResult(
        sql=(sql or "").strip(),
        limits={
            "max_seconds": lim.max_seconds,
            "max_rows": lim.max_rows,
            "max_rows_to_read": lim.max_rows_to_read,
        },
    )
    opened = None
    if store is None:
        try:
            store = opened = core.open_store(conn, "ask")
        except StoreError as exc:
            result.problems.append(str(exc))
            return result
    try:
        try:
            result.sql = check_sql(sql, store.database, _databases(store))
        except Refused as exc:
            result.refused = True
            result.problems.append(f"refused: {exc}")
            return result
        record(conn, "query", result.sql)
        try:
            got = store.read_only(
                result.sql,
                lim.max_seconds,
                lim.max_rows,
                lim.max_rows_to_read,
                MAX_RESULT_BYTES,
            )
        except StoreError as exc:
            result.problems.append(_explain(str(exc), lim))
            return result
    finally:
        if opened is not None:
            opened.close()
    result.columns = got.columns
    result.types = got.types
    result.rows = [[_plain(v) for v in row] for row in got.rows]
    result.row_count = len(result.rows)
    result.truncated = got.truncated
    result.rows_read = got.rows_read
    result.elapsed_ms = got.elapsed_ms
    return result


_CODE = re.compile(r"Code: (\d+)\. DB::Exception: (.*?)(?: \(([A-Z_]+)\))?(?: \(for url .*)?$")


def _explain(error: str, lim: Limits) -> str:
    """The store's refusal, with a line first that a person can act on."""
    m = _CODE.search(error)
    said = m.group(2) if m else error
    name = (m.group(3) if m else "") or ""
    if name == "TIMEOUT_EXCEEDED":
        lead = (
            f"stopped after {lim.max_seconds} seconds: ask for less (a shorter range, fewer points)"
        )
    elif name in ("TOO_MANY_ROWS", "TOO_MANY_ROWS_OR_BYTES"):
        lead = (
            f"it would read more than {lim.max_rows_to_read:,} rows: narrow it (a building, a "
            "shorter range)"
        )
    elif name == "READONLY":
        lead = "refused by the store: Ask only reads"
    elif name in ("UNKNOWN_TABLE", "UNKNOWN_IDENTIFIER", "UNKNOWN_DATABASE"):
        lead = "no such table or column: list_store_tables lists them"
    else:
        lead = "the store did not run it"
    return f"{lead}. The store said: {said}"[:600]


def for_model(r: QueryResult, chars: int = MODEL_CHARS) -> str:
    """What the model is shown of a result: every row while they fit in
    `chars`, else the first ones and a note of how many it was not shown."""
    import json

    if r.problems:
        return json.dumps({"ok": False, "problems": r.problems, "sql": r.sql})
    head = {
        "columns": r.columns,
        "types": r.types,
        "row_count": r.row_count,
        "truncated": r.truncated,
        "rows_read": r.rows_read,
        "elapsed_ms": r.elapsed_ms,
    }
    if r.truncated:
        head["note"] = (
            f"Only the first {r.row_count} rows came back (the limit); there are more. "
            "Say so, or aggregate."
        )
    rows = r.rows
    shown = len(rows)
    while True:
        body = {**head, "rows": rows[:shown]}
        if shown < len(rows):
            body["shown_to_you"] = (
                f"you are shown the first {shown} of {len(rows)} rows; the person sees "
                "all of them in a table under your answer"
            )
        text = json.dumps(body, default=str)
        if len(text) <= chars or shown == 0:
            return text[:chars]
        shown = max(0, min(shown - 1, int(shown * chars / len(text))))


# --- what the agent is told -----------------------------------------------------

# What the Ask page offers to start with. They show the model and its links
# as well as the samples, and each has an answer in the sample building
# (`plenum demo`, with its made-up values); on another building the model
# finds the nearest thing or says there is none.
SAMPLE_QUESTIONS = (
    "What does AHU-1 serve?",
    "Which rooms are served by VAV-201?",
    "Which zones ran warmest yesterday?",
    "Show AHU-1's supply air temperature by hour over the last day.",
    "How many points does each piece of equipment have?",
    "What tables are in the store, and what does each hold?",
)

LIST_TOOL = "list_store_tables"
QUERY_TOOL = "query_store"
TOOLS = (LIST_TOOL, QUERY_TOOL)

LIST_DESCRIPTION = (
    "The tables of Plenum's data foundation (ClickHouse) and their columns, read from the "
    "store itself, with the description Plenum writes on each table. Call it first with no "
    "arguments for every table, then with `tables` (names) for just those tables with each "
    "column described: what it holds and how tables join. Reads only."
)
QUERY_DESCRIPTION = (
    "Run one read-only ClickHouse SQL query on Plenum's data foundation. One SELECT (or "
    "WITH ... SELECT, or DESCRIBE); unqualified table names are Plenum's database. No other "
    "database, no table functions that reach outside the store, no SETTINGS or FORMAT. It "
    f"stops after {MAX_SECONDS} seconds, returns at most {MAX_ROWS:,} rows (truncated says "
    f"when there were more) and may read at most {MAX_ROWS_TO_READ:,} rows: aggregate in "
    "the query and filter point_data by point and time. The person sees every row returned "
    "as a table, and a chart when the first column is a time or a label and the rest are "
    "numbers. Reads only."
)

INSTRUCTIONS = f"""\
You answer questions about buildings from Plenum's data foundation, a
ClickHouse database that Plenum publishes its building model and point data
to. You have two tools: {LIST_TOOL} and {QUERY_TOOL}. You read only; you
change nothing and there is nothing else you can reach.

How to work:
- Call {LIST_TOOL} first in a conversation, and again with `tables` for the
  columns of the tables you will use. Never guess a column name.
- Write ClickHouse SQL. Aggregate in the query; a result is cut at
  {MAX_ROWS:,} rows. Give columns plain names with AS.
- Answer in a few plain sentences a facilities person reads, then stop. The
  rows of every query you ran are shown under your answer as a table (and a
  chart when they are numbers over time or by name), so do not repeat them
  in full: say what they show. Say which building, equipment or point you
  mean by name, never by id.
- When the store cannot answer (nothing published, the area not in
  coverage, no samples in the range), say so plainly. Never make up a value.

The tables that matter most:
- building, room, equipment, meter: one row per thing, names beside ids.
- serves: what serves what, every chain already walked (an air handler to
  the boxes and the rooms they feed). Use it for "what does X serve" and
  "what serves room Y"; never walk relationship hop by hop for that.
- zone, room_zone, loop, loop_member: zones of rooms; water and air loops.
- point: one row per point (what it is, its unit, its equipment or room in
  owner_id / owner_name / owner_kind). Points a building has now:
  removed_at IS NULL. totalized is true for a running total (a meter's dial):
  usage over a period is its last value minus its first, never a sum of its
  samples, and a drop means the counter started again. An energy or usage
  point with totalized false holds an amount for each interval: sum those.
  totalized null is undecided: look at its samples first (one that only rises
  is a running total), and say what you assumed.
- meter: is_generation is true for a meter of what the site produces (solar).
  It does not change building_total: say so when it matters to the answer.
- device: one row per device Plenum reads (controllers, drives, meters), with
  its building and address; device_serves: what each device controls and the
  rooms and zones it serves, already walked. Neither says whether a device is
  online: the newest point_data of its points says when a value last came.
- point_data: one row per sample (point_id, ts in UTC, val_num, val_bool,
  val_str, quality). It has no names: join point on point_id. It is large:
  always filter on point_id (through point) and a ts range, and aggregate
  (avg, min, max by hour or day with toStartOfHour, toStartOfDay).
  quality 'excluded' rows have no value; leave them out of an average.
- class: the definition of every class_id; coverage: what is published.
- Alarms: the store has no alarm list. A sample carries the device's flags
  in_alarm, fault, overridden and out_of_service, and that is all.
- Plenum's own record of who changed what (Activity) is not in the store.

Now is {{now}} (UTC). "Yesterday" and "this week" are in UTC unless the
person says otherwise.
"""


def instructions(now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now(dt.UTC)
    return INSTRUCTIONS.replace("{now}", now.strftime("%Y-%m-%d %H:%M"))
