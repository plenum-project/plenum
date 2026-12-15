#!/bin/sh
# Started by the entrypoint when the analytics store runs beside Plenum
# (docker compose --profile analytics up). Gives the sample building made-up
# values, a week back and then one a minute, publishes the building and
# keeps its samples going to the store, so that Trends and Data quality
# have something to show (docs/docker.md, docs/demo.md).
#
# A real install has none of this: a node reads devices, and a timer runs
# `plenum publish stream` (runbook section 9).
set -u

say() { printf '%s\n' "$*"; }
building="Demo Building"
marker=/var/lib/plenum/.sample-streaming

# only the sample building gets made-up values; anything else, stop here
plenum demo values >/dev/null 2>&1 || exit 0

# the store may still be starting
tries=0
until plenum publish test >/dev/null 2>&1; do
  tries=$((tries + 1))
  if [ "$tries" -ge 36 ]; then
    say "Simulated values: the analytics store did not answer; none were written."
    exit 0
  fi
  sleep 5
done

while true; do
  if plenum demo values --commit >/dev/null 2>&1; then
    if [ ! -f "$marker" ]; then
      for area in spatial mechanical utilities wiki; do
        plenum publish "$area" "$building" --commit >/dev/null 2>&1
      done
      if plenum publish start "$building" --commit >/dev/null 2>&1; then
        : > "$marker"
        plenum publish stream >/dev/null 2>&1
        say "Simulated values: the sample building has a week of made-up values and a new"
        say "one every minute. Open Trends and Data quality. Nothing in them is measured."
      fi
    else
      plenum publish stream >/dev/null 2>&1
    fi
  fi
  sleep 60
done
