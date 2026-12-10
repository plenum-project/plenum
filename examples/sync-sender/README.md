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
