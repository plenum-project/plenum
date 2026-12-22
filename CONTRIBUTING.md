# Contributing

Thanks for looking. Plenum is early; the most useful contributions right now
are adapters for spatial sources you run, connectors for BMS platforms you run,
and corrections to the model where it doesn't fit your buildings.

## Ground rules

- **Don't reinvent the wheel.** If a standard or a maintained library already
  answers the question, use it: Brick for classes, relationships and SHACL
  shapes (loaded from the release, not retyped); Haystack's published defs
  for tags; QUDT for units; `brickschema` for the Brick↔Haystack crosswalk
  and validation; `phable` for Haystack, `bacpypes3`/`BAC0` for BACnet.
  Writing our own is the last resort, and a PR that does so says why.
- **Site-specific anything stays out.** No point lists, IP addresses,
  hostnames, credentials or site names in this repository. If a test needs
  data, add a small synthetic example under `examples/`.
- **The core stays source-agnostic.** If a change to a core table only makes
  sense for one product (one CMMS, one BMS vendor), it belongs in an adapter
  or connector, not the core.
- **Changes to a contract are versioned.** `adapters/base.py` and
  `connectors/base.py` are what other people implement. A breaking change to
  either is a major version and needs a migration note.
- **Migrations are forward-only.** Add a new `NNNN_description.sql`; never
  edit an applied one.

## Setup

Work happens on a fork: only maintainers can change this repository.
Fork `plenum-project/plenum` on GitHub (the **Fork** button), then:

```bash
git clone https://github.com/<your-account>/plenum
cd plenum
git remote add upstream https://github.com/plenum-project/plenum
python -m venv .venv && source .venv/bin/activate
pip install -c constraints.txt -e ".[dev]"
pip install --no-deps -e node/distech
```

The last line is the Distech client Plenum learns with; a few tests need it.

`constraints.txt` holds the version of every library Plenum and its extras
install, the ones the tests last passed with; CI installs with it, and so
do the runbook, the image and a release (it is attached beside the
wheels). Refresh it when a library is to move, in a pull request of its
own or with the change that needs it: in a new, empty venv, install with
no constraints and every extra, run the full suite, then write what was
installed:

```bash
python3 -m venv /tmp/fresh && /tmp/fresh/bin/pip install -U pip
/tmp/fresh/bin/pip install -e ".[dev,brick,s223,bacnet,distech,modbus,xlsx]"
/tmp/fresh/bin/pip install --no-deps -e node/distech
PATH=/tmp/fresh/bin:$PATH pytest
/tmp/fresh/bin/pip freeze --exclude-editable | grep -viE '^plenum' > /tmp/freeze.txt
```

Keep the comment at the top of `constraints.txt` and put the list under
it. Check that it still resolves on the oldest Python Plenum supports
(`python3.11 -m venv …; pip install --dry-run -c constraints.txt ".[dev]"`).
A library's next major version (next minor before 1.0) also needs its cap
in `pyproject.toml` moved, after the tests pass with it.

Tests that touch the database need a throwaway Postgres (16+):

```bash
export PLENUM_TEST_DATABASE_URL=postgresql://plenum@localhost:5432/plenum_test
pytest
```

They are skipped when the variable is unset. The tests that publish to the
data foundation also need a throwaway ClickHouse, and are skipped without it:

```bash
export PLENUM_TEST_CLICKHOUSE_URL=http://plenum@localhost:8123/plenum_test
```

CI runs both, so a pull request is tested against Postgres and ClickHouse
even when your machine has neither. `ruff check .` and
`ruff format --check .` must pass.

A migration that adds a table also says whether Activity keeps its changes
(`docs/activity.md`): either it creates the three `activity_` triggers on
the table and the table is named in `src/plenum/ops/activity.py`, or the
table is listed there under `NOT_KEPT` with the reason. A test checks that
every table is in one list.

The same migration says whether the table moves the model's count of
changes (`src/plenum/ops/model_stamp.py`): `select watch_model('the_table');`
for a table of the model, or a line under `NOT_WATCHED` for one that
Plenum, a job or a node writes all the time. Home and Publish keep what
they worked out until that count moves. A test checks this too.

The web app is in `ui/` (React, Vite, TypeScript; Node 22). After changing
it, `cd ui && npm ci && npm run build`: the build is what `plenum web`
serves, and a few tests read the screens' source to check that the Help
pages name controls that exist. `ui/README.md` has the dev server.

CI runs, on every pull request: the web app build, `ruff check`, `ruff
format --check`, `pytest`, `npm audit` and `pip-audit` (known
vulnerabilities in dependencies), and `detect-secrets` (nothing that looks
like a credential is committed). It also builds the Docker image and
starts it with `docker compose up`, on Intel and on ARM, and checks that
the sign-in it prints works (`docker/smoke-test.sh`, and `docker/smoke-test-values.sh` for the
analytics option; run it yourself after
`docker compose up -d --build --wait` when you change `Dockerfile`,
`compose.yaml` or `docker/`).

The two packages under `node/` are installed on a VOLTTRON node, not with
Plenum, so each has its own `pyproject.toml` and tests and is set up from
its own folder (`node/credentials/README.md`, `node/distech/README.md`). CI
runs both on Python 3.10 to 3.12. All three packages carry one version
number; change it in all of them together (`tests/test_versions.py` checks).

New to the code? `docs/README.md` is the reading order, and the
"What's here" table in `docs/tour.md` is the map of the source.
`ROADMAP.md` says what is planned and where help is most wanted.

## Adding an adapter

1. Implement `LocationAdapter` from `plenum/adapters/base.py` in a new module
   under `plenum/adapters/` (or a separate package if the dependency is heavy).
2. Yield `LocationRecord`s with the source's own ids and a Brick class local
   name. Put anything the source knows beyond name/class/parent into
   `attributes`; the loader records provenance.
3. Add a synthetic example and a test that loads it.

## Adding a connector

Read `docs/connector-interface.md` first. The interface is a draft; propose
changes there before building against it.

## Pull requests

1. Bring your fork up to date: `git fetch upstream`, then branch from
   `upstream/main`.
2. Commit on the branch, push it to your fork, and open a pull request
   against `plenum-project/plenum` `main`.
3. CI must pass. A maintainer reviews and merges; nobody pushes to `main`.

One change per PR. Say what it does and why in the description; link an
issue if there is one. The template asks what the change exposes: answer
it, "nothing" included. Before a large change, open an issue first so the
approach is agreed before the work is done. Sign off commits (`git commit -s`) to certify the
[Developer Certificate of Origin](https://developercertificate.org/).

## Decisions

Design decisions live in `docs/`. If a PR changes a decision, update the doc
in the same PR.

## Releases

Maintainers release. A change that alters what is installed moves the
version in the same PR (all three packages, see Setup); a docs-only change
does not. `docs/runbook.md` has a row per release saying what an installed
site must do.

## Conduct and security

`CODE_OF_CONDUCT.md` applies to everyone taking part. A vulnerability is
reported privately, never in an issue: `SECURITY.md` says how.
