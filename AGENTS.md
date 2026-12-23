# For an AI assistant reading this repository

Plenum GDF ("Plenum") is open software an owner of buildings runs on their
own host. It gathers building data (spaces, equipment, meters, the points
of BMS controllers), models it in Brick in Postgres, cleans it, and
publishes it to a data foundation (ClickHouse) that analysts and agents
read. The command, the Python package and the repository are all `plenum`.

This file says where things are, so you do not have to guess. Read what
your task needs; you do not need all of it.

## What are you here to do?

| Task | Read, in this order |
|---|---|
| Explain what Plenum is | `README.md`, then `docs/architecture.md` |
| Show someone Plenum quickly | `docs/docker.md`: `docker compose up` in a clone starts Plenum, Postgres, ClickHouse and the sample building with made-up values, and prints a sign-in. The agent and the Ask page need the person's own model API key (Settings, Model connection). Without Docker, `docs/demo.md`: `plenum demo --commit` in an empty database, then `plenum web` |
| Install it for someone | `docs/deploy.md` (what runs where), then `docs/runbook.md` sections 1 to 5a. The commands are meant to be run as written. |
| Upgrade an install | `CHANGELOG.md`, then the Upgrading section at the end of `docs/runbook.md`: `plenum upgrade` (from 0.46.0; a dry run unless `--commit`), and one row per release with what it needs |
| Back up or restore an install | `docs/runbook.md` section 11, then `docs/backup.md` for what the file does not hold |
| Add live data (devices, points) | `docs/runbook.md` section 8; `node/credentials/README.md` and `node/distech/README.md` for what is installed on a node |
| Publish to the data foundation | `docs/runbook.md` section 9, `docs/publish.md` |
| Read the data foundation | `docs/ask.md`: the `list_store_tables` and `query_store` tools (read-only, with limits), the Ask page, `plenum store-query` |
| Work in a running Plenum as its user's assistant | `docs/connect-an-assistant.md`, then call the `help` tool once connected |
| Use one screen | `src/plenum/help/<screen>.md`: the same text as the app's Help button |
| Change the code | `CONTRIBUTING.md`, then the "What's here" table in `docs/tour.md` |
| Find why something is the way it is | search `docs/decisions.md` (long, dated; do not read it through) |

`docs/README.md` is the full reading order for a person.

## Facts that are easy to get wrong

- **Never `pip install plenum`.** That name on PyPI is an unrelated
  project. Install the wheel from this repository's GitHub releases, or
  from a clone (`pip install -e ".[dev]"` after building `ui/`).
- **Postgres 16 or newer** is the only thing Plenum needs to build a
  model. VOLTTRON nodes (live data) and ClickHouse (publishing, Data
  quality, Trends, Ask) are added when wanted; `docs/deploy.md` says which
  pages need which.
- **Extras.** `plenum brick-load` needs the `brick` extra; the ASHRAE 223
  check needs `s223` (223 itself ships inside Plenum: `docs/ashrae-223.md`);
  learning BACnet
  devices needs `bacnet`. Runbook section 2 has the table.
- **Every page and API call needs a signed-in user.** No account ships.
  The first admin is made on the host: `plenum user add NAME --role admin`.
  The Docker first look makes one itself, `admin`, with a password made up
  at the first start and printed once in the container's output.
- **`docker compose up` is a first look, not an install.** It serves plain
  http on the person's own computer. There, Plenum commands are
  `docker compose exec plenum plenum …`, and an assistant that starts a
  program connects with `docker exec -i plenum plenum serve`.
- **On a host installed by the runbook, `plenum` is not on the PATH.** Give
  commands in full: `/opt/plenum/venv/bin/plenum …`, after
  `set -a; . /opt/plenum/plenum.env; set +a`.
- **Three wheels, one version.** `plenum` goes on the Plenum host. The two
  under `node/` go in a VOLTTRON node's environment, and only when a
  release's notes say the node packages changed.

## Working in a running Plenum (the MCP server)

Plenum has one service layer, `src/plenum/ops/`, and four fronts on it: the
web app's API (`web.py`), the command line (`cli.py`), the MCP server
(`mcp_server.py`) and the agent docked in the web app (`agent.py`). What
one can do, the others can.

- If your client sends every tool to the model and Plenum's list (about 200
  tools) is too much for it, connect to `https://<host>/mcp/lite` instead:
  three tools, `find_tool`, `read_tool` and `use_tool`, reach all the others
  under the same rules.
- Connect over HTTP at `https://<host>/mcp` with a user's access token, or
  on the host itself with `plenum serve` (stdio).
- Tools that write are **dry runs unless you pass `commit: true`**, and a
  commit over MCP is refused until an admin turns on **Allow builds over
  MCP**. Show the dry run to the person, and commit when they say go.
- The `help` tool returns the app's Help pages. Ask it before guessing how
  a screen or a workflow works.
- `skills/` holds step-by-step procedures (`SKILL.md` files) for whole
  jobs. `skills/README.md` lists them.
- A file you load must already be in Plenum's uploads folder.

## Changing the code

- Set up and run the checks as `CONTRIBUTING.md` says: `pytest` against a
  throwaway Postgres (`PLENUM_TEST_DATABASE_URL`), `ruff check .`,
  `ruff format --check .`, and `cd ui && npm ci && npm run build` after
  touching the web app.
- Logic goes in `src/plenum/ops/`; the four fronts only call it.
- The schema is `src/plenum/db/migrations/NNNN_name.sql`: plain SQL,
  forward-only. Add a new file; never edit an applied one.
- A new table is either kept by Activity or not, and says which
  (`docs/activity.md`). Kept: create the three `activity_` triggers on it
  in its own migration, as at the foot of `0064_activity.sql`, and add it
  to `_TABLE` in `src/plenum/ops/activity.py` with the name a person knows
  it by. Not kept: add it to `NOT_KEPT` there with the reason.
  `tests/test_activity.py` fails until one is done.
- A new table also moves the model's count of changes, or says why not
  (0.28.2, `src/plenum/ops/model_stamp.py`). Home and Publish keep what
  they worked out until that count moves, so a table of the model that is
  not watched shows a stale page. Watched: `select watch_model('the_table');`
  in its migration. Not watched (only for a table Plenum, a job or a node
  writes all the time and no published area reads): add it to
  `NOT_WATCHED` with who writes it. `tests/test_model_stamp.py` fails
  until one is done. A column that Plenum itself writes on a table of the
  model (a "last used", a job's progress) throws away what those pages
  keep each time it is written: watch that table for the other columns
  only, `select watch_model('the_table', 'col_a, col_b')`, and name it in
  `WATCHED_COLUMNS`. Diagnostics, System, **Model last changed** names the
  table when one is missed.
- Code that opens a database connection for a person does it inside
  `plenum.db.acting(who, via)`, so that what it changes is listed under
  them. Scheduled work and node routes do not.
- Nothing site-specific in the repository: no real building names,
  addresses, hostnames, point lists or credentials. Synthetic examples go
  in `examples/`.
- The core stays vendor-neutral. What only one product needs belongs in an
  adapter or a connector.
- A change that alters what is installed moves the version in all three
  packages (`tests/test_versions.py`) and, in the same pull request,
  updates: the screen's Help page, `CHANGELOG.md`, a row in the runbook's
  Upgrading table, and `docs/decisions.md` if a decision changed.
