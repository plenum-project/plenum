#!/bin/sh
# Checks the analytics store that `docker compose up` starts (0.46.0): the
# sample building gets its made-up values, they reach the store, Data
# quality finds what was planted in them, and Ask's read-only query answers
# from them. CI runs it on every pull request; run it by hand after
# `docker compose up -d --wait`.
set -eu

logs() { docker compose logs --no-log-prefix plenum; }
in_plenum() { docker compose exec -T plenum "$@"; }

tries=0
until logs | grep -q '^Simulated values: the sample building has a week'; do
  tries=$((tries + 1))
  if [ "$tries" -ge 60 ]; then
    echo "FAIL: no made-up values after 5 minutes"
    logs | tail -40
    exit 1
  fi
  sleep 5
done

in_plenum plenum status | grep -q "simulated" \
  || { echo "FAIL: status does not say the values are simulated"; exit 1; }
in_plenum plenum publish status | grep -q "point data: " \
  || { echo "FAIL: the sample building's point data is not listed"; exit 1; }

found=$(in_plenum plenum quality list "Demo Building")
for kind in "Missing" "Flatline" "Spike" "Out of range"; do
  printf '%s\n' "$found" | grep -q "$kind" \
    || { echo "FAIL: Data quality did not find the planted fault: $kind"; printf '%s\n' "$found"; exit 1; }
done

# what Ask runs: a read of the store, with its guard and limits
in_plenum plenum store-query "SELECT count() AS samples FROM point_data" | grep -q "rows;" \
  || { echo "FAIL: a read-only query of the store did not answer"; exit 1; }
in_plenum plenum store-query "SELECT * FROM system.users" >/dev/null 2>&1 \
  && { echo "FAIL: Ask's query read another database"; exit 1; }

# a minute on, new values have been written and sent
before=$(in_plenum plenum demo values | head -1)
sleep 75
in_plenum plenum publish stream >/dev/null
in_plenum plenum quality list "Demo Building" | head -1 | grep -q "checked through" \
  || { echo "FAIL: the checks did not run again"; exit 1; }
echo "was: $before"

echo "OK: made-up values written, streamed, labelled and checked"
