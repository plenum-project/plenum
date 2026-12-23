# Activity: who changed what

Built in 0.26.0 (migration 0064). The page's own instructions are its Help
page (`src/plenum/help/activity.md`); this is the design and its limits.

## What it is for

A model that several people and their AI assistants edit needs one place
that answers "who changed this, and when". Before 0.26.0 the answer was
scattered: some twenty tables carry a `created_by` or `updated_by` column,
operator edits of spaces had their own trail, and devices, bindings,
settings and most equipment changes had nothing. Nobody could list what an
assistant did in a session.

Activity is that one place. It lists every change to the model and the
setup, newest first, with who made it and how.

## How it is kept

**The database keeps it, not the code that makes the change.** Each table
that holds the model or the setup has three statement-level triggers
(after insert, update, delete). When a connection that says who it is
working for changes rows of such a table, the trigger adds to the
`activity` table: one row for each transaction, table and kind of change,
with a count and the names of up to five of the rows.

**A connection says who it is working for.** `plenum.db.connect()` sets
two session values, `plenum.actor` and `plenum.via`, from a context
variable (`plenum.db.acting`). These set it:

| Front | Who | How it reads |
|---|---|---|
| the web app, on every signed-in request | the signed-in user | the web app |
| the agent in the web app (`/api/agent/…`) | the user who asked | the agent in Plenum |
| the MCP server over HTTP | the owner of the access token | an AI assistant |
| the MCP server over stdio (`plenum serve`) | the operating-system login | an AI assistant |
| the command line | the operating-system login | the command line |

**A connection that says nothing is not recorded.** Plenum's scheduled
work (the send to the store, the data quality checks, the virtual points,
maintenance) and what a node sends run without an actor, so their writes
add nothing. That is the rule that keeps the list a list of what people
did.

**The read side puts a transaction back together.** `ops/activity.py`
groups the rows of one transaction into one entry and words it: a line for
each kind of thing ("Equipment", "Points", "Devices") with how many were
added, changed or removed. One load is one entry however many statements
it ran.

Sign-ins are not copied. They have been written to `auth_event` since
sign-in was built, and the page reads them from there when an admin asks
for them.

## Why triggers

Two other ways were considered and set aside.

- **A union of the existing `_by` columns.** No new writes, but it would
  have left out devices, bindings, settings, removals of any kind, and
  everything a later table forgets to carry. A list with holes is worse
  than none: its silence reads as "nothing happened".
- **Recording in each route, tool and command.** It can say more (the
  intent, not only the rows), but there are four fronts and over 140
  operations, and each new one would have to remember. The first one that
  forgot would be a hole nobody sees.

With triggers nothing has to remember. A table added later is covered by
naming it in its own migration, and a test (`tests/test_activity.py`)
fails until every table in the schema is listed either as kept
(`KEPT_TABLES`) or as not kept, with the reason (`NOT_KEPT`).

## What is kept, and what is not

Kept: spaces, equipment, points, meters, loops and collections, links,
attributes and their definitions, mappings, loads, nodes, devices, learned
points, tuning profiles, Modbus templates, units, virtual points and their
templates, point adjustments, corrections of stored history, data quality
rules, custom checks, critical points, the automatic cleaning switches,
decisions about findings, fills and exclusions (those Plenum made by the
owner's rule included, as "Plenum, by rule"),
sampling rules, streaming, the Wiki, publishes, Brick deviations and
releases; and, for admins only, settings, users, access tokens,
credentials and node tokens.

Also kept, though no table changes (0.46.0): each question asked on the
Ask page and each query run against the data foundation for a person (Ask,
the `query_store` tool, `plenum store-query`), with the words or the SQL
and never what came back. `ops/ask.py` writes these rows itself, with
`tbl = 'ask'` (`RECORDED` in `ops/activity.py`), and only for a connection
that says who it works for, as the triggers do.

Not kept, on purpose (the full list with reasons is `NOT_KEPT`):

- what Plenum's own jobs and the nodes write;
- drafts: proposals and import plans. What is accepted shows as the change
  it makes;
- copies: the published rows (the publish itself is kept), Brick's classes;
- sessions, and the credential store's own trail, which stays where it is;
- where a box sits on a diagram.

## What a row holds, and what it never holds

A row holds who, how, when, the table, the kind of change, a count, and up
to five names. A name is a name, label, code, username or a setting's key.
It is never a value: not a setting's value, not a password hash, not a
token, not a credential. The trigger reads only the naming columns.

## Limits

- **It says that something changed, not what it was before.** There are no
  before and after values. Keeping them means copying every row that
  changes, including ones that hold secrets, and deciding for each column
  whether it may be shown. A point's formula and a Wiki page already keep
  their history; fills and history corrections can be undone. If before
  and after values are wanted for the model, that is a later, separate
  piece of work.
- **It begins at the upgrade.** Nothing earlier is reconstructed. The page
  shows the date of the first entry.
- **Names are of the first five rows.** Finding by name looks in those, so
  a point that was the 200th of a bulk change is in the count and not in
  the names.
- **A name is as it was at the time of the change,** except a removed
  row's attribute or link, which is named by its entity only while the
  entity still exists.
- **The command line names the operating-system login,** which is whoever
  ran the command on the host, not a Plenum user.
- **A change made straight in the database** (`psql`) carries no actor and
  is not listed. Activity is a record of what was done through Plenum, not
  a tamper-proof audit log: a database administrator can change or delete
  its rows.
- **It is kept for 400 days.** `plenum-web` drops older rows once an hour.

## What it costs

A statement by a connection with no actor pays one check and returns. With
an actor, a statement pays for one small insert or update. Measured on a
test host: 5,000 one-row inserts in one transaction, followed by one
statement changing all of them, took 0.43 s with no actor and 1.13 s with
one. Once a transaction's row for a table has its five names, a further
statement only adds to its count. Samples are not on the list of tables,
so the busiest writes in Plenum pay nothing.

## Where it shows

- The **Activity** page, in the menu above Settings, for everyone who
  signs in.
- `plenum activity` in a shell.
- The `activity` tool for an assistant over MCP and for the agent in
  Plenum. The setup and sign-ins are returned only to an admin's own
  token.

## Found while building it

`plenum load-attributes` said "refused — nothing was changed" when some
rows of the file matched nothing, although the rows that did match had
been written. Activity showed the write. The command now says what it
loaded and names the rows that matched nothing.
