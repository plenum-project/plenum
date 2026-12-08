# Security

Plenum GDF holds a model of a building, the addresses of its controllers, and
credentials for reading them. It is meant to run inside an owner's network.

## Reporting a problem

Report a vulnerability privately: on GitHub, **Security › Report a
vulnerability** on this repository. Do not open a public issue for it.

Say what you found, how to reproduce it, and which version (`plenum --version`).

## What is checked on every change

CI fails a change that does not pass all of these:

| Check | Tool | Catches |
|---|---|---|
| Static analysis | `ruff` with the `S` (flake8-bandit) rules | SQL built from strings, weak hashes, hardcoded secrets, unsafe deserialisation, shell injection |
| Python dependencies | `pip-audit` | packages with a published vulnerability |
| UI dependencies | `npm audit --audit-level=high` | the same, for what the UI is built from |
| Committed secrets | `detect-secrets` against `.secrets.baseline` | anything that looks like a credential |

Run them yourself before a pull request:

```sh
ruff check .
pip-audit --skip-editable
(cd ui && npm audit --audit-level=high)
git ls-files -z | xargs -0 detect-secrets-hook --baseline .secrets.baseline
```

A test password or an example value that the secrets check flags is added to
the baseline on purpose, after reading it: `detect-secrets scan
--exclude-files 'ui/package-lock\.json$' > .secrets.baseline`, and the diff of
that file is reviewed like code.

## What is reviewed before a release

Not automated, and not yet done (see `docs/plan.md`, "Security"): a written
threat model; every route checked for the role it requires; sign-in and
sessions, stored credentials and the master key, the agent's tools, file
uploads and the SQL layer read through; the running app probed for
injection, cross-site scripting and cross-site request forgery.

## How Plenum is built to be safe

- Every write goes through one operation layer, with a role check at the
  HTTP boundary and an edit log entry naming who did it.
- Values reach SQL as bound parameters, never as text in the statement.
- Device credentials are encrypted under a master key the service manager
  holds (`docs/runbook.md`, 8.6).
- The agent acts through the same operations as the screens, as a dry run
  unless told to commit, and cannot read stored secrets.
