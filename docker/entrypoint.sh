#!/bin/sh
# What the container runs (compose.yaml, docs/docker.md). On every start:
# create or upgrade the schema. On the first start only: build the sample
# building and make one admin, whose password is made up here and printed
# once. Then serve the web app.
set -eu

# `docker compose run plenum plenum status` and the like: run it and stop
if [ "$#" -gt 0 ]; then
  exec "$@"
fi

: "${PLENUM_DATABASE_URL:?set PLENUM_DATABASE_URL (compose.yaml does)}"

# compose.yaml hands the model settings through from the shell or a .env
# file. One that came through empty is taken away, so that Settings shows
# the field as free to fill in and not as "set by the server".
for name in PLENUM_LLM_PROVIDER PLENUM_LLM_MODEL PLENUM_LLM_BASE_URL \
            PLENUM_LLM_API_KEY PLENUM_LLM_MAX_TOOLS \
            ANTHROPIC_API_KEY AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY \
            AWS_SESSION_TOKEN AWS_REGION; do
  eval "value=\${$name-}"
  [ -n "$value" ] || unset "$name"
done

say() { printf '%s\n' "$*"; }

# Postgres is waited for by compose.yaml; without it, try for a minute
tries=0
until plenum migrate >/dev/null; do
  tries=$((tries + 1))
  if [ "$tries" -ge 12 ]; then
    say "Plenum could not reach its database. Nothing was started."
    exit 1
  fi
  sleep 5
done
say "Database ready."

# the key that stored passwords are encrypted with; kept in the volume
if [ ! -f "$PLENUM_MASTER_KEY_FILE" ]; then
  plenum secrets init >/dev/null || say "The master key was not made; stored passwords will be refused."
fi

users=$(plenum --json user list | python3 -c 'import json, sys; print(len(json.load(sys.stdin)["users"]))')

if [ "$users" = "0" ]; then
  # a first start: an empty Plenum gets the sample building (docs/demo.md)
  if [ "${PLENUM_TRY_SAMPLE:-yes}" = "no" ]; then
    say "No sample building, as asked: this Plenum starts empty."
  else
    plenum demo --commit >/dev/null \
      && say "Built the sample building." \
      || say "The sample building was not built: this Plenum already holds a model."
  fi

  name="${PLENUM_TRY_ADMIN:-admin}"
  password=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')
  printf '%s\n' "$password" | plenum user add "$name" --role admin >/dev/null
  say ""
  say "================================================================"
  say "  Plenum is ready:  http://localhost:${PLENUM_TRY_PORT:-8420}"
  say ""
  say "    username   $name"
  say "    password   $password"
  say ""
  say "  This password was made up for this install and is shown once,"
  say "  here. Change it under Settings > Users. If you lose it:"
  say "    docker compose exec plenum plenum user password $name"
  say "================================================================"
  say ""
  unset password
else
  say "Plenum is starting:  http://localhost:${PLENUM_TRY_PORT:-8420}"
fi

# `docker compose up` starts a ClickHouse beside Plenum (0.46.0; before,
# only with --profile analytics). When it is there and no data foundation is
# set yet, point Plenum at it. `docker compose up postgres plenum` leaves it
# out: its name then never answers, and Plenum starts without a store.
store_here() {
  [ -n "${PLENUM_TRY_STORE_HOST:-}" ] || return 1
  for _ in 1 2 3 4 5; do
    getent hosts "$PLENUM_TRY_STORE_HOST" >/dev/null 2>&1 && return 0
    sleep 1
  done
  return 1
}
if store_here; then
  python3 - <<'PY' || say "The data foundation was not set; set it under Settings > Data foundation."
import os

from plenum.db import connect
from plenum.ops import publish

with connect(os.environ["PLENUM_DATABASE_URL"]) as conn:
    if not publish.store_settings(conn).host:
        s = publish.set_store_settings(
            conn,
            os.environ["PLENUM_TRY_STORE_HOST"],
            os.environ["PLENUM_TRY_STORE_USER"],
            password=os.environ["PLENUM_TRY_STORE_PASSWORD"],
            actor="first start",
        )
        if s.problems:
            raise SystemExit("; ".join(s.problems))
        print("Data foundation set: the ClickHouse started beside Plenum.")
PY
  # and give the sample building values to show there, unless told not to
  if [ "${PLENUM_TRY_VALUES:-yes}" != "no" ]; then
    plenum-sample-values &
  fi
fi

exec plenum web --host 0.0.0.0 --port 8420
