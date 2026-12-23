# Ask: questions answered from the data foundation

Built in 0.46.0. The page's own instructions are its Help page
(`src/plenum/help/ask.md`); this is the design, the guard that keeps it to
reading, and its limits.

## What it is for

Plenum publishes its model and its point data to a data foundation
(ClickHouse) for agents and analysts to read ([`publish.md`](publish.md),
"Who reads it"). Ask is the quickest way to see that work: a person types
a question in plain words, an agent reads the store's tables, writes SQL,
runs it, and answers. It is for testing an AI agent on the data, the model
and its links, and for someone trying Plenum in Docker to get a feel for
what it can do.

The rule between the two agents in Plenum: **the agent panel is for
Plenum** (building and correcting the model, with every tool Plenum has),
**Ask is for the store** (reading what is published, with two tools and
nothing else).

## How it works

- **The same agent loop and model connection as the panel** (`agent.py`):
  any provider on Settings, Model connection, over the Messages API or
  chat completions. `AskAgent` has its own short instructions and two
  tools:
  - `list_store_tables`: the tables of Plenum's database, read from the
    store's own `system.tables` and `system.columns`, with the
    descriptions Plenum writes on every table and column. A table added
    later, by Plenum or by anyone, is listed the day it is there. Tables
    whose description says "Not for reading" (Plenum's working tables,
    `history_landing` and `history_map`) and half-made swaps (`…__new`)
    are left out. If the store's account may not read its own system
    tables, Plenum's design (`publish/design.py`) is given instead and the
    answer says so. With no arguments every table is given with its
    columns' names and types; with `tables`, only those, with each
    column's description. That keeps the first answer under the size a
    model is shown.
  - `query_store`: one read-only query, through the guard below.
- **Only those two run.** The agent is not given the MCP server at all, and
  its tool runner refuses every other name, whether the model names it
  directly or through the general `use_tool`.
- **What the model is shown, and what the person is shown.** The model
  gets a result's columns and rows while they fit in 20,000 characters,
  then the first rows and a note of how many more the person sees. The
  page gets every row returned (up to 1,000), the query and its timings,
  and draws a table, a CSV download and, when the first column is a time or
  a short label and the rest are numbers, a line or bar chart (drawn by the
  page itself; no chart library).
- **Conversations** live in the web app's memory, tied to the person who
  started them: another person sending the same conversation id starts a
  new one. One is dropped after an hour without a question, and at most
  200 are kept (the least recently used goes first). A reload or a restart
  loses them; nothing is saved. The agent panel's conversations follow the
  same rules from 0.46.0.
- **Who.** Every signed-in user, viewers included: it only reads. The chat
  route is a POST and is named as a reader's in `web.py`
  (`VIEWER_WRITES`). Settings stay an admin's.
- **Activity.** Each question and each query sent is kept in Activity
  (area **Ask**) under the person, with the words or the SQL. What came
  back is never kept. These rows are written by `ops/ask.py` itself
  (`record`), not by a trigger: asking changes no table.

The same capability is in the other fronts, through the same operation
(`ops/ask.py`): the MCP tools `list_store_tables` and `query_store`
(read-only, every role), and `plenum store-tables` and
`plenum store-query "SQL"` on the command line.

## The guard

The store account Plenum uses can write: it makes and swaps the published
tables. So reading is not left to the account. A query meets two checks.

**1. The text, before anything is sent** (`check_sql`). The query is cut
into names, quoted names, strings, numbers and marks, with comments read
past, and refused when:

- it is more than one statement (a trailing `;` is allowed);
- it does not begin with `SELECT`, `WITH` or `DESCRIBE`;
- it names another database: `system`, `information_schema`, `default`
  and every other database the store lists, in any case and quoted or not;
- it calls a function that reaches outside the store or reads another
  table by name: `url`, `remote`, `remoteSecure`, `cluster`, `file`, `s3`,
  `hdfs`, `mysql`, `postgresql`, `jdbc`, `odbc`, `executable`, `input`,
  `merge`, the lake formats, `dictionary` and every `dict…` function,
  `joinGet`, the `ai…` functions, and others (the list is in the module);
- it has `SETTINGS`, `FORMAT` or `INTO OUTFILE`;
- it holds `#` or `$` outside a string (other comment and string forms
  that the check does not parse are refused rather than read past).

A word inside a string is only a word: `SELECT 'url(x)'` runs.

**2. The store, as it runs** (`ClickHouseStore.read_only`). The query is
sent with `readonly = 1` and the limits, in one request. ClickHouse applies
every setting a request carries before the query, and with `readonly = 1`
a query cannot change any of them: a `SETTINGS max_execution_time = 0`
clause or a `SET` is refused. (Plenum's own reads use `readonly = 2`,
under which a query may change its own settings; Ask does not.)

What a real ClickHouse (26.8) did with the text check out of the way, in
`tests/test_ask.py`:

| Query | `readonly = 1` alone |
|---|---|
| `INSERT`, `ALTER … DELETE`, `ALTER … ADD COLUMN`, `DROP TABLE`, `TRUNCATE`, `CREATE TABLE`, `OPTIMIZE`, `SYSTEM …` | refused |
| `SET …`, `SELECT … SETTINGS max_execution_time = 0`, `… readonly = 0`, `… max_result_rows = 0` | refused |
| `url()`, `remote()`, `s3()`, `mysql()`, `postgresql()`, `executable()` | refused |
| `KILL QUERY …` | **runs**: stopped by the text check |
| `SELECT … FROM system.users`, a table in another database | **runs**: stopped by the text check |
| `cluster('default', …)`, `SHOW GRANTS` | **runs**: stopped by the text check |
| `file('…')` | reaches ClickHouse's own folder check: stopped by the text check |
| two statements | refused by ClickHouse, and by the text check |

So the text check is what keeps a query to Plenum's own database, and the
store's read-only mode is what keeps it from changing anything. Neither is
enough alone.

## The limits

| | Default | Set by |
|---|---|---|
| Time a query may run | 30 seconds | `PLENUM_ASK_MAX_SECONDS` (1 to 600) |
| Rows returned | 1,000; the rest are left out and the answer says so | `PLENUM_ASK_MAX_ROWS` (1 to 100,000) |
| Rows the store may read for one query | 100 million | `PLENUM_ASK_MAX_ROWS_TO_READ` |
| Bytes returned | 50 MB | fixed |
| Length of a query | 20,000 characters | fixed |

A value out of its bounds is ignored. They are set in Plenum's environment
(`plenum.env` on a host installed by the runbook) and need a restart of
`plenum-web`. The store stops returning rows at a whole block, so it may
send a few more than the limit; Plenum drops them and marks the result as
cut.

## What it can and cannot answer

- **Can:** the model as published (buildings, rooms, floors, equipment,
  meters, what serves what with every chain walked, zones, loops,
  classes and their definitions, other names, facts), every point, and
  every sample in `point_data`, with what a person filled or excluded.
- **Can:** the devices of a building, their addresses and what each serves
  (`device`, `device_serves`, 0.48.1). Not whether one is online: only when
  a value last came from it.
- **Alarms:** the store has no list of alarms. A sample carries the
  device's flags `in_alarm`, `fault`, `overridden` and `out_of_service`,
  and Ask can find and count those.
- **Cannot:** anything not yet published (Ask reads the store, not
  Postgres); who changed what in Plenum (Activity is not in the store);
  Plenum's settings, users and data sources; anything outside Plenum's
  database in the store.

## Left out on purpose

Saved conversations, feedback on answers, favourite questions, uploads,
a choice of model per question, and answers shown word by word as they
are written. Each step (a query, the answer) is shown as it comes.
