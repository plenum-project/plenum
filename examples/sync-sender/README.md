# A reference sender for a sync source

A sync source is a system that already holds samples with their own times
and sends them to Plenum (`docs/data-integration.md`, Sync sources). The
program on that system's side is a sender. This folder holds one that
reads two CSV files, so that the path can be tried without any other
system, and so that whoever writes a sender for a real one can read the
whole protocol in one short file.

- `sync_sender.py`: the sender. Python's standard library only.
- `points.csv`: an example point list.
- `samples.csv`: example samples. Replace the times with recent ones:
  Plenum takes nothing older than it keeps in Postgres.

```
plenum sync add example --label "Example source" --commit   # prints the token once
export PLENUM_URL=https://plenum.example.org
export PLENUM_SYNC_TOKEN=pln_...
python3 sync_sender.py points.csv samples.csv
```

The points then show on Data sources under Sync sources. Bind one on Data
integration and run the sender again: its samples are taken.

## Past data

From 0.41.0 the sender also takes a request for past data (Data sources,
Sync sources, **Past data** on the source; `docs/data-integration.md`, Bring
in past data). Each run that finds one sends one month: the samples in
`samples.csv` of the ids Plenum names, written to the landing table in the
data foundation, and then a report to Plenum, which copies the month to the
points. This needs the store's address and an account that may insert into
`history_landing`:

```
export PLENUM_STORE_URL=http://store.example.org:8123
export PLENUM_STORE_DATABASE=plenum
export PLENUM_STORE_USER=history_sender
export PLENUM_STORE_PASSWORD=...
python3 sync_sender.py points.csv samples.csv --loop
```

Without them the sender tells Plenum it has no store settings, and the
request shows that and stops until someone clicks **Try again**.
