# plenumHistory: a SkySpark pod that sends points and history to Plenum

A sender for a Plenum **sync source** (docs/data-integration.md, Sync
sources), written for SkySpark. It runs inside SkySpark, reads the project's
records and history in place, and does three things:

| What | Where it goes | Function |
|---|---|---|
| The project's **point list** | Plenum (`/api/sync/points`) | `plenumHistoryPoints()` |
| **New data** of the points a person bound in Plenum | Plenum (`/api/sync/samples`) | `plenumHistorySync()` |
| **Past data**, years of it | The landing table in the data foundation | Asked for in Plenum and sent by the scheduled `plenumHistorySync()` (0.41.0); by hand, `plenumHistoryPast(points, start, end)` |

It keeps no state. Plenum holds how far each point has been received, so
the pod can be stopped, moved or reinstalled without losing or repeating a
sample.

It is optional and not part of Plenum's core: nothing in Plenum knows about
SkySpark. It is here because many sites that adopt Plenum already hold
their history in one.

## What you need

- SkySpark 3.1 (built and tested against 3.1.12).
- The built `plenumHistory.pod`, in this folder. You do not compile it.
- For the point list and new data: Plenum 0.30.2 or later, reachable from
  the SkySpark server over HTTP(S), and a sync source's token.
- For past data asked for in Plenum: Plenum 0.41.0 or later.
- For past data only: the data foundation (ClickHouse) Plenum publishes to,
  reachable from the SkySpark server on its HTTP port, and a user that may
  `INSERT` into and `SELECT` from `history_landing`.

## Install

1. In Plenum, add a sync source (Data sources, Sync sources, Sources, or
   `plenum sync add`). Copy the token; it is shown once.
2. Copy `plenumHistory.pod` to `<skyspark>/lib/fan/`.
3. Copy `plenumHistory.props` to `<skyspark>/etc/` and fill in `plenumUri`
   and `plenumToken` (and the `store…` lines if past data will be sent).
   The file holds a token and perhaps a password: keep it readable by the
   SkySpark service's user only.
4. Restart the SkySpark service. A new pod is not picked up without one.
5. In the project, enable the library: Settings, Exts (or
   `libAdd("plenumHistory")`).
6. In the project's Axon shell, as an admin:

   ```
   plenumHistoryPing()
   ```

   It says whether Plenum takes the token and, when set, whether the store
   answers. It sends nothing.

## Use

**Send the point list.**

```
plenumHistoryPoints()
```

Every record matching `pointFilter` (`point and his` unless changed) that
has stored history is sent: its id, name, kind, unit, the name of its equip, and its site's name
as its group. Bind the ones that are wanted on Data integration in Plenum,
where the source opens as a tree of its sites, equipment and points.

From 0.40.1 the list also says where each equip is inside its site, so the
tree in Plenum keeps the project's own arrangement: the spaces the equip is
in (its `spaceRef`, and that space's own, or `floorRef`), then the equips
it is part of (`equipRef` on the equip). A project that sets neither is
shown as before, a site's equipment in one list. Plenum 0.40.1 or later
shows it; an older Plenum ignores it.

You do not have to run this by hand. The scheduled task below sends the
list when it first runs and about once a day, and whenever someone clicks
**Learn** on the source in Plenum (Data sources, Sync sources): the task's
next run sees the ask and sends the list.

**Send new data on a schedule.** Make a task that runs

```
plenumHistorySync()
```

every five minutes or so. Plenum sets the real pace (the group's "How
often", 15 minutes unless changed): a run that comes early answers "not
due" and does nothing. Each run asks Plenum which points are bound and how
far each has been received, reads each one's history from there, and sends
it. `plenumHistorySync(true)` runs now whatever the pace. The point list is
sent again once a day, so new and renamed points reach Plenum.

Plenum takes samples here only as far back as it keeps them in Postgres
(Settings, "Keep samples in Plenum"). Anything older is past data.

**Send past data: ask for it in Plenum (0.41.0).** In Plenum, on Data
sources, Sync sources, click **Past data** on the source, pick a site and
how far back, and click **Bring in past data**. Nothing is run here. The
scheduled task's next run sees the request and sends one month of it,
newest first, to the landing table; each later run sends the next month,
and Plenum copies each month to its points as it arrives. Plenum names the
points to send: the ones a published point there claims, so nothing is
read that Plenum would not take. The task's answer says what it did:

```
pastData: 'East Campus' 2026-10 points=3918 written=36021440 err=0 elapsedMs=1012040; not due: next run in 540 s
```

This needs the `store…` settings, Plenum 0.41.0 or later and this pod at
0.41.0 or later. While a month is being sent the task sends nothing else,
so new data can run a month's reading behind (some minutes for a large
site) until the request is done. If a month cannot be sent (the store
refuses, a setting is missing), Plenum shows the reason on the request and
waits for **Try again** there.

**Send past data by hand.** The function still works, for a span or a
filter Plenum does not ask for:

```
plenumHistoryPast(null, 2024-01-01, 2025-01-01)          // every point
plenumHistoryPast(@siteId, 2024-01-01, 2025-01-01)       // one site
plenumHistoryPast("elec and meter", 2020-01-01, 2026-01-01)  // a filter
```

The dates are UTC: from the first's midnight up to, not including, the
second's. Rows go straight to `history_landing` as an id, a time and a
value. In Plenum, History import then copies them to the points that claim
those ids (docs/publish.md, History import): a point's historian id is the
SkySpark record id, as it shows in Plenum's point list for this source.

Send one site or one year at a time. The same span can be sent twice
without harm: of two rows for one point and time the store keeps the later.

## What each answer says

```
plenumHistorySync:  bound=412 ok=412 notHere=0 read=5120 accepted=5120 refused=0 skipped=3 olderThanPlenumKeeps=0 calls=1 elapsedMs=840
plenumHistoryPast:  points=1842 ok=1841 err=1 written=48210377 skipped=120 writes=492 readers=1 elapsedMs=913004 errs=[...]
```

- `notHere`: bound in Plenum but no longer a record here.
- `refused`: sent but not taken; Plenum's Data sources page says why.
- `skipped`: a value that is not a number, true or false, or a short text
  (NA, null, not finite).
- `errs`: the first three errors. A point whose history cannot be read is
  counted and passed over. A failed send or write stops the run; nothing
  is lost, because the next run starts from what Plenum confirmed.

## Settings

`etc/plenumHistory.props`, read on every run.

| Key | Default | |
|---|---|---|
| `plenumUri` | | Plenum's address |
| `plenumToken` | | The sync source's token |
| `plenumCertFile` | | Plenum's certificate (PEM), when it is self-signed; see below |
| `pointFilter` | `point and his` | Which records are points |
| `attributeTags` | `navName,tz,bacnetCur,…` | Tags sent with each point as attributes |
| `pointsEveryHours` | `24` | How often the point list is sent again |
| `pointsPerCall` | `2000` | Points a call (Plenum takes 5,000) |
| `samplesPerCall` | `20000` | Samples a call (Plenum takes 50,000) |
| `storeUri` | | The store's HTTP address; empty when past data is not sent |
| `storeUser`, `storePass` | `default`, empty | The store's user |
| `storeDatabase`, `storeTable` | `plenum`, `history_landing` | Where past data lands |
| `batchRows` | `100000` | Past data: rows held before a write |
| `flushPauseMs` | `0` | Past data: pause after each write, to go easy on a slow link |
| `parallelism` | `1` | Past data: points read at once |

## A Plenum with a self-signed certificate

A Plenum installed by the runbook with `tls internal` signs its own HTTPS
certificate, and SkySpark's Java does not trust it. `plenumHistoryPing()`
says so. Download the certificate from Plenum (Settings, Download
certificate), save it on the SkySpark server, and name it:

```
plenumCertFile = C:/Skyspark/etc/plenum-ca.crt
```

It is a public certificate, not a key. Only the connection to Plenum
trusts it; nothing else in SkySpark changes.

## Things to know

- **One project.** The pod sends the project its function is called in,
  and tells Plenum that project's name on every call. In Plenum, set the
  source's **Project** (Data sources, Sync sources) to that name: Plenum
  then refuses a point list or samples from any other project, so enabling
  the pod in a second project on the same server cannot mix the two.
  `plenumHistoryPing()` says which project the source is for. A second
  project needs its own sync source and so its own token; one settings
  file holds one token, so that is not yet possible on one server.

- **Only stored history is sent.** A point whose history SkySpark works
  out when it is read (it carries `hisFunc`) stores nothing, so it is left
  out of the point list and of past data. A computed point whose values
  are written to its history is sent like any other.

- **A site's name is its group's identity in Plenum.** Rename a site in
  SkySpark and its points arrive as a new group; the old one is marked
  missing.
- **`parallelism` above 1 needs a real user.** Each reader runs as the
  user who called the function. Run from a scheduled task, that is the
  task user, which must exist as a real user with the admin role.
- **Past data and memory.** `batchRows` rows are held in memory before each
  write. Lower it on a small server.
- **Times.** Every sample is sent with its exact instant, whatever the
  point's time zone.

## Building it

Only needed to change the pod. It builds with Fantom 1.0.82 (1.0.83 does
not work with SkySpark 3.1.12) against a SkySpark install, which is why
Plenum's CI does not build it:

```
export FAN_ENV=util::PathEnv
export FAN_ENV_PATH=/path/to/skyspark
fan build.fan
```

The pod is written to `<skyspark>/lib/fan/plenumHistory.pod`.

Apache-2.0, like the rest of Plenum.
