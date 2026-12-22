# Deploying Plenum: what runs where

Read this first. It says what the pieces are, which of them you need, how
they connect, and the order to stand them up. The commands are in
[`runbook.md`](runbook.md); each step below names its section.

Only looking? [`docker.md`](docker.md) starts Plenum, Postgres and a sample
building on your own computer with `docker compose up`. That is a first
look and not this install: it has no https, no nodes and no backups.

## The pieces

| Piece | What it does | Where it runs | Needed for |
|---|---|---|---|
| **Plenum** | The web app, the API, the agent, the command line. One Python package, one service (`plenum-web`). | One Linux host | Everything |
| **Postgres 16+** | Plenum's database: the model, and a rolling window of point samples. | The Plenum host (or one it can reach) | Everything |
| **A VOLTTRON node** | Polls the controllers and writes what it reads into Plenum's Postgres. | The Plenum host, or a host nearer the controllers. One or many. | Live data |
| **ClickHouse** | The data foundation. Plenum publishes the model into it; whatever answers questions reads only this. | Its own host, usually one you already run | Publishing |
| A reverse proxy (Caddy) | TLS on 443 in front of Plenum. | The Plenum host | Reaching Plenum from another machine |

Plenum and Postgres are the whole install for building a model. VOLTTRON and
ClickHouse are added when you want live data or want to publish. Neither
needs the other.

Two repositories hold the code.

[`plenum`](https://github.com/plenum-project/plenum) holds everything the
project wrote. Each release carries three wheels with one version number:

| Wheel | What it is | In the repository | Installed on |
|---|---|---|---|
| `plenum` | Plenum itself | `src/plenum`, `ui` | The Plenum host |
| `plenum-node-credentials` | What a driver on a node uses to fetch a device login from Plenum | `node/credentials` | Each node whose drivers need a login |
| `plenum-node-distech` | A VOLTTRON driver for Distech ECLYPSE controllers over REST | `node/distech` | Each node that polls Distech; the Plenum host too (its client does Learn) |

[`plenum-node-bacnet`](https://github.com/plenum-project/plenum-node-bacnet)
is VOLTTRON's BACnet proxy with one change: static routes, for devices behind
a router on another subnet. It is installed on each node that polls such
devices. It is a copy of someone else's library, so it is kept apart from our
own code, and it is no longer needed once upstream takes the change. Its
Python package keeps upstream's name, `protocol-proxy-bacnet`, because it
replaces that package on the node.

VOLTTRON itself, its BACnet and Modbus drivers and its Postgres historian are
upstream's, from PyPI.

## How they connect

```
  browser, assistant ──443──▶ Caddy ──▶ Plenum (127.0.0.1:8420)
                                          │
                                          ├──▶ Postgres (5432)           the model, samples
                                          ├──▶ controllers               Ping, Learn, Modbus live read
                                          └──▶ ClickHouse (8123 / 8443)  publish, by a person

  VOLTTRON node ──▶ controllers        polling
                ──▶ Postgres (5432)    the historian writes samples
                ──▶ Plenum (443)       logins, device configs, the node's own health, by its token

  readers (an agent, a dashboard) ──▶ ClickHouse      never Postgres, never Plenum
```

What has to be open, from where to where:

| From | To | Port | Why |
|---|---|---|---|
| Your machine | Plenum host | 443 (TCP) | The web app, and `/mcp` for an assistant |
| Plenum host | Postgres | 5432 (TCP), or the port the cluster is on | Its database |
| Node | Postgres | the same | The historian |
| Node | Plenum host | 443 (TCP) | Fetching device logins (Distech) and device configs; reporting the node's own machine (Diagnostics) |
| Plenum host and node | BACnet/IP devices and routers | 47808 (UDP) on the device | Learn and Ping from Plenum; polling from the node. Unicast; no BBMD is needed |
| Plenum host and node | Distech controllers | 443 (TCP) | Their REST API |
| Plenum host and node | Modbus devices or gateways | 502 (TCP), or the gateway's port | Live reads from Plenum; polling from the node |
| Plenum host | ClickHouse | 8123 (HTTP) or 8443 (HTTPS) | Publishing |

Plenum sends BACnet from a port the operating system picks, not 47808, so it
can share a host with a node. Section 8.5 of the runbook has the setting for
a firewall that passes only a fixed source port.

## What you need before you start

- A Linux host for Plenum (the runbook was written against Ubuntu 22.04) with
  Python 3.11 or newer, and Postgres 16 or newer.
- The Plenum wheel, from the repository's
  [Releases](https://github.com/plenum-project/plenum/releases) page. It
  carries the built web app. To build from source you also need Node 22.
  The two node wheels are on the same page, and so is `constraints.txt`:
  the versions of the libraries Plenum was tested with, which the install
  line uses so that a new install does not take a library newer than the
  release has seen.
- For the agent in the web app: access to a model that can use tools, from
  any of the providers Settings lists, a gateway of your own, or a program
  that runs an open model on a machine of yours. Plenum works without it.
- For live data: network reach from the Plenum host and the node to the
  controllers, as in the table above.
- For publishing: a ClickHouse server and someone who can create a database
  and an account on it.

Everything of ours installs from a wheel you download. The one
`pip install "git+https://github.com/plenum-project/…"` line left in the
runbook is the BACnet proxy build (`plenum-node-bacnet`).

## The order

Each step works on its own; stop wherever you have what you need.

**1. Plenum and Postgres** — runbook sections 1 to 5a.
Postgres, the wheel in a venv, one environment file, `plenum migrate`,
`plenum brick-load`, the `plenum-web` service, the reverse proxy, the first
admin. At the end you can sign in and see an empty model.

**2. A model** — section 7, and the Help button on every screen.
Load your spatial records (sites, buildings, floors, rooms) from a CSV, then
build equipment in Mechanical and meters in Utilities, by
hand or with the agent. No controller is needed for any of it.

**3. An assistant, if you want one** — section 6.
The agent panel in the web app needs only a model connection (Settings). An
outside assistant (Claude Code, Claude Desktop) connects over SSH or to
`/mcp` with an access token.

**4. Live data** — section 8.
In this order: the historian's Postgres role (8.1), VOLTTRON on the node
(8.2), the historian and the platform driver (8.3), then from Plenum the
node, its devices, Learn, bind and export (8.4), and the services that keep
it running (8.4a). Then only what your devices need:

| You have | Also do |
|---|---|
| BACnet/IP devices on a subnet the node can broadcast on | Nothing more |
| BACnet devices behind routers on another subnet (MS/TP trunks) | 8.5: the static-routes build of the BACnet proxy |
| Distech ECLYPSE controllers read over REST | 8.6 (the credential store and the node's token), then 8.7 |
| Modbus devices | 8.8 |

**5. Publishing** — section 9.
A database and an account for Plenum on ClickHouse, the connection in
Settings, then the Publish page. Plenum makes and changes its own tables.
[`publish.md`](publish.md) describes every table a reader sees.

## What is and is not settled

Plenum is early and in daily use at one owner. Honest state, so you can plan:

- **Built and in use:** the spatial, mechanical and utilities models and
  their screens; the agent; BACnet, Distech REST and Modbus devices with
  Learn or live reads; polling through VOLTTRON into Postgres; publishing the
  model and a wiki page per building to ClickHouse.
- **Not built yet:** publishing points and their samples to ClickHouse. The
  `point` table is reserved in the published design and empty. Today a
  reader gets the model from Plenum's tables and finds a meter's or an
  equipment's data by its Historian ID in whatever holds the history.
- **Release candidates underneath:** the modular VOLTTRON packages are all
  pre-releases (`pip install --pre`), and the versions the runbook names are
  the ones it was rehearsed against.
- **One install so far.** Expect the runbook to be wrong somewhere on your
  host. Corrections to it are among the most useful contributions.

## Upgrading, backing up

- Upgrading is one command from 0.46.0, `plenum upgrade --commit` (it
  downloads the release, installs it with its `constraints.txt`, runs
  `plenum migrate` and restarts `plenum-web`; `--from FOLDER` for a host
  that cannot reach GitHub), or the same three steps by hand; the
  runbook's Upgrading section lists what each release needs beyond them.
- Back up Postgres with `plenum backup` on a nightly timer (runbook 11,
  [`backup.md`](backup.md)), and keep the credential store's master key,
  `plenum.env` and the secrets file separately (section 8.6): the backup
  holds logins only as ciphertext. `plenum restore` puts a backup back.
- ClickHouse: the published model tables need no backup, since publishing
  anything again reloads them from Postgres. The point data is different.
  The store is where the years of samples live and Postgres keeps only the
  last days, so back the store's point data up with ClickHouse's own tools.
