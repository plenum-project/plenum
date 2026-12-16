#!/usr/bin/env python3
"""A reference sender for a Plenum sync source (Plenum 0.30.0; past data 0.41.0).

A sync source is a system that already holds samples with their own times.
A sender is the small program on that system's side that sends them to
Plenum. This one reads two CSV files and is meant to be read: it is the
whole protocol in about a hundred lines, with nothing but Python's standard
library. A sender for a real system does the same three calls and reads
that system where this reads files.

    points.csv    id,name,group,kind,unit,description
    samples.csv   id,group,ts,value        (ts with its zone: 2026-12-09T14:00:00Z)

    export PLENUM_URL=https://plenum.example.org
    export PLENUM_SYNC_TOKEN=pln_...        # from `plenum sync add`, or Data sources
    python3 sync_sender.py points.csv samples.csv            # once
    python3 sync_sender.py points.csv samples.csv --loop     # keep going, at Plenum's pace

What it does on each run:

1. sends the point list (`POST /api/sync/points`), in parts;
2. asks Plenum which points a person bound and how far each has been
   received (`GET /api/sync/wanted`). Plenum holds those marks, so this
   program keeps no state: stop it, move it or reinstall it and nothing is
   lost or sent twice;
3. sends each bound point's samples that are newer than its mark
   (`POST /api/sync/samples`), oldest first, in parts. A sample older than
   `keep_from` is not sent: Plenum does not take it here. Years of history
   go to the landing table in the analytics store (docs/publish.md,
   History import);
4. when a person has asked Plenum for past data (the answer of step 2 has
   `past`), asks which month to send (`GET /api/sync/past`), writes that
   month's samples of the ids it is given to the landing table in the
   store, and says so (`POST /api/sync/past`). One month a run. This step
   needs the store's address and an account that may insert into the
   landing table:

    export PLENUM_STORE_URL=http://store.example.org:8123
    export PLENUM_STORE_DATABASE=plenum
    export PLENUM_STORE_USER=history_sender
    export PLENUM_STORE_PASSWORD=...
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request

SENDER = "sync_sender.py 2 (reference)"
POINTS_A_CALL = 2000
SAMPLES_A_CALL = 20000


def call(method: str, path: str, body: dict | None = None) -> dict:
    request = urllib.request.Request(  # noqa: S310 - the address is the operator's own
        os.environ["PLENUM_URL"].rstrip("/") + path,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": "Bearer " + os.environ["PLENUM_SYNC_TOKEN"],
            # the project this sender runs in, for a source that is for one
            **(
                {"X-Plenum-Sync-Scope": os.environ["PLENUM_SYNC_SCOPE"]}
                if os.environ.get("PLENUM_SYNC_SCOPE")
                else {}
            ),
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as answer:  # noqa: S310
            return json.load(answer)
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"{method} {path}: {exc.code} {exc.read().decode()[:300]}") from exc


def when(text: str) -> dt.datetime:
    ts = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if ts.tzinfo is None:
        raise ValueError(f"{text!r} has no zone: write 2026-12-09T14:00:00Z or ...-08:00")
    return ts.astimezone(dt.UTC)


def value(text: str):
    low = text.strip().lower()
    if low in ("true", "false"):
        return low == "true"
    try:
        return float(low)
    except ValueError:
        return text.strip()


def send_points(path: str) -> None:
    with open(path, newline="") as f:
        points = [{k: v for k, v in row.items() if v} for row in csv.DictReader(f)]
    run = f"run-{int(time.time())}"
    parts = [points[i : i + POINTS_A_CALL] for i in range(0, len(points), POINTS_A_CALL)] or [[]]
    for i, part in enumerate(parts):
        got = call(
            "POST",
            "/api/sync/points",
            {"sender": SENDER, "run": run, "last": i == len(parts) - 1, "points": part},
        )
    print(f"point list: {len(points)} points sent; {got['missing']} no longer listed")
    if got.get("unmapped_units"):
        print(f"  units Plenum does not know yet: {', '.join(got['unmapped_units'])}")


def send_samples(path: str) -> tuple[int, bool]:
    want = call("GET", "/api/sync/wanted")
    keep_from = when(want["keep_from"])
    marks = {
        (p["group"], p["id"]): when(p["received_through"]) if p["received_through"] else None
        for p in want["points"]
    }
    newer: dict[tuple[str, str], list] = {}
    too_old = 0
    with open(path, newline="") as f:
        for row in csv.DictReader(f):
            key = (row.get("group") or "", row["id"])
            if key not in marks:
                continue  # nobody bound it: Plenum would not take it
            ts = when(row["ts"])
            if marks[key] is not None and ts <= marks[key]:
                continue  # Plenum has it
            if ts < keep_from:
                too_old += 1
                continue
            newer.setdefault(key, []).append((ts, value(row["value"])))
    batch: list[dict] = []
    held = sent = 0

    def flush() -> None:
        nonlocal batch, held, sent
        if batch:
            sent += call("POST", "/api/sync/samples", {"sender": SENDER, "points": batch})[
                "accepted"
            ]
        batch, held = [], 0

    for (group, ext), samples in newer.items():
        samples.sort()
        for i in range(0, len(samples), SAMPLES_A_CALL):
            part = samples[i : i + SAMPLES_A_CALL]
            if held + len(part) > SAMPLES_A_CALL:
                flush()
            batch.append(
                {
                    "group": group,
                    "id": ext,
                    "samples": [[ts.isoformat().replace("+00:00", "Z"), v] for ts, v in part],
                }
            )
            held += len(part)
    flush()
    print(f"samples: {len(marks)} bound points, {sent} new samples taken")
    if too_old:
        print(f"  {too_old} samples are older than Plenum takes here: use history import for them")
    return want["interval_s"], bool(want.get("past"))


def to_store(statement: str, rows: str = "") -> None:
    """One statement to the analytics store over HTTP, with rows after it."""
    request = urllib.request.Request(  # noqa: S310 - the address is the operator's own
        os.environ["PLENUM_STORE_URL"].rstrip("/") + "/",
        method="POST",
        data=(statement + "\n" + rows).encode(),
        headers={
            "X-ClickHouse-User": os.environ.get("PLENUM_STORE_USER", "default"),
            "X-ClickHouse-Key": os.environ.get("PLENUM_STORE_PASSWORD", ""),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=600) as answer:  # noqa: S310
            answer.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"the store answered {exc.code}: {exc.read().decode()[:300]}") from exc


def send_past(path: str) -> bool:
    """One month of the past data a person asked Plenum for. Plenum names the
    month and the ids; the rows go to the landing table as an id, a time and
    a value, and Plenum copies them to the points that claim the ids. Sending
    a month twice does no harm. -> whether a month was sent."""
    ask = call("GET", "/api/sync/past")
    if not ask.get("request"):
        return False
    report = {"sender": SENDER, "request": ask["request"], "month": ask["month"]}
    try:
        if not os.environ.get("PLENUM_STORE_URL"):
            raise RuntimeError("this sender has no store settings (PLENUM_STORE_URL)")
        start, end, ids = when(ask["from"]), when(ask["until"]), set(ask["ids"])
        lines, earliest = [], None
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                if row["id"] not in ids or (row.get("group") or "") != ask["group"]:
                    continue
                ts = when(row["ts"])
                earliest = ts if earliest is None else min(earliest, ts)
                if not start <= ts < end:
                    continue
                v = value(row["value"])
                column = (
                    "val_bool"
                    if isinstance(v, bool)
                    else "val_num"
                    if isinstance(v, float)
                    else "val_str"
                )
                lines.append(
                    json.dumps(
                        {
                            "source_id": row["id"],
                            "ts": ts.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
                            column: v,
                            "sender": SENDER,
                        }
                    )
                )
        if lines:
            table = f"{os.environ.get('PLENUM_STORE_DATABASE', 'plenum')}.{ask['table']}"
            to_store(f"INSERT INTO {table} FORMAT JSONEachRow", "\n".join(lines))
        report["rows"] = len(lines)
        if earliest is not None:
            # the oldest sample held: Plenum does not ask for the months before it
            report["earliest"] = earliest.isoformat().replace("+00:00", "Z")
        print(f"past data: {ask['group'] or '(no group)'} {ask['month']}: {len(lines)} rows sent")
    except (RuntimeError, OSError) as exc:
        report["error"] = str(exc)  # Plenum stops the request and shows this to a person
        print(f"past data: {ask['month']} not sent: {exc}")
    call("POST", "/api/sync/past", report)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("points", help="points.csv")
    parser.add_argument("samples", help="samples.csv")
    parser.add_argument(
        "--loop", action="store_true", help="run again at the interval Plenum gives"
    )
    args = parser.parse_args()
    for name in ("PLENUM_URL", "PLENUM_SYNC_TOKEN"):
        if not os.environ.get(name):
            print(f"set {name}", file=sys.stderr)
            return 2
    while True:
        send_points(args.points)
        interval_s, past = send_samples(args.samples)
        if past:
            past = send_past(args.samples)
        if not args.loop:
            return 0
        # while past data is being brought in, a month a minute; else Plenum's pace
        time.sleep(60 if past else interval_s)


if __name__ == "__main__":
    sys.exit(main())
