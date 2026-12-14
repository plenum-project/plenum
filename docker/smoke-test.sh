#!/bin/sh
# Checks a running `docker compose up` the way a person would meet it: the
# first start printed a sign-in, that sign-in works, the sample building is
# there, a backup can be taken, and a second start prints no new password.
# CI runs it on every pull request; run it by hand after `docker compose up -d --wait`.
set -eu

url="http://localhost:${PLENUM_TRY_PORT:-8420}"
logs() { docker compose logs --no-log-prefix plenum; }

password=$(logs | sed -n 's/^ *password  *//p' | tail -1)
[ -n "$password" ] || { echo "FAIL: the first start printed no password"; logs | tail -40; exit 1; }
[ "$(logs | grep -c '^ *password ')" = "1" ] || { echo "FAIL: more than one password printed"; exit 1; }

code=$(curl -s -o /dev/null -w '%{http_code}' "$url/")
[ "$code" = "200" ] || { echo "FAIL: the sign-in page answered $code"; exit 1; }

code=$(curl -s -o /dev/null -w '%{http_code}' "$url/api/auth/me")
[ "$code" = "401" ] || { echo "FAIL: a page was served without a sign-in ($code)"; exit 1; }

jar=$(mktemp)
code=$(curl -s -o /dev/null -w '%{http_code}' -c "$jar" -H 'Content-Type: application/json' \
  -d "{\"username\": \"admin\", \"password\": \"$password\"}" "$url/api/auth/login")
[ "$code" = "200" ] || { echo "FAIL: the printed sign-in was refused ($code)"; exit 1; }
curl -s -b "$jar" "$url/api/auth/me" | grep -q '"admin"' || { echo "FAIL: not signed in as admin"; exit 1; }
rm -f "$jar"

docker compose exec -T plenum plenum tree DEMO-B --depth 1 | grep -q "Demo Building" \
  || { echo "FAIL: the sample building is not there"; exit 1; }
docker compose exec -T plenum plenum secrets status | grep -q "OK" \
  || { echo "FAIL: the master key is not usable"; exit 1; }
docker compose exec -T plenum plenum backup >/dev/null \
  || { echo "FAIL: a backup could not be taken"; exit 1; }

# a second start keeps the model and the account, and prints no password
docker compose restart plenum >/dev/null 2>&1
tries=0
until curl -s -o /dev/null "$url/"; do
  tries=$((tries + 1)); [ "$tries" -lt 30 ] || { echo "FAIL: no answer after a restart"; exit 1; }
  sleep 2
done
[ "$(logs | grep -c '^ *password ')" = "1" ] || { echo "FAIL: a restart printed a password again"; exit 1; }

echo "OK: sign-in, sample building, master key, backup and restart"
