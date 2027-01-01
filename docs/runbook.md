# Runbook: install and run Plenum

The commands, in order. [`deploy.md`](deploy.md) is the map: what the
pieces are, which you need, the ports between them, and which of these
sections to follow for what you have. Read it first.

For one operator on one Linux host (Ubuntu 22.04 is what this was written
against). Plenum is a Python package; its database is Postgres 16+; the web
app is inside the package. Site-specific values (hosts, keys, file paths)
go in an environment file on the host, never in the repository.

Names used below, to replace with your own: `PLENUM-HOST` (the Plenum
host's name or address), `NODE-IP/24` (a node's own address and prefix),
`node-1` (what you call the node), port `5433` for Postgres where the
example cluster landed there (use yours; a fresh host is on 5432).

## 1. Postgres 16

Plenum needs Postgres 16 or newer (N-8). On a host that already runs an
older cluster for something else, install 16 beside it on its own port and
leave the old one alone:

```bash
# PGDG repository, then the server
sudo apt-get install -y postgresql-common
sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
sudo apt-get install -y postgresql-16
sudo pg_lsclusters                          # if no "16 main" line appears, create the cluster:
sudo pg_createcluster 16 main --start       # lands on the next free port, e.g. 5433
sudo pg_lsclusters
```

Note: the PGDG packages upgrade the shared client library (`libpq5`)
system-wide. The older server keeps running; a locally compiled Postgres
client elsewhere on the host (a venv with `psycopg2` built against the old
library, say) may need rebuilding.

Create the role and database (replace the password):

```bash
sudo -u postgres psql -p 5433 -c "create role plenum login password 'CHANGEME'"
sudo -u postgres psql -p 5433 -c "create database plenum owner plenum"
```

Plenum needs no extensions. Backups: section 11.

## 2. Python 3.11+ and the package

```bash
python3 --version                            # 3.11 or newer; on 22.04 install python3.12 from deadsnakes if not
sudo mkdir -p /opt/plenum && sudo chown "$USER" /opt/plenum
python3.12 -m venv /opt/plenum/venv
/opt/plenum/venv/bin/pip install -c /path/to/constraints.txt "/path/to/plenum-X.Y.Z-py3-none-any.whl[brick,bacnet]"   # both from the GitHub release
```

The wheel is on the [releases page](https://github.com/plenum-project/plenum/releases),
under the release's **Assets**. Install it from that file. **Do not `pip
install plenum`:** that name on PyPI belongs to an unrelated project, and
Plenum is not published there yet.

`constraints.txt` is beside the wheel (from 0.45.0): the version of every
library Plenum and its extras were tested with at that release. With `-c`,
pip takes those versions and not the newest of the day; it installs nothing
that was not asked for. `-c` also takes the file's address in the
repository at the release's tag, so it need not be downloaded first:
`https://raw.githubusercontent.com/plenum-project/plenum/vX.Y.Z/constraints.txt`.

The words in the square brackets are extras: the parts of Plenum that need
another library. Take the ones you will use; adding one later is the same
command with it named.

| Extra | Needed for |
|---|---|
| `brick` | `plenum brick-load` and the Brick check (section 4). Every install wants it. |
| `s223` | The ASHRAE 223 check of a building (Model check page, `plenum s223 check`). The 223 release, mediums, export and published columns need no extra. |
| `bacnet` | Learning a BACnet device's points from the Plenum host (section 8.4). |
| `distech` | Learning Distech ECLYPSE controllers over REST (section 8.7). |
| `modbus` | Reading a Modbus device from the Plenum host (section 8.8). |
| `xlsx` | The agent reading a register list that is a spreadsheet. |

A command whose extra is missing says which one to install. An upgrade
(the Upgrading section) installs the new wheel with no brackets: the
libraries the extras brought stay in the venv.

If your login shell is `sh` rather than bash (the prompt is `$`), run
`bash` first; the blocks below assume it, and `set -e` in a login shell
closes the connection on the first error.

The wheel carries the built web app and the mapping presets. To install
from source instead you need Node 22: `cd ui && npm ci && npm run build`,
then `pip install -c constraints.txt ".[brick,bacnet]"`.

## 3. Configuration

One file, read by the service and by you when running the CLI:

```bash
# /opt/plenum/plenum.env   (chmod 600)
PLENUM_DATABASE_URL=postgresql://plenum:CHANGEME@localhost:5433/plenum
PLENUM_UPLOAD_DIR=/opt/plenum/uploads        # where files dropped into the web app land
# PLENUM_CA_FILE=/opt/plenum/plenum-ca.crt   # with a self-signed certificate (section 5): the
#   authority's certificate, so Settings can offer it to people connecting an AI client

# the agent panel: set it from the app instead (Settings page), which writes
# ~/.plenum/secrets.env (or PLENUM_SECRETS_FILE) for the user running plenum web.
# Values set here in the environment take precedence and show as "set by the server".
# Providers: anthropic, bedrock, gemini, mistral, openai, xai, or compatible (any
# other server that answers the chat-completions API, your own included). All but
# the first two take PLENUM_LLM_API_KEY; the Help button on Settings has each field.
PLENUM_LLM_PROVIDER=bedrock
PLENUM_LLM_MODEL=us.anthropic.claude-sonnet-4-5
PLENUM_LLM_BASE_URL=https://gateway.example.edu/awsai   # a Bedrock-compatible gateway; omit for AWS
AWS_ACCESS_KEY_ID=...
AWS_SECRET_ACCESS_KEY=...
AWS_REGION=us-west-2
```

For the CLI in a shell: `set -a; . /opt/plenum/plenum.env; set +a`.

## 4. First run

```bash
set -a; . /opt/plenum/plenum.env; set +a
export PATH=/opt/plenum/venv/bin:$PATH
plenum migrate                               # the schema
plenum brick-load                            # the Brick release into the class table (~1 min)
plenum status
```

**To look around before you have any data:** `plenum demo --commit` builds
one made-up building in the empty model ([`demo.md`](demo.md)). Use a
database you are willing to drop; the sample cannot be taken out of one
again, and it is refused once a model is there.

**Brick's published release.** `brick-load` loads the Brick that ships with
the `brickschema` package, which can be older than the file on Brick's
releases page under the same version number — brickschema 0.8.0's 1.5.0 has
no `Chiller_Plant`, `Boiler_Plant` or `Plant`; the published 1.5.0 does. To
take the release as published, download `Brick.ttl` from
`https://github.com/BrickSchema/Brick/releases` (the host needs no access:
fetch it anywhere and copy it over) and name it:

```bash
plenum brick-load --file ~/plenum-install/Brick.ttl
plenum mech classes plant                    # Plant, Boiler Plant, Chiller Plant ...
```

The file is kept in the database (its text, name and hash), so `plenum
validate-brick` checks the model against the same Brick it was built from,
not the packaged copy. Loading the packaged copy in its place takes
`plenum brick-load --packaged`.

**Without the file (0.46.0).** Once Brick is loaded, `plenum brick-load`
with no `--file` needs no file: it works out again what Plenum takes from
the Brick already loaded (each class's kind, its quantity, whether it is a
count), from the copy kept in the database, checked against the hash kept
with it. `plenum migrate` does it by itself when a release works out more
than the one before, so an upgrade needs no Brick step. Where no copy was
kept (the packaged copy was loaded, or a file before 0.11.7), the packaged
copy is used if it is the same release and has every class loaded; else
Brick's own file of that version is fetched from
`github.com/BrickSchema/Brick/releases` and kept from then on. A host that
cannot reach it is told which file to download elsewhere and load with
`--file`.

**A newer Brick, later (0.18.10).** Once there is a model, do not load a
newer release with `brick-load`: check it first. An admin does it on the
**Model check** page (**Check a newer release**, then **Load Brick …**;
Help › Model check), or on the host:

```bash
plenum brick-upgrade                         # the Brick in use; a release checked and not loaded
plenum brick-upgrade --file ~/plenum-install/Brick.ttl    # check it against the model; loads nothing
plenum brick-upgrade --commit                # load the release that was checked
plenum validate-brick
```

The check runs the model's Brick check twice, against the Brick in use and
against the new release, and says what the release itself changes: new
findings and findings that are gone, approved deviations Brick no longer
reports, approved deviations whose rule Brick reworded, and the classes the
model uses that it deprecates or drops. It takes about twice as long as
`validate-brick` and as much memory. The file that was checked is the file
that is loaded; a release checked earlier is refused if the Brick in use
changed since. Nothing tells Plenum that Brick has published a release:
someone looks.

It adds and updates classes and removes none, so it is safe on a model that
is already built.

## 5. The web app as a service

```ini
# /etc/systemd/system/plenum-web.service
[Unit]
Description=Plenum web app and API
After=network.target postgresql.service

[Service]
User=YOURUSER
EnvironmentFile=/opt/plenum/plenum.env
ExecStart=/opt/plenum/venv/bin/plenum web --host 127.0.0.1 --port 8420
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now plenum-web
curl -s localhost:8420/api/status
```

It listens on localhost. Reach it from your machine one of two ways:

- **SSH tunnel**, when the host allows port forwarding:
  `ssh -L 8420:localhost:8420 host`, then http://localhost:8420.
- **Caddy on 443**, when it does not (many managed hosts refuse tunnels and
  pass only 22 and 443). Caddy terminates TLS and proxies to Plenum:

  ```bash
  sudo apt-get install -y caddy          # or from https://caddyserver.com/docs/install
  sudo tee /etc/caddy/Caddyfile >/dev/null <<'EOF'
  https://HOST-OR-IP {
      tls internal                        # self-signed; replace with your certificate when you have one
      reverse_proxy 127.0.0.1:8420
  }
  EOF
  sudo systemctl enable --now caddy && sudo systemctl restart caddy
  ```

  Then https://HOST-OR-IP; accept the certificate warning once. For a real
  certificate: `tls /path/cert.pem /path/key.pem` in place of `tls internal`.

  With `tls internal`, a browser accepts the warning but an AI client on
  someone's computer will refuse the certificate until that computer trusts
  the authority that signed it. Let people download it from Settings:

  ```bash
  sudo install -m 644 /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt /opt/plenum/plenum-ca.crt
  echo 'PLENUM_CA_FILE=/opt/plenum/plenum-ca.crt' | sudo tee -a /opt/plenum/plenum.env
  sudo systemctl restart plenum-web
  ```

  The file is a public certificate, never a key; Plenum refuses to serve a
  file that holds anything else.

Every page and API call needs a signed-in user (5a, next). Plenum keeps its
own accounts; it does not yet sign in through an SSO.

### 5a. Sign-in: the first admin

Every page and API call needs a signed-in user (0.5.6). Accounts live in
Plenum; no account or password ships with it. Make the first admin on the
host, as the service's user, then sign in at the web address:

```bash
bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum user add YOURNAME --role admin     # asks for the password (12+)
```

Everyone else is added by an admin in Settings › Users. Roles: **admin**
(Settings — users, credentials, nodes, the model connection), **operator**
(builds the model and data sources, learns and binds, runs the agent),
**viewer** (reads). Sessions end after 12 h idle or 7 days, and when a
user's role, status or password changes. Five wrong passwords for one
user (or twenty from one address) in 15 minutes pause sign-in for that
user for the rest of the window. Locked out entirely: `plenum user
password NAME` on the host. The trail: `plenum user events`.

Behind a reverse proxy, the cookie is marked Secure when the proxy says the
request came over HTTPS (`X-Forwarded-Proto`, which Caddy sends); set
`PLENUM_COOKIE_SECURE=1` in `plenum.env` to force it.

## 6. An agent on the host (MCP path)

For Claude Code on the host, in the directory you work from:

```bash
claude mcp add plenum -e PLENUM_DATABASE_URL="$PLENUM_DATABASE_URL" -- /opt/plenum/venv/bin/plenum serve
mkdir -p .claude/skills && cp -r /path/to/plenum/skills/onboard-spatial .claude/skills/
```

(The skill is in the repository, not the wheel. Clone the repo or copy the
folder.)

### 6a. What a connected assistant may do: builds over MCP

In the web app the agent builds only on a message where the operator says
go. Over MCP nothing in Plenum hears that, so from 0.11.2 a client connected
through `plenum serve` **reads and dry-runs only** until an admin allows
more: Settings › MCP › *Allow builds over MCP*, or on the host

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum mcp-builds        # shows the setting
/opt/plenum/venv/bin/plenum mcp-builds on     # or off
```

It takes effect on the next tool call; nothing is restarted. With it off,
`commit: true` is refused on every tool, and so are the tools that write
with no dry run to show first (`migrate`, `brick_load`, `propose`,
`propose_mapping`, `decide`, `ping_devices`). With it on, the client's own
approval prompt is the only check before a build: leave that prompt on for
the tools that write.

### 6b. Claude Desktop on another machine: over SSH

Claude Desktop starts `plenum serve` on the Plenum host through an SSH
login. No port is opened and nothing is added to the reverse proxy; who may
connect is who may SSH to the host.

On the Plenum host, as the user who will connect — a file with the database
URL only (not `plenum.env`, which also names the master key and the model
keys), and a script that starts the server with it:

```bash
install -m 600 /dev/null ~/.plenum-mcp.env
echo 'PLENUM_DATABASE_URL=postgresql://plenum:CHANGEME@localhost:5433/plenum' > ~/.plenum-mcp.env
cat > ~/plenum-mcp <<'EOF'
#!/bin/bash
set -a; . "$HOME/.plenum-mcp.env"; set +a
exec /opt/plenum/venv/bin/plenum serve
EOF
chmod 700 ~/plenum-mcp
```

On the machine with Claude Desktop: SSH to the host must work without a
password prompt (a key: `ssh-keygen`, then `ssh-copy-id you@plenum-host`),
because Claude Desktop cannot answer one. Check it — this should print
nothing and wait; Ctrl-C ends it:

```bash
ssh -T you@plenum-host ./plenum-mcp
```

Then in Claude Desktop's `claude_desktop_config.json` (Settings › Developer
› Edit Config), and restart Claude Desktop:

```json
{
  "mcpServers": {
    "plenum": {
      "command": "ssh",
      "args": ["-T", "you@plenum-host", "./plenum-mcp"]
    }
  }
}
```

What the tools return — room names, equipment, device addresses — goes to
the model provider behind that assistant. Decide whether that is acceptable
for your data before connecting one.

### 6c. Over the network: `/mcp` with an access token

An assistant that is not on the host, and has no SSH login to it, connects
to the web app's own address at `/mcp` (through the same reverse proxy; no
other port). [`connect-an-assistant.md`](connect-an-assistant.md) is the
page to hand to the person connecting: it covers any client (Claude,
ChatGPT, Codex, an editor's assistant), the bridge for a client that only
starts a local command, and a self-signed certificate. In short, every call
must carry an access token:

1. Sign in to Plenum, open Settings, and under **Access tokens** name the
   token for what will use it and choose how long it lasts (30 days, 90
   days or a year). The token is shown once: copy it.
2. In the assistant, add an MCP server of the HTTP kind at
   `https://plenum-host/mcp` with the header `Authorization: Bearer
   <the token>`. For Claude Code:

   ```bash
   claude mcp add --transport http plenum https://plenum-host/mcp \
     --header "Authorization: Bearer plm_…"
   ```

3. Check it from any machine — this lists nothing secret and answers `401`
   without the token:

   ```bash
   curl -s -o /dev/null -w '%{http_code}\n' -X POST https://plenum-host/mcp
   ```

What a token can do is what its user's role can do, read from the account
on every call: a viewer reads; an operator also builds; `migrate` and
`brick_load` are an admin's. Builds still need **Allow builds over MCP**
(§6a's switch covers both ways in). A change made this way is recorded
under the user's name. A token cannot name a path on the host: a tool's
file argument must be a file in the uploads folder.

A token stops when it expires, when it is revoked (its owner or an admin,
in Settings; `plenum token revoke <id>` on the host), when its user is
disabled, and when an admin resets that user's password. `plenum token
list` shows whose tokens exist and when each was last used; `plenum user
events` shows tokens made, revoked and refused.

The assistant must trust the host's certificate. With the reverse proxy's
own self-signed certificate (`tls internal`) most clients refuse the
connection until that certificate is trusted on the client machine or
replaced with one from your certificate authority.

`plenum serve` itself is stdio only; there is no MCP endpoint without a
sign-in.

## 7. Onboarding the first export

Open the web app → Onboard a source → drop the export on the page; it is
saved under `PLENUM_UPLOAD_DIR` and the rest of the page walks through
propose → review → build → load. Or copy the file to the host yourself and
either say so to the agent — in the panel or in Claude Code — or do it by
hand:

```bash
plenum inspect /opt/plenum/data/rooms.csv
plenum propose-mapping /opt/plenum/data/rooms.csv --scope rooms --source archibus
plenum proposals rooms                       # then `plenum decide`, or decide them with the agent
plenum build-mapping rooms --name rooms --source archibus --file /opt/plenum/data/rooms.csv
plenum load-locations /opt/plenum/data/rooms.csv --mapping rooms --dry-run
plenum load-locations /opt/plenum/data/rooms.csv --mapping rooms
plenum completeness
```

If an export matches a shipped preset (`plenum mappings`), the preset is
one of the proposals and accepting it is the whole mapping.

## 8. Live data: a VOLTTRON node writing into Plenum's database

VOLTTRON polls the controllers; its Postgres historian agent writes what the
drivers publish into *this* database, schema `volttron`, whose tables
migration 0011 created (partitioned by day). Plenum's `sample` view reads
them. One historian per node; every node writes to the one database.

Everything below was rehearsed end to end on 2026-11-07 against
`volttron 11.0.0rc3`, `volttron-platform-driver 2.0.0rc9`,
`volttron-lib-bacnet-driver 2.0.0rc4` (which brings `protocol-proxy-bacnet`
on bacpypes3 — the old `volttron-bacnet-proxy` agent is not used) and
`volttron-postgresql-historian 2.0.0rc6`; a BACnet device polled through the
real driver landed in `sample`. The modular VOLTTRON packages are all
release candidates, so every `pip install` needs `--pre`.

### 8.1 On the Plenum host: a role for the historian

As `postgres` (superuser), once (`sudo -u postgres psql -p 5433 -d plenum`,
with your cluster's port):

```sql
create role volttron login password '…';
alter role volttron set search_path = volttron;   -- its "data" and "topics" are ours
grant connect on database plenum to volttron;
grant volttron to plenum;                          -- plenum keeps maintaining the partitions
```

Then, as the Plenum user, `plenum migrate` (0015) — or, if the role came
later, `plenum conn maintain` — hands `volttron.data`, `volttron.topics` and
the sequence to the `volttron` role and grants it the schema. The historian
*must own* the tables: on start it runs `CREATE TABLE IF NOT EXISTS` and
`CREATE INDEX IF NOT EXISTS idx_data`, and Postgres checks ownership before
"if not exists". Do **not** give the historian a `table_prefix`: it is a
name prefix (`volttron_data` in `public`), not a schema.

`pg_hba.conf` needs a line for the node's address when the node is not this
host. Partitions: run `plenum conn maintain` daily (a systemd timer on the
Plenum host). It makes the days ahead and deletes samples past the retention
window that are in the data foundation (§9.1); `--keep-days` overrides the
window, which is otherwise the admin's setting, 90 days.

### 8.2 On the node: VOLTTRON

Python 3.11 or 3.12 (gevent 24.2 has no 3.13 wheels). As the service user
(`volttron` here; the platform refuses to run as root):

```bash
sudo useradd -m -s /bin/bash volttron
sudo -iu volttron
python3 -m venv ~/venv && . ~/venv/bin/activate && pip install -q --upgrade pip
pip install --pre volttron volttron-platform-driver volttron-lib-bacnet-driver \
    volttron-postgresql-historian volttron-lib-tree
#   volttron-lib-tree: the platform driver imports it but its rc does not declare it
echo 'export VOLTTRON_HOME=$HOME/.volttron; . $HOME/venv/bin/activate' >> ~/.bashrc
export VOLTTRON_HOME=$HOME/.volttron
pgrep -af "bin/volttron -vv"     # an older platform (a reach test, say) on the same host must be stopped first
volttron -vv -l $VOLTTRON_HOME/volttron.log &
```

The first start takes about a minute and **needs PyPI access**: the
platform runs poetry to write `$VOLTTRON_HOME/pyproject.toml` pinning
every package in the venv — so the **stock** `protocol-proxy-bacnet` must be
installed at that point (the fork's version is not on PyPI and poetry
refuses it; the platform then exits with "Could not find a matching version
of package protocol-proxy-bacnet"). Install the fork *after* 8.3. Behind a
proxy, export `HTTPS_PROXY` and point `REQUESTS_CA_BUNDLE`/`SSL_CERT_FILE`
at its CA before starting. `vctl status` says "No installed Agents found"
once it is up. (A systemd unit for the platform comes after it works by
hand; the unit sets `VOLTTRON_HOME` and the proxy variables.)

### 8.3 The historian and the platform driver

```bash
cat > $VOLTTRON_HOME/historian.yml <<'YML'
connection:
  type: postgresql
  params:
    dbname: plenum
    host: PLENUM-HOST        # where Plenum's Postgres is, from the node
    port: 5432               # the cluster's port (5433 in section 1's example)
    user: volttron
    password: "…"
tables_def:
  table_prefix: ""          # none: search_path puts us in schema volttron
  data_table: data
  topics_table: topics
  meta_table: topics
YML
vctl install volttron-postgresql-historian --agent-config $VOLTTRON_HOME/historian.yml \
     --vip-identity platform.historian --tag historian --start --enable
vctl install volttron-platform-driver --vip-identity platform.driver --tag driver --start --enable
vctl status          # historian HEALTH GOOD; the driver shows no health column
```

`vctl stop`/`restart` of an agent often reports "operation timed out" and
still works; check `vctl status`. The BACnet proxy is a subprocess the
driver launches per local interface (`python -m protocol_proxy.proxy …`).
It **outlives a driver restart**, and two proxies on one port split the
replies; and the driver starts it **once**, so a proxy stopped while the
driver runs is not started again and no BACnet device is read. So restart
the driver in this order, always: stop the driver, stop the proxy, start
the driver.

```bash
vctl stop --tag driver; pkill -f "protocol_proxy[.]proxy"; sleep 2; vctl start --tag driver
```

(The bracket keeps pkill from matching its own command line. Before 0.47.0
this section, and `plenum-node-sync`, stopped the proxy after the driver
had started, which sometimes left BACnet silent.)

Now the fork (8.5), on top of the stock package the platform pinned.

```bash
pip install --force-reinstall --no-deps \
    "git+https://github.com/plenum-project/plenum-node-bacnet@plenum-2.0.0rc4.post3"
vctl stop --tag driver; pkill -f "protocol_proxy[.]proxy"; sleep 2; vctl start --tag driver
```

### 8.4 From Plenum: register the node, devices, learn, bind, export

From 0.18.0 the last step here, the export and `push.sh`, is done by the
node itself (8.9). It is described because a node with no route to Plenum
still needs it, and because it is what the node's service does for you.

```bash
plenum node register node-1 --label "First node" --host NODE-IP/24    # ip/prefix: the proxy's local_interface
plenum node set node-1 --host NODE-IP/24                               # or fix it later (Settings: double-click the host)
plenum conn import node-1 /opt/plenum/data/devices.csv --prefix campus/bldg \
    --router 1010=10.0.0.41                  # one --router NET=IP per MS/TP trunk the file lacks
# devices.csv: Plenum's list (name,address,group,vendor,model,notes — template at
# /api/connections/template.csv), an export from your BAS (two common layouts are mapped
# automatically), or any CSV with --column name=Controller --column address=IP
plenum conn list node-1                      # devices behind an unknown router show "router?"
plenum conn set campus/bldg/PLANT_IO --address "bacnet://10.0.0.30/2011?dnet=2019&dadr=7F000001B4C2"
plenum conn remove campus/bldg/OLD_TEST      # a device and its learned points; bound points stay
plenum conn learn --node node-1 --unlearned-only --local-address NODE-IP/24
plenum conn points campus/bldg/VAV_201
plenum edit create-equipment VAV-201 --class brick:Equipment --location 201 --connection VAV_201 --commit
plenum edit bind-connection VAV_201 VAV-201 --commit
plenum conn export-config node-1 /opt/plenum/volttron-config
```

`export-config` writes, per bound device, `devices/<path>` (the driver
config: `device_address`, `device_id`, `local_interface`, the tuning
profile's knobs, and `publish_depth_first_all` + `all_publish_interval` —
the 2.0 driver publishes `…/multi` by default and the historian captures
only `…/all`), `registry/<path>.csv`, `bacnet-routes.json` (network →
router IP for every routed device) and `push.sh`. Copy the directory to the
node and, as the volttron user with `vctl` on PATH:

```bash
sh volttron-config/push.sh        # vctl config store … for each device; installs bacnet-routes.json
vctl stop --tag driver; pkill -f "protocol_proxy[.]proxy"; sleep 2; vctl start --tag driver
vctl config list platform.driver
```

Back on the Plenum host, `plenum conn list node-1` shows `last sample` advancing
within two poll intervals, and `select * from sample order by ts desc limit
5` has rows. `plenum conn learn` needs `pip install 'plenum[bacnet]'` in the
Plenum venv and UDP 47808 open from both hosts to the devices (unicast; no
BBMD).

### 8.4a Keeping it running: systemd

Run the platform as a service so it comes back after a restart, and run
`plenum conn maintain` daily so the sample partitions are made and old ones
dropped. Two units and a timer, in `/etc/systemd/system/`. These follow the
install in use; adjust users and paths to yours.

```ini
# /etc/systemd/system/volttron.service        (on the node)
[Unit]
Description=VOLTTRON platform
After=network-online.target

[Service]
User=volttron
Environment=VOLTTRON_HOME=/home/volttron/.volttron
# Environment=HTTPS_PROXY=...                 if the node reaches PyPI through a proxy
ExecStart=/home/volttron/venv/bin/volttron -vv -l /home/volttron/.volttron/volttron.log
ExecStop=/home/volttron/venv/bin/vctl shutdown --platform
Restart=on-failure

[Install]
WantedBy=multi-user.target
```

```ini
# /etc/systemd/system/plenum-maintain.service  (on the Plenum host)
[Unit]
Description=Plenum: sample partitions and retention

[Service]
Type=oneshot
User=YOURUSER
EnvironmentFile=/opt/plenum/plenum.env
ExecStart=/opt/plenum/venv/bin/plenum conn maintain
```

```ini
# /etc/systemd/system/plenum-maintain.timer
[Unit]
Description=Plenum: daily maintenance

[Timer]
OnCalendar=*-*-* 02:17:00
Persistent=true

[Install]
WantedBy=timers.target
```

Stop the platform you started by hand first (`vctl shutdown --platform`),
then:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now volttron plenum-maintain.timer
```

The agents were installed with `--enable`, so they return with the platform.
Day to day:

```bash
sudo systemctl status volttron plenum-maintain.timer
sudo -iu volttron bash -c '. ~/venv/bin/activate; export VOLTTRON_HOME=$HOME/.volttron; vctl status'
sudo journalctl -u plenum-maintain --since yesterday
```

A block of several lines does not survive `sudo -iu volttron bash -c '…'`
(the line ends are lost): put it in a file and run `sudo -iu volttron bash
/tmp/FILE`.

### 8.5 Devices behind routers (MS/TP)

The stock proxy learns routers only from a *local broadcast*
(Who-Is-Router-To-Network), which never leaves the node's subnet, and a
site's routers are often on another one. The plenum-project build of the
proxy (`plenum-node-bacnet`) adds static routes: at start the proxy reads the
file named by `BACNET_PROXY_STATIC_ROUTES` (default
`$VOLTTRON_HOME/bacnet-routes.json`, which `push.sh` installs) and tells
bacpypes3 that network N is reached through router IP. Install the fork in
the node's venv (8.3, after the platform's first start), set the variable in
the platform's environment if the file lives elsewhere, and restart the
driver after `push.sh` whenever the routes change. Until the fork is
installed, routed devices are exported but will poll "no response".

**Routed devices timed out until 0.7.6 — it was not the routers.** Through
0.7.5 every read of a device behind a router timed out, from Plenum (Ping,
Learn) and from the node. A packet capture on the Plenum host showed the
router forwarding the request and the device's answer coming back in about
100 ms; bacpypes3 dropped the reply because only half of its routing cache
had been filled (decisions 2026-11-09). 0.7.6 fixes Plenum's side; the
node's proxy needs the fork at `plenum-2.0.0rc4.post2` or later (`post1`
has the half-filled cache; `contrib/plenum-node-bacnet` is the same
change as a patch). Install `post3`: see the next paragraph. No BBMD or foreign-device
registration was needed: a router answers a unicast routed request from
another subnet. An unanswered unicast Who-Is-Router-To-Network proves
nothing — its answer is a broadcast on the router's own subnet.

**A device that answers Plenum's ping and polls "no response" — its I-Am
does not reach the node.** The proxy polls with bacpypes3's `BatchRead`,
which will not read a device it has no I-Am from: it sends a Who-Is and,
with none back, reports "no response" for every point *without sending a
read*. Many MS/TP devices answer a Who-Is by broadcast; their router puts
that on its own subnet, and a node on another subnet never sees it. Plenum's
Ping and Learn read the device directly, so they work, and the node's poll
does not. The signs: `Failed to poll devices/…` in `volttron.log` for the
device, a capture on the node that shows a Who-Is going out to it and no
read after, and neighbours on the same router that poll (they answer a
Who-Is by unicast). It follows the device's make, so it looks like a fault
of one device type or one network; it is neither, and it is not
ReadPropertyMultiple or the route table. The fork at
`plenum-2.0.0rc4.post3` reads the device object directly when no I-Am
comes and goes on. On the first building with many routed devices 24 of 42
polled "no response" until `post3`; all 42 sampled within two polls of it.

```bash
sudo grep "Failed to poll devices/SITE" /home/volttron/.volttron/volttron.log | tail
```

To check a routed device that does not answer, capture while pinging it
(the capture needs root):

```bash
sudo timeout 20 tcpdump -lni any -X "udp and host ROUTER_IP" &
sleep 2; plenum conn ping SITE/DEVICE --timeout 8; wait
```

A request out and nothing back: the router or the network between. A short
reply from the router: it rejected the network number. A full reply and
still "no answer": Plenum's fault.

**Plenum's own BACnet port.** Learn and Ping are sent by Plenum, not the
node, from a UDP port the operating system picks — never 47808, which the
node's BACnet proxy holds when both run on one host. Devices answer the
port they were asked from. If a firewall between Plenum and the devices
passes only a fixed source port, name one in `plenum.env`
(`PLENUM_BACNET_PORT=47809`) and have that port allowed.

### 8.6 Credentials: the master key, logins, node tokens

Logins a device needs (Distech REST today) live in Plenum's
credential store, encrypted before they reach the database (decisions
2026-11-09). Devices refer to one by name, `secret://plenum/NAME`; the node
fetches it from Plenum with its own token and holds it in memory only.
Nothing secret goes in `plenum.env`, VOLTTRON's config store or a device
config.

**The master key — once per install, as the user the service runs as:**

```bash
bash
set -a; . /opt/plenum/plenum.env; set +a
mkdir -m 700 -p /opt/plenum/keys
echo 'PLENUM_MASTER_KEY_FILE=/opt/plenum/keys/master.key' >> /opt/plenum/plenum.env
export PLENUM_MASTER_KEY_FILE=/opt/plenum/keys/master.key
/opt/plenum/venv/bin/plenum secrets init       # writes the key, mode 600
/opt/plenum/venv/bin/plenum secrets status     # master key: OK <kid>
sudo systemctl restart plenum-web
```

Naming the file in `plenum.env` keeps the service and your shell on the same
key (the default, `~/.plenum/master.key`, depends on whose home it is).
**Back the key up now, somewhere other than the database backups.** A
`pg_dump` holds only ciphertext; without the key no stored secret can be
read and every login has to be entered again.

Optional, where systemd is 250 or newer: seal the key to the host so a
copied disk or backup cannot use it (the TPM is used if the VM has one).

```bash
sudo mkdir -p /etc/plenum
sudo systemd-creds encrypt --name=plenum-master-key /opt/plenum/keys/master.key /etc/plenum/master-key.cred
# plenum-web.service, [Service]:  LoadCredentialEncrypted=plenum-master-key:/etc/plenum/master-key.cred
sudo systemctl daemon-reload && sudo systemctl restart plenum-web
```

Plenum reads `$CREDENTIALS_DIRECTORY/plenum-master-key` first. Once the
service works sealed and the plain key is backed up offline, remove it from
the host (`shred -u`); CLI `secrets` commands then run through the same
credential: `sudo systemd-run --pipe --wait -p User=YOURUSER -p
EnvironmentFile=/opt/plenum/plenum.env -p
LoadCredentialEncrypted=plenum-master-key:/etc/plenum/master-key.cred
/opt/plenum/venv/bin/plenum secrets status`.

**Logins.** Each kind of data source keeps its own: Data sources › *the
source* (e.g. Distech REST) › Credentials › *New credential* — an operator
or an admin — or on the host `plenum secrets set NAME --username USER
[--source KIND]` (the secret is asked for, never typed on the command line;
the source is `distech-rest` unless given). A credential attaches only to
devices of its own kind. A secret can be replaced, never read back.
Attach it to devices with `plenum conn set DEVICE --credential NAME` (or the
agent's `set_connection`, which sees names only). `plenum secrets events`
is the trail: every set, replace, use, fetch and denial.

**The node's token.** Issued on the Plenum host only: there is no HTTP
route that hands one out. Issuing revokes the node's previous token.

```bash
/opt/plenum/venv/bin/plenum node token node-1 --out /tmp/node.token
sudo install -o volttron -g volttron -m 600 /tmp/node.token /home/volttron/.volttron/plenum-node-token
shred -u /tmp/node.token
```

On the node, the drivers that need logins use `plenum-node-credentials`
(`node/credentials` in this repository; its wheel is on the same release
page as Plenum's, with the same version number). Install it in the node's
venv after the platform's first start, like the proxy fork:
`pip install plenum_node_credentials-<version>-py3-none-any.whl`.
Give the platform's unit Plenum's address and CA:

```ini
# volttron.service, [Service]
Environment=PLENUM_URL=https://plenum.example.org
Environment=PLENUM_CA_FILE=/etc/plenum/plenum-ca.crt
```

With Caddy's `tls internal`, the CA is Caddy's root,
`/var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt` — copy it
to the node as `plenum-ca.crt`. The client trusts only that CA; it never
turns verification off. The token can also be sealed: `LoadCredentialEncrypted=plenum-node-token:…`
in the unit instead of the file. Settings › Nodes shows each node's token
(prefix, last used) and revokes it.

**Rotating the master key:** `plenum secrets rotate-key`. Every data key is
re-wrapped in one transaction (the secrets themselves are not touched); the
new key replaces the file and the old one is kept as
`master.key.<kid>.retired`. Back up the new key, then delete the retired one
(it decrypts only old backups). With a sealed key, give `--out PATH`, seal
the new file and restart.

Nodes and their tokens are an admin's (§5a); credentials are an operator's. The MCP
server over HTTP is the web app's `/mcp`, signed in by an access token (§6).

### 8.7 Distech ECLYPSE controllers (REST API v1 or v2)

Distech controllers are read over their REST API by `plenum-node-distech`
([`node/distech`](../node/distech/README.md) in this repository; its wheel is
on the same release page as Plenum's, with the same version number), which
detects per controller whether it serves REST API v1 or v2. The
same client does Plenum's Learn, so Plenum learns a controller the way the
node will poll it.

**On the Plenum host** (Learn), in Plenum's venv — the client needs only
`requests`, so the driver goes in without its platform dependencies:

```bash
/opt/plenum/venv/bin/pip install requests
/opt/plenum/venv/bin/pip install --no-deps plenum_node_distech-<version>-py3-none-any.whl
sudo systemctl restart plenum-web
```

**In Plenum:**

1. Data sources › Distech REST › Credentials › *New credential*: one per
   login. Don't assume one per building — controllers in one building can use different
   logins.
2. Data sources › Distech REST › *Add device*: the name, the controller's
   address (`https://IP`), its credential, the node, a tuning profile. Many
   at once: drop a list into the agent; it asks which credential each group
   uses.
3. Select the controller › *Ping selected* — its status goes from unknown
   to ok (hover: which REST API answered, login accepted) or fail (why). Then double-click it ›
   *Learn* — Plenum decrypts the login for that one request (recorded in
   Credentials › Activity), detects
   v1/v2 and records every point object. Bind points as for BACnet.
4. Settings › Nodes › *Export VOLTTRON config*. The device config carries
   `credential: secret://plenum/<name>` — a reference, never the secret.

**On the node**, as the `volttron` user, after the platform's first start
(the same rule as the proxy fork in 8.3 — poetry pins what PyPI has):

```bash
pip install plenum_node_credentials-<version>-py3-none-any.whl
pip install --no-deps plenum_node_distech-<version>-py3-none-any.whl
```

The node needs its token, `PLENUM_URL` and `PLENUM_CA_FILE` (8.6). Then
`sh volttron-config/push.sh` and `vctl restart --tag driver`. Each poll
reads every bound point in requests of up to 100 references. Status flags
are read with the values and published as `<point>.statusFlags` only while
one is set; `sample` turns them into `in_alarm`, `fault`, `overridden`,
`out_of_service` (false when none was published for a Distech point, null
for kinds that do not report them). When a controller refuses the login
(the password was replaced in Plenum), the driver fetches it again once.

**Not yet seen on a live v2 controller** (v1 is): binary and multi-state
values and status flags in a v2 bulk read. Check them on the first v2
controller polled — compare a few values with the controller's own page.

### 8.8 Modbus devices

Modbus has no learn: a device's points are built in Plenum and each is read
from the device as it is built (decisions 2026-11-09). Plenum reads the
device itself for that, so the Plenum host needs the Modbus library and a
route to the device (TCP 502, or the port its gateway listens on):

```bash
/opt/plenum/venv/bin/pip install modbus-tk
sudo systemctl restart plenum-web
```

**In Plenum:**

1. Data sources › Modbus › *Add device*: the name, the host (the device's
   IP, or its gateway's), the port and the unit id of the device.
2. Select it › *Ping selected*: status ok means something answered Modbus
   at that host and unit id.
3. With it selected › *Points* › *Add point*: name, address, data type. The
   address is typed as the register list writes it — 43060 is holding
   register 3059 on the wire, and Plenum says so beside the field (or choose
   "wire (from 0)"). The value under *reads now* is the device's, read again
   on every change. Below it the same registers are shown every common way,
   and one register lower — if the value is wrong, pick the row that is
   right.
4. Built points wait on the device, unpolled. Bind them in the Tree as for
   any other device; bound points are polled after the next export (below).
5. More devices of the model: in the first one's Points, *Save as
   template…*; then *Apply template…* in another device's Points, or Data
   sources › Modbus › Templates to apply it to several. Applying copies the
   points; read each device afterwards.

**With the agent.** Drop the maker's register list (.xlsx or .csv) into the
agent and say which quantities you want on which device ("total kW and
voltage A-B on MTR-1"). It finds those rows, reads the device with each,
shows the values and builds the points on your go. For a spreadsheet the
Plenum host needs one more library: `/opt/plenum/venv/bin/pip install
openpyxl`.

**Polling (0.7.5).** Bound Modbus points are exported to the node like any
other device's. The node needs VOLTTRON's Modbus driver, once, as the
volttron user in its venv (it adds the driver, `protocol-proxy-modbus` and
`pymodbus`, and changes no package already there — `pip install --pre
--dry-run …` shows that first):

```bash
pip install --pre volttron-lib-modbus-driver
vctl restart --tag driver
```

Then `plenum conn export-config` and `push.sh` as in §8.4. A Modbus
device's config is `driver_type: modbus` with `device_address`, `port` and
`unit_id`; its registry has one row per bound point — table, wire address,
data type, word order. The node needs a route to the device or its gateway
(TCP 502 or the gateway's port), as the Plenum host does.

This is VOLTTRON's `modbus` driver, not `modbus_tk`: the Modbus-TK driver
has no release for the 2.0 driver framework. Two things follow.

- **Scale is applied by Plenum, not the driver.** The driver publishes the
  value as it decodes it (its `transform` setting is not implemented), so
  `volttron.data` holds the device's own number and the `sample` view
  multiplies by the point's scale. Query `sample`, not `volttron.data`.
  Changing a point's scale re-reads its whole history at the new scale.
- **Check the first poll of each device** against *reads now* in its
  Points panel. Plenum's live read and the node's poll are different
  libraries; the tests hold their decodings equal, and the first poll is
  the check on a real device.

### 8.9 The node keeps its own configs current (`plenum-node-sync`)

From 0.18.0 the export, the copy and `push.sh` of 8.4 are not needed day to
day. A small service on the node asks Plenum for the node's device configs
every half minute, with the node's token (8.6), stores what changed with
`vctl`, deletes what Plenum withdrew, and reports back. Bind a point in
Plenum and the node has it within two minutes; its first sample is in the
historian a minute or two after that (see below). Plenum never connects to
the node: the node needs HTTPS to Plenum, which it already has for its
logins.

From 0.24.0 the same service also tells Plenum, once a minute, how the
node's own machine is (processor, memory, disks) and which version of
Plenum's packages it runs, for the Diagnostics page (10). It needs nothing
set up, and a Plenum older than 0.24.0 is simply not told.

From 0.48.2 it also says how VOLTTRON on the node is doing: which of its
processes run, read from `/proc`, and how many polls the driver skipped,
counted in the log VOLTTRON was started with (`-l FILE`, as in 8.4a). It
finds both by itself when it runs as the user VOLTTRON runs as. If VOLTTRON
logs somewhere else, name the file in the unit:
`Environment=PLENUM_SYNC_VOLTTRON_LOG=/path/to/volttron.log`.

`plenum-node-sync` is part of `plenum-node-credentials` (8.6), so the node
has it once that wheel is at 0.18.0. It runs as the user VOLTTRON runs as,
with VOLTTRON's venv on its PATH so that it finds `vctl`.

**Look before it changes anything.** On its first run the service treats
every device config already in the platform driver's store as Plenum's: one
Plenum no longer wants is deleted. `--dry-run` lists what a run would store
and delete, and changes nothing:

```bash
cat > /tmp/sync-dry-run.sh <<'SH'
. ~/venv/bin/activate
export VOLTTRON_HOME=$HOME/.volttron
export PLENUM_URL=https://plenum.example.org
export PLENUM_CA_FILE=/etc/plenum/plenum-ca.crt
plenum-node-sync --dry-run
SH
sudo -iu volttron bash /tmp/sync-dry-run.sh
```

**The service**, in `/etc/systemd/system/` on the node:

```ini
# /etc/systemd/system/plenum-node-sync.service
[Unit]
Description=Plenum: keep this node's driver configs current
After=volttron.service network-online.target
Wants=volttron.service

[Service]
User=volttron
Environment=VOLTTRON_HOME=/home/volttron/.volttron
WorkingDirectory=/home/volttron/.volttron
Environment=PATH=/home/volttron/venv/bin:/usr/bin:/bin
Environment=PLENUM_URL=https://plenum.example.org
Environment=PLENUM_CA_FILE=/etc/plenum/plenum-ca.crt
ExecStart=/home/volttron/venv/bin/plenum-node-sync
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now plenum-node-sync
sudo journalctl -u plenum-node-sync -n 20     # "stored N, deleted M (revision ...)"
```

Settings › Nodes shows the result under **device configs**: *current*,
*applying…* (the node has asked and not finished), *failed* (hover for the
node's error) or *not syncing* (the node has never asked: the service is
not running, or cannot reach Plenum). Home lists a node that failed, or
that stopped asking, under what needs attention.

- **`vctl` writes a log file in the directory it is started from.** The
  service starts it in `VOLTTRON_HOME`; started anywhere it cannot write
  (a unit's default is `/`), every `vctl` call fails with a
  `PermissionError` on that log file.
- **The first apply of a large building takes minutes.** Each device is two
  `vctl` calls. A few hundred devices is some minutes; after that only what
  changed is stored.
- **The driver is stopped while device configs are stored**
  (`PLENUM_SYNC_RESTART=changes`, the default). The registry of a device
  the node does not hold yet is stored first, while the driver runs; then
  the driver is stopped, the device configs go in, and it is started again.
  The driver is down for about 0.85 s per device stored, plus a few
  seconds for the stop and the start (measured on a node storing 46
  devices, 12/3: about 40 s). The driver is started again whatever
  happened.
- **What a stop costs, and when the driver is stopped.** The driver
  publishes each device's values on the minute and, after a start,
  publishes nothing until the second minute boundary: it polls from the
  next boundary and publishes one interval later. So a stop and a start
  inside one minute cost one 1-minute sample, and every boundary the
  driver is down across costs one more: the 46 devices above were stopped
  at :4x, started at :23 of the next minute, and missed two. From 0.18.10
  the sync waits, under a minute, and stops the driver at :03, just after
  the minute's publish, when that saves a boundary; about sixty devices
  then fit in the one minute. A node with nothing to poll yet is not made
  to wait. `PLENUM_SYNC_STOP_AT` is the second (3), or `off`. This is for
  poll intervals of whole minutes.
- **Never store device configs into a running driver in bulk.**
  `volttron-platform-driver` 2.0.0rc9 builds a whole new poll schedule for
  each device it is given while running and keeps the old ones: after the
  k-th device every device is polled k times a minute. Forty devices stored
  that way on 12/3 stopped a node's sampling for three minutes (the driver
  ran out of sockets: `filedescriptor out of range in select()`,
  `Connection pool is full`, and `Config update to agent platform.driver
  timed out` in `volttron.log`). A restart clears it. This is what the
  modes `routes` (restart only when the BACnet routes changed) and `never`
  do, and what `vctl config store` by hand does: use them for a device or
  two, and restart the driver after.
- **`PLENUM_SYNC_INTERVAL`** is the seconds between asks (30; 5 at least).
- **A node that cannot reach Plenum keeps polling what it has.** Nothing is
  deleted because Plenum did not answer, or because its token was revoked.
- **`plenum conn export-config` still works**, for a node with no route to
  Plenum. Use one or the other on a node, not both: a device stored by hand
  is one the service does not know it stored.

### 8.10 Sync sources: a system that sends its own samples (0.30.0)

Some points are held by a system that already has their samples with
their own times, such as an existing historian. Plenum does not read it;
a sender on that system calls Plenum. `data-integration.md` (Sync sources)
has the design and the three calls. It needs no node and no VOLTTRON: only
HTTPS from the sending system to Plenum.

1. **Add the source**, as an admin. On the host:

   ```
   /opt/plenum/venv/bin/plenum sync add historian --label "Old historian" --commit
   ```

   or Data sources, Sync sources, Sources, **Add and show its token**. The
   token is printed once. Plenum keeps only its hash; a lost token is
   replaced with `plenum sync token historian --commit`, which stops the
   old one at once.
2. **Give the sender the token and Plenum's address.** The reference sender
   in `examples/sync-sender/` takes them from `PLENUM_URL` and
   `PLENUM_SYNC_TOKEN` and reads two CSV files; it is there to try the
   path and to be read by whoever writes a sender for a real system.

   ```
   export PLENUM_URL=https://plenum.example.org
   export PLENUM_SYNC_TOKEN=pln_...
   python3 examples/sync-sender/sync_sender.py points.csv samples.csv --loop
   ```
3. **Bind its points** on Data integration: the source is one entry under
   Devices and opens as its sites, their equipment and their points
   (0.30.1). `plenum sync points historian` lists the same from the host;
   add `--bound` for only what is in the model.
   A system with several projects: say which one the source is for, with
   `plenum sync set historian --project NAME --commit` or **Set…** on the
   screen (0.30.2). To have the list sent again when the source has new
   points, `plenum sync learn historian --commit` or **Learn**; the sender
   sends it at its next call.
4. **Check it**: `plenum sync list` says when each source was last heard,
   how many points are bound, and how many samples were taken and not
   taken, with the last reason.

Things to know:

- **Only bound points take samples**, and none older than Postgres keeps
  (Settings, data foundation, "Keep samples in Plenum"). Older data is past
  data.
- **Past data (0.41.0)** is asked for in Plenum: **Past data** on the
  source's row, or

  ```bash
  /opt/plenum/venv/bin/plenum sync past historian                                   # sites, points ready, requests
  /opt/plenum/venv/bin/plenum sync past historian --ask --site "North Site" --since 2024-01            # dry run
  /opt/plenum/venv/bin/plenum sync past historian --ask --site "North Site" --since 2024-01 --commit
  /opt/plenum/venv/bin/plenum sync past historian --months                          # each request's months
  ```

  The sender picks the request up at its next call, sends a month at a
  time to the landing table (so it needs its own settings for the store),
  and Plenum copies each month to the points (`data-integration.md`, Bring
  in past data). A file, or a sender that does not take requests, still
  goes by History import (9.2).
- **The sender keeps no state.** It asks Plenum what each point has and
  sends what is newer, so it can be restarted or reinstalled freely.
- **How often** it is asked to send is the tuning of its sites: 15
  minutes unless changed on Data sources.
- **A call is at most 8 MB**: 5,000 points or 50,000 samples. A sender
  sends more in parts.
- **A proxy in front of Plenum** must pass `/api/sync/` like the rest of
  `/api/`, and allow a request body of 8 MB.

### 8.11 MQTT sources: listening to a broker (0.31.0)

Devices and systems that publish to an MQTT broker are a source with
nothing installed on their side: Plenum subscribes. `data-integration.md`
(MQTT sources) has the design. It needs no node and no VOLTTRON: only a
route from the Plenum host to the broker's port (8883 with TLS, 1883
without). Plenum never publishes.

Since 0.31.1 nothing is installed or started for it: the web app
listens by itself (`plenum-web`), and a source added on the screen is
taken up within seconds.

1. **Check the route** from the Plenum host:

   ```
   nc -vz broker.example.org 8883
   ```
2. **Optional: the listener as a service of its own.** Only for a site
   that wants listening to go on while the web app is restarted. It reads
   `plenum.env` as the web app does, and needs the master key to open the
   broker's login (8.6), so it runs as the same user. One listener listens
   at a time, whoever started it: with this service running, the web app's
   own waits and takes over if the service stops. `PLENUM_MQTT=off` in
   `plenum.env` keeps the web app from listening at all.

   ```ini
   # /etc/systemd/system/plenum-mqtt.service
   [Unit]
   Description=Plenum MQTT listener
   After=network-online.target postgresql.service

   [Service]
   User=YOURUSER
   EnvironmentFile=/opt/plenum/plenum.env
   ExecStart=/opt/plenum/venv/bin/plenum mqtt run
   Restart=always
   RestartSec=5

   [Install]
   WantedBy=multi-user.target
   ```

   ```
   sudo systemctl daemon-reload && sudo systemctl enable --now plenum-mqtt
   journalctl -u plenum-mqtt -f
   ```

   With no source yet it idles. It takes up a source, or a change to one,
   within seconds; it is restarted only after an upgrade. To go back to
   the web app alone: `sudo systemctl disable --now plenum-mqtt`.
3. **On the broker, give Plenum a login of its own** that may only read the
   topics it needs. Do not reuse another system's login or client name: a
   broker keeps one connection a client name and would disconnect the
   other system.
4. **Store that login**, as an operator: Data sources, MQTT, Credentials;
   or

   ```
   /opt/plenum/venv/bin/plenum secrets set broker --username plenum --source mqtt
   ```
5. **Add the source**, as an admin: Data sources, MQTT, Sources, **Add an
   MQTT source…**; or

   ```
   /opt/plenum/venv/bin/plenum mqtt add lorawan broker.example.org \
       --label "LoRaWAN sensors" --credential broker --layout lorawan-uplink --commit
   ```

   `plenum mqtt presets` lists the layouts. For a broker with no TLS add
   `--tls off` (port 1883); for one with a private certificate,
   `--ca-file /path/to/ca.crt`.
6. **Try it** before binding anything:

   ```
   /opt/plenum/venv/bin/plenum mqtt check lorawan
   ```

   It connects under a name of its own, listens for 20 seconds, prints the
   devices and values it read, and writes nothing. Devices that report
   every few minutes need `--seconds 300`.
7. **Bind the values** on Data integration: the source is one entry under
   Devices and opens as its groups, their devices and their values.
8. **Check it**: `plenum mqtt list`, or the source's row, says whether the
   listener is connected, how many messages it heard, how many were not
   readable with the last reason, and how many samples were taken.

Things to know:

- **Only bound values keep samples.** The rest are counted and dropped.
- **`no listener`** on a source means nothing has listened for two
  minutes: restart `plenum-web` (and look for `PLENUM_MQTT=off` in
  `plenum.env`). `journalctl -u plenum-web | grep plenum.mqtt` shows what
  the listener said.
- **`not connected`** carries the broker's reason. *Not authorized* is the
  login; a time-out is the route or the port. *The broker closed the
  connection before answering* is the broker's host turning Plenum's
  address away before the broker sees the login: an access list on that
  host (`/etc/hosts.allow`, where the broker is built to use it) or a
  firewall. The broker's own log names the address it turned away.
- **Not readable** messages are ones the layout does not fit. For a
  LoRaWAN network server the usual cause is a device with no decoder: its
  uplinks carry raw data and no values.
- **A plain connection** sends the login and every message in the clear.
  Use it only on a network you trust, and move to TLS when the broker
  offers it.

### 8.12 Plenum's own broker: for a site that has none (0.32.0)

Devices that publish over MQTT need a broker. Where the site has one, use
it (8.11). Where it has none, Plenum runs one: a standard Mosquitto that
Plenum starts, sets up and stops. `data-integration.md` (Plenum's broker)
has the design.

1. **Install Mosquitto** on the Plenum host, once, and keep the system's
   own copy from starting: Plenum runs it itself, with its own settings.

   ```
   sudo apt-get install -y mosquitto
   sudo systemctl disable --now mosquitto
   ```
   On a host where AppArmor keeps Mosquitto to its own folders (Ubuntu
   from 26.04: the file `/etc/apparmor.d/mosquitto` exists), let it into
   Plenum's folder as well, once. Without this the Broker screen reads
   *stopped* and says Mosquitto is unable to open its config file. The
   folder is `.plenum/broker` in the home of the user Plenum runs as (or
   `PLENUM_BROKER_DIR`); write its full path in the rule:

   ```
   echo 'owner /home/plenum/.plenum/broker/** rwk,' | sudo tee -a /etc/apparmor.d/local/mosquitto
   sudo apparmor_parser -r /etc/apparmor.d/mosquitto
   ```

   The same holds for certificate files (step 6): on such a host keep
   them under `/etc/mosquitto/certs/`, which the profile already allows,
   or add a rule for where they are.
2. **Open the port** devices will connect to (1883, or 8883 encrypted) in
   the host's firewall, from the networks the devices are on.
3. **Switch it on**, as an admin: Data sources, MQTT, **Broker**,
   **Switch on**; or

   ```
   /opt/plenum/venv/bin/plenum broker on --commit
   ```

   Within seconds it reads *running*. `plenum broker show` says the same.
4. **Give each device a login**: **Add a device login…**, or

   ```
   /opt/plenum/venv/bin/plenum broker add-login gateway-roof --topic 'site/roof/#' --commit
   ```

   The password is shown once. Enter it in the device with the Plenum
   host's address, the port and the login's name.
5. **Listen to it**: **Listen to it…** on the Broker screen, or

   ```
   /opt/plenum/venv/bin/plenum broker listen devices --layout json --commit
   ```

   That adds an MQTT source for the broker. Bind its values on Data
   integration as in 8.11.
6. **Encrypted, when devices can**: **Change…** on the Broker screen, or

   ```
   /opt/plenum/venv/bin/plenum broker set --port 8883 \
       --cert-file /etc/ssl/certs/plenum.crt --key-file /etc/ssl/private/plenum.key --commit
   ```

   The user Plenum runs as must be able to read both files.

Things to know:

- **Plenum runs the broker from the web app** (`plenum-web`): stopping
  Plenum stops the broker, and devices reconnect when it is back. Its
  files are in `~/.plenum/broker` of the user Plenum runs as
  (`PLENUM_BROKER_DIR` to put them elsewhere). Do not edit them: they are
  written again.
- **`stopped`** carries the reason. *Mosquitto is not installed* is step
  1. *Address already in use* is another broker on the port: the system's
  own copy (step 1), or change the port.
- **Two ports.** Devices use the one you set. Plenum itself reads the
  broker on 1884, which only the host reaches; leave it closed in the
  firewall.
- **Not encrypted** means logins and messages cross the network in the
  clear. Use it only on a network you trust.
- **Back up** as before: logins are in Postgres. The broker's files are
  written from it.

### 8.13 A building system that publishes its points (0.32.1)

A building management system or a supervisory controller that can publish
over MQTT is an MQTT source like any other (8.11), on the site's broker or
on Plenum's (8.12). What it is set to send decides the layout:

| It sends | Topic to give it | Layout in Plenum |
|---|---|---|
| One value a topic, as plain text (`12.5`) | `site/ahu3/sat`: the last part is the value, the rest the device | **One value per topic** |
| Names and values in one object (`{"sat": 12.5, "rat": 21}`) | `site/ahu3`: one topic a device | **JSON**, with the part of the topic that is the device |
| A list of records (`{"sensors": [{"id": "sat", "value": 12.5}]}`) | `site/ahu3`, or one topic for everything | **JSON**, with **values at** set to the list's name (`sensors`) |

1. On the broker, give the system a login that may publish to its topics
   (on Plenum's broker: **Add a device login…**, with `site/#`).
2. In the system, add the broker (the host, the port, the login), and
   publish a few points first.
3. Try it before binding anything:

   ```
   /opt/plenum/venv/bin/plenum mqtt check CODE
   ```

   It lists the devices and values the layout read, and writes nothing.
4. Bind the values on Data integration, and set each point's unit there:
   a unit in a message is not read.

Things to know:

- **Time.** A message with no time in it is stamped when it arrives. Where
  the system can put a time in each record (`time` or `ts`), that time is
  used, and it can send several readings of a value in one message.
- **Names are the system's.** A value is known by its topic and its name
  in the message. If the system's names change, the values are listed
  again as new ones and must be bound again. Publish under names that
  stay.
- **What stops arriving is not marked missing**; the group's **Expected
  every** says when silence is a fault.
- **Published points may count** against what the system is licensed
  for. Ask its supplier before publishing a whole building.

### 8.14 Haystack sources: reading a server's stored history (0.34.0)

A server that keeps history and answers the open Haystack protocol, such
as a building controller with a Haystack service installed, is read by
Plenum: it signs in and reads the stored history of the points that are
bound. `data-integration.md` (Haystack sources) has the design. It needs
no node, no VOLTTRON and nothing installed on the server: only a route
from the Plenum host to the server's HTTPS port, and a user there.
Plenum never writes to the server and never subscribes to live values.

Nothing is installed or started for it: the web app reads by itself
(`plenum-web`), and a source added on the screen is taken up within
seconds. `PLENUM_HAYSTACK=off` in `plenum.env` keeps the web app from
reading; `plenum haystack run` is the same reader as a command, for a
site that wants it as a service of its own (the unit in 8.11 with that
command). One reader reads at a time, whoever started it.

1. **A user on the server for Plenum**, of its own, that may only read,
   and that sees only what Plenum should bring in. Do not use a person's
   login: it stops working when that person's password changes, and it
   can do more than read.
2. **Check the route** from the Plenum host. Any answer, a redirect to a
   login page included, means the server is reached:

   ```
   curl -s -o /dev/null -w "%{http_code}\n" https://server.example.org/haystack/about
   ```
3. **The login**, in the credential store (8.6): on Data sources,
   Haystack, **Credentials**, or in a shell, where the password is asked
   for and not typed on the line:

   ```
   /opt/plenum/venv/bin/plenum secrets set plant-login --username plenum --source haystack
   ```
4. **The source.** On Data sources, Haystack, **Sources**, **Add a
   Haystack source…**: the address of the server's Haystack service and
   the login. Or

   ```
   plenum haystack add plant https://server.example.org/haystack \
       --credential plant-login --commit
   ```

   A server with a private certificate is given its CA file
   (`--ca-file`). Sign-in is found by asking the server; `--sign-in`
   names it when that fails (`haystack`, `station`, `basic`).
5. **Test** it (`plenum haystack check plant`): Plenum signs in, reads
   the server's name, three points and a day of one point's history, and
   says what each step returned. Nothing is written.
6. **Learn** (`plenum haystack learn plant --commit`): one read of the
   source's filter, `point and his` unless changed. On a server with a
   very large number of points, narrow the filter to a site first.
7. **Bind** on Data integration, as for any source. Only a bound point is
   read. A newly bound point catches up a day a request from as far back
   as Postgres keeps point data.

**How gently it reads.** One request at a time, one point and at most a
day of history a request, a pause between requests (250 ms unless
changed) that grows by itself when the server answers slowly, and a
round over the bound points every 15 minutes. All of it is on the
source's **Edit…**. `plenum haystack list` shows, for each source,
whether Plenum is signed in, the last round, the points still behind and
the pause in use.

**When it reads "not signed in".** The reason is beside it. The login
being refused is the user or its password on the server. A certificate
that cannot be checked needs the CA file. After five unanswered requests
Plenum stops the round and signs in again a minute later.

## 9. Publishing: the data foundation

The model is published to ClickHouse by a person, from the *Publish* page
(`publish.md` has the design). Plenum makes and changes its own tables; the
store's administrator does three things once.

**If you have no ClickHouse yet.** Plenum needs very little of it: one
server, reachable from the Plenum host on its HTTP port, with a database of
the default kind. Install it from ClickHouse's own instructions
(`https://clickhouse.com/docs/install`); a single node is enough, and it
does not have to be on the Plenum host. Give its `default` account a
password, or make an admin account, before it is reachable from another
machine. The model is small (thousands of rows per building). Point data is
not: a building of 4,000 points sampled every minute is about 5.6 million
rows a day, kept for good, so size the server for the buildings you will
stream (§9.1).

**On the store, as an account that may create accounts** (`<password>` is a
new one for Plenum; `<plenum-host>` is where Plenum runs; `<reader>` is
whatever reads the store today):

```sql
CREATE DATABASE IF NOT EXISTS plenum;
CREATE USER IF NOT EXISTS plenum IDENTIFIED WITH sha256_password BY '<password>'
    HOST IP '<plenum-host>';
GRANT ALL ON plenum.* TO plenum;
GRANT SELECT ON plenum.* TO <reader>;
```

The database must use ClickHouse's default (Atomic) engine: a table is
replaced by swapping a new one in, which that engine does in one step.
Plenum's account needs nothing outside its database.

**In Plenum**, as an admin: *Settings › Data foundation* — host, port (the
HTTP port: 8123, or 8443 with *Connect over https*), database, account,
password — then *Test connection*. The password goes to the credential store
(§8.6: the master key must exist) and is never shown again. From the shell:

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum publish store --host <store-host> --username plenum
/opt/plenum/venv/bin/plenum publish test
```

**Publishing.** A building's spatial area first; its own record goes with
it. `publish buildings` sends every building's record at once. Each is a dry
run until it is confirmed:

```bash
/opt/plenum/venv/bin/plenum publish status
/opt/plenum/venv/bin/plenum publish buildings --commit
/opt/plenum/venv/bin/plenum publish spatial "Building 1" --commit
/opt/plenum/venv/bin/plenum publish mechanical "Building 1" --commit
/opt/plenum/venv/bin/plenum publish utilities "Building 1" --commit
/opt/plenum/venv/bin/plenum publish wiki "Building 1" --commit
/opt/plenum/venv/bin/plenum publish changed --commit          # every published area that has changed
```

A building's mechanical area (equipment, HVAC zones, loops and systems, and
`serves`, every chain of what feeds what already walked) is published after
its spatial area. So is its utilities area: every meter that is in the
building or measures it or anything in it, what each measures, and how the
building's total for each utility is formed. Mechanical and utilities do not
wait for each other. Equipment or a meter that is in no building is in no
publish; `publish status` and the page name it. A building's wiki page is
its own area and waits for nothing.

What was published is also kept in Plenum's own database, and every publish
reloads the store's tables from it. So a store that was emptied, restored
from an old backup or moved is put right by publishing anything again, and
nothing needs to be rebuilt by hand. If the store does not answer, nothing
is published and Plenum's side is unchanged.

There is no MCP or agent tool for publishing: a person publishes. An
assistant can read the state (`publish_status`) and say what has changed
since the last publish.

### 9.1 Point data: a building's samples (0.19.0)

The model is published by a person each time. A building's samples are
started once, by a person, and then sent every few minutes by a timer
(`publish.md`, Point data). On the *Publish* page it is the last column,
**Point data**: *Start streaming…* and *Stop streaming…*. From the shell:

```bash
/opt/plenum/venv/bin/plenum publish start "Building 1"            # dry run: what would be published
/opt/plenum/venv/bin/plenum publish start "Building 1" --commit
/opt/plenum/venv/bin/plenum publish points "Building 1" --commit  # a change to its points, later
/opt/plenum/venv/bin/plenum publish stop "Building 1" --commit
```

Starting needs the areas the building's points are on published:
mechanical for points on equipment, utilities for points on meters
(0.31.1: a building with meters and no equipment can be started). It publishes the
building's bound points to `point` and turns the building on; it sends no
samples itself. **The timer does**, so install it before you start a
building, or nothing will flow:

```ini
# /etc/systemd/system/plenum-stream.service   (on the Plenum host)
[Unit]
Description=Plenum: send point data to the data foundation

[Service]
Type=oneshot
User=YOURUSER
EnvironmentFile=/opt/plenum/plenum.env
ExecStart=/opt/plenum/venv/bin/plenum publish stream
```

```ini
# /etc/systemd/system/plenum-stream.timer
[Unit]
Description=Plenum: point data, every five minutes

[Timer]
OnCalendar=*:0/5
AccuracySec=10s
Persistent=false

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now plenum-stream.timer
sudo journalctl -u plenum-stream --since "1 hour ago"
```

`User` and `EnvironmentFile` are the ones `plenum-maintain.service` uses
(§8.4a): the run reads the store's password from the credential store, so it
needs the master key as the web app does. One run works for about four
minutes (`--seconds` changes it) and exits; systemd never starts a second
while one is running, and a run started by hand beside it does nothing.

What to expect:

- **The first runs after a start send what Postgres already holds**, oldest
  first, about 200,000 samples a batch. A building with a month of
  one-minute samples takes several runs. The page shows the newest sample
  in the store moving forward.
- **A run that sends nothing says why.** `plenum publish stream` prints each
  building, and the page shows *not sending* with the store's error.
  Nothing is lost: the samples are in Postgres and the next run sends them.
- **A point bound or changed after the start waits.** The page reads
  *streaming · changed*; *Publish…* in that column (or `plenum publish
  points`) sends it.
- **Checking it**, on the store:

  ```sql
  SELECT count(), min(ts), max(ts) FROM plenum.point_data;
  SELECT p.point_name, count() FROM plenum.point_data d
  JOIN plenum.point p USING (point_id) GROUP BY 1 ORDER BY 2 LIMIT 20;
  ```

**Sampling rules (0.19.1, defaults in 0.19.2).** Plenum ships with a
default for each kind of value: analog points every sample, binary and
multi-state points on change and at least every hour. To keep a group of
points another way, ask the agent ("keep energy sensors every 15 minutes",
"keep binary points every sample"), or in a shell:

```bash
/opt/plenum/venv/bin/plenum sampling list
/opt/plenum/venv/bin/plenum sampling set "Energy Sensor" --every 15            # dry run: how many points, where
/opt/plenum/venv/bin/plenum sampling set "Energy Sensor" --every 15 --commit
/opt/plenum/venv/bin/plenum sampling set "binary points" --commit              # every sample, as before 0.19.2
/opt/plenum/venv/bin/plenum sampling remove "Energy Sensor" --commit
```

A group is a kind of value (`number`, `bool`, `enum`, `string`; "analog
points", "binary points" and "multi-state points" are taken too), `all`
(any point without a rule for its kind) or a Brick point class, which covers every class under
it; the most specific rule decides for a point. Setting a rule sends
nothing: the buildings it touches read *streaming · changed* on the Publish
page, and it applies from the publish of their point data. *Settings ›
Sampling rules* lists what is in force. A rule changes what the store
keeps, never how often a device is read (`publish.md`, What is kept).

**Data quality (0.20.0).** The same timer run puts the samples it just
sent through the checks (`data-quality.md`): `plenum publish stream` sends,
then checks for about a minute (`--quality-seconds`; `--no-quality` sends
only). Nothing more to install. The first time a building is met, Plenum
looks back 30 days (`quality.look_back_days` in `setting`, read when the
building is first checked), six hours at a time since 0.45.3 (a day before),
so the first look takes a few runs: the run's output says "more to check,
the next run goes on" until it has caught up. Nothing in the store is
changed. Since 0.45.3 the virtual points and the checks have only what is
left of the run's whole time, `--total-seconds` (270 by default), so a long
catch-up never makes a run outlast the timer's five minutes and hold up the
next send; keep it under the timer's interval if you change either. From
the shell:

```bash
/opt/plenum/venv/bin/plenum quality list "Building 1"             # findings, by device, the last 7 days
/opt/plenum/venv/bin/plenum quality health "Building 1"           # each device's delivery and data
/opt/plenum/venv/bin/plenum quality check "Building 1" 2026-03-01 2026-04-01           # dry run
/opt/plenum/venv/bin/plenum quality check "Building 1" 2026-03-01 2026-04-01 --commit  # an older range, asked for
```

Deciding what happens to a finding, and the sensitivity rules (0.20.3). Each
is a dry run until `--commit`:

```bash
/opt/plenum/venv/bin/plenum quality list "Building 1" --ids                  # with each finding's id
/opt/plenum/venv/bin/plenum quality decide source <id> --note "work order 1182" --commit
/opt/plenum/venv/bin/plenum quality decide dismiss <id> --again --commit     # and not raised again for the point
/opt/plenum/venv/bin/plenum quality decide open <id> --commit                # take a decision back
/opt/plenum/venv/bin/plenum quality list "Building 1" --outcome all          # decided ones too
/opt/plenum/venv/bin/plenum quality rules                                    # the rules in force, and the defaults
/opt/plenum/venv/bin/plenum quality rule range "Hot Water Supply Temperature Sensor" --high 250 --unit °F --commit
/opt/plenum/venv/bin/plenum quality rule flatline <point id> --off --commit
/opt/plenum/venv/bin/plenum quality rule range "Hot Water Supply Temperature Sensor" --unit °F --remove --commit
```

`exclude` is recorded in Plenum and marks nothing in the store until the
release that writes fills.

Measured on a test host (not on a building): a 25-hour window of 4,000
points at one minute (5.8 million samples) goes through all five checks in
about 2.5 s. The checks are queries the store runs; Plenum holds only what
they find. A failed run is on the *Data quality* page and in the timer's
journal, and the next run goes on from where the last one finished.

**What one node and its disks carry.** Measured on the first building
streamed (3,900 points on 430 devices, every point read each minute, node
and Plenum on one 4-core, 16 GB host):

| | Measured | So |
|---|---|---|
| Samples | 5.6 million a day | |
| Driver | 3% of one core, 320 MB | compute is not the limit at one building |
| Completeness | every point 60 of 60 samples in an hour | the test to rerun when a building is added to a node |
| Postgres | 99 bytes a sample, 560 MB a day | about 50 GB a building for the 90-day window |
| Store | 8.4 bytes a sample, 47 MB a day | about 17 GB a building a year, kept for good |
| Driver restart | 0.85 s a device (§8.9) | about 6 minutes without samples at 430 devices |

How long one poll cycle takes was not measured, so this does not say how
many points a node can read. Add a building to a node, then run the
completeness count below; a point short of its 60 is the node, or the
network, not keeping up. The restart cost grows with every device on the
node and is the first reason to give a large building its own node.

```sql
-- on the Plenum database: how many points got how many samples in the last full hour
with w as (select date_trunc('minute', now() at time zone 'utc') - interval '1 minute' as t)
select n as samples_in_hour, count(*) as points from (
  select p.id, count(d.ts) as n
  from plenum.point p
  join volttron.topics t on t.topic_name = p.topic
  left join volttron.data d on d.topic_id = t.topic_id
       and d.ts >= (select t from w) - interval '60 minutes' and d.ts < (select t from w)
  group by p.id) x
group by n order by n desc;
```

**What Postgres keeps.** `plenum conn maintain` (the daily timer, §8.4a)
now deletes only samples that are in the store: those older than *Settings ›
Data foundation › Keep samples in Plenum (days)*, 90 unless changed. A
sample that was never sent is kept however old it is, so **the Postgres disk
grows for every building that samples and is not streaming**. Before 0.19.0
the timer dropped every day older than 30; if you rely on that, pass
`--keep-days 30` in the unit, which sets the window but not the rule. Where
no data foundation is set up, days are still dropped by age alone.

`point_data` is made by Plenum the first time a building is started. It
needs a ClickHouse that has the `non_replicated_deduplication_window` table
setting; a server without it refuses the start and
says so.

### 9.2 History import: a building's past samples (0.29.0)

A building that streams has its samples from the day it was started. What
another system held before that is brought in once, through a landing
table in the store (`publish.md`, History import). On the *Publish* page it
is **Import history…** in the Point data column. (A sync source's past
data is asked for on the source instead, and copied by itself: 8.10.) From
the shell, after
`set -a; . /opt/plenum/plenum.env; set +a`:

```bash
/opt/plenum/venv/bin/plenum history status "Building 1"           # points with a historian id, months waiting
/opt/plenum/venv/bin/plenum history template > history.csv        # the file's columns, with three example rows
/opt/plenum/venv/bin/plenum history load history.csv              # dry run: reads the file and counts
/opt/plenum/venv/bin/plenum history load history.csv --commit     # to the landing table; nothing in point data yet
/opt/plenum/venv/bin/plenum history copy "Building 1"             # dry run: which months, which points are left out
/opt/plenum/venv/bin/plenum history copy "Building 1" --commit    # into point data, a month at a time
/opt/plenum/venv/bin/plenum history clear "Building 1" --commit   # delete its landing rows, once it looks right
```

A row finds its point by the point's **historian id**, as last published:
a building whose points carry none imports nothing, and `status` says how
many do. `copy --month 2025-03` copies one month; `copy --again` copies
every month that still has rows, for after a historian id was put right.
`plenum history remove <point> --commit` takes a wrongly matched point's
imported samples out again, and `plenum history start <point> 2024-06-01
--commit` takes a point's history only from a date on.

`history_landing` is made by Plenum the first time any of these runs. To
send history from somewhere other than a file, insert into it with any
ClickHouse client: `source_id`, `ts` (UTC), one of `val_num`, `val_bool`,
`val_str`, and `unit` where a number is not in the point's unit. `sender`
and `loaded_at` may be left out. Use an account that may insert into that
table and nothing else, which the store's administrator makes:

```sql
CREATE USER history_sender IDENTIFIED BY '...';
GRANT INSERT ON plenum.history_landing TO history_sender;
```

Until a building's landing rows are cleared the store holds its history
twice: allow the disk for it.

## 10. Diagnostics: is the install keeping up

Nothing to set up. From 0.24.0 `plenum-web` takes the install's own figures
once a minute and keeps them in Postgres; **Diagnostics**, last in an
admin's menu, shows them ([`diagnostics.md`](diagnostics.md), and the Help
button on the page). What it covers and from where:

| Machine | Needs |
|---|---|
| The Plenum host | Nothing |
| Postgres | Nothing: Plenum's own database role reads what is shown |
| Each node | `plenum_node_credentials` 0.24.0 or later and `plenum-node-sync` running (8.9) |
| The data foundation's host | The store set up in Settings (9), and Plenum's store account allowed to read three of the store's system tables: the grant below |

**The store's grant.** Many ClickHouse servers show an account nothing of
the `system` database until it is granted (`select_from_system_db_requires_grant`).
On such a server the page's two store sections stay empty and, from 0.24.1,
say what the store answered. On the store, as an account that may grant
(`plenum` is Plenum's store account, as made in 9):

```sql
GRANT SELECT ON system.asynchronous_metrics, SELECT ON system.disks, SELECT ON system.parts TO plenum
```

From a shell on a machine that reaches the store, that is one command; it
asks for the granting account's password and prints nothing when it works:

```bash
clickhouse-client --host STORE_HOST --user ADMIN_ACCOUNT --password --query "GRANT SELECT ON system.asynchronous_metrics, SELECT ON system.disks, SELECT ON system.parts TO plenum"
```

ClickHouse wants `SELECT ON` once for each table. Nothing is restarted:
Plenum asks again within a minute. The three tables hold the machine's
processor, memory and disks and the sizes of tables; none holds a
building's samples.

From a shell, as the user Plenum runs as:

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum diagnostics            # the figures and the warnings; exits 1 on a warning
/opt/plenum/venv/bin/plenum diagnostics --json     # the whole answer, for a script
/opt/plenum/venv/bin/plenum diagnostics line disk 85        # move a warning line
/opt/plenum/venv/bin/plenum diagnostics line disk default   # and put it back
```

An existing monitoring tool can watch Plenum by running the first line on
a schedule and alerting on its exit code.

**Alerts (0.25.0, `alerts.md`).** Plenum itself sends a warning that has
stood for five minutes, and its end, to a webhook, by email, or both. An
admin sets where on the Diagnostics page, under **Alerts** at the foot,
and clicks **Save and send me a test**. Nothing is sent until that is done. The same
can be set in `plenum.env`, where it wins over the page:

```bash
PLENUM_ALERT_WEBHOOK_URL=https://…           # Plenum posts JSON here
PLENUM_ALERT_EMAIL_TO=ops@example.org,me@example.org
PLENUM_ALERT_SEND_BY=mail-server             # or microsoft365, or webhook (no email)
PLENUM_SMTP_HOST=smtp.example.org
PLENUM_SMTP_PORT=587
PLENUM_SMTP_SECURITY=starttls                # or ssl, or none
PLENUM_SMTP_USER=…
PLENUM_SMTP_PASSWORD=…
PLENUM_SMTP_FROM=plenum@example.org
PLENUM_M365_TENANT=…                         # with microsoft365: alerts.md, Email
PLENUM_M365_CLIENT_ID=…
PLENUM_M365_CLIENT_SECRET=…
PLENUM_M365_SENDER=plenum@example.org
PLENUM_PUBLIC_URL=https://PLENUM-HOST        # the link in each alert
```

```bash
/opt/plenum/venv/bin/plenum diagnostics alerts          # where alerts go, and the last ones
/opt/plenum/venv/bin/plenum diagnostics alerts --test   # send a test to each place
```

The Plenum host must be able to reach the webhook's address, the mail
server, or `login.microsoftonline.com` and `graph.microsoft.com` over
HTTPS. A mail server is often open to some hosts and closed to others:
where this one is closed out, Microsoft 365 or a webhook needs HTTPS only. Set from
the page, the values go to the secrets file of the user that runs
`plenum-web` (`~/.plenum/secrets.env`), so `--test` from a shell finds
them only when run as that user. Plenum cannot send when it is itself
down: watch `https://PLENUM-HOST/api/ping` from outside for that.

- **"No figures have been taken in the last five minutes"**: `plenum-web`
  was just started (wait a minute), or `PLENUM_DIAGNOSTICS=off` is in
  `plenum.env`, or `plenum migrate` has not been run for 0.24.0
  (`journalctl -u plenum-web` is quiet about it by design: a missed minute
  is a gap on a chart, not an error). `plenum diagnostics collect` takes a
  minute's figures by hand and says what went wrong.
- **A node "has not reported"**: its packages are older than 0.24.0, or
  `plenum-node-sync` is not running on it. `journalctl -u plenum-node-sync`
  says "could not report this machine to Plenum" with the reason, once.
- **What is kept**: a figure a minute for 30 days, each job's runs for 90
  days, route times for 30 days, and one row a week per figure for good.
  All of it is a few megabytes. To stop collecting, add
  `PLENUM_DIAGNOSTICS=off` to `plenum.env` and restart `plenum-web`; the
  page then shows what was kept before.

## 11. Backup and restore

Everything built in Plenum is in its Postgres database. `plenum backup`
writes it to one file, checks the file, and records the run for
Diagnostics; `plenum restore` puts a file back ([`backup.md`](backup.md)
has what is and is not in the file, and the limits).

**A backup, by hand:**

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum backup --to /opt/plenum/backups
```

It prints the file it wrote. The folder is made if it is not there. Put it
on another disk than the database's if you can, and copy it off the host.

**Every night.** Name the folder once in `plenum.env`:

```bash
# add this line to /opt/plenum/plenum.env
PLENUM_BACKUP_DIR=/opt/plenum/backups
```

```ini
# /etc/systemd/system/plenum-backup.service
[Unit]
Description=Plenum: back the database up

[Service]
Type=oneshot
User=YOURUSER
EnvironmentFile=/opt/plenum/plenum.env
ExecStart=/opt/plenum/venv/bin/plenum backup --keep 14
```

```ini
# /etc/systemd/system/plenum-backup.timer
[Unit]
Description=Plenum: nightly backup

[Timer]
OnCalendar=*-*-* 01:23:00
Persistent=true

[Install]
WantedBy=timers.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now plenum-backup.timer
sudo systemctl start plenum-backup.service     # one now, to see it work
```

`--keep 14` keeps the newest fourteen files in the folder and deletes
older ones. Diagnostics, under **Jobs**, then shows **Backup**: when it
last ran, how long it took, the file and its size. A backup that fails,
or stops coming, is a warning there, on Home, and in an alert if Alerts
is set up (10).

**Keep three more things, somewhere other than the backups:** the master
key (8.6), `plenum.env`, and the secrets file (`~/.plenum/secrets.env` of
the user that runs `plenum-web`, or `PLENUM_SECRETS_FILE`). The backup
holds none of them on purpose. The data foundation has its own backup
tools; its point data is not in Plenum's backup.

**Restore, on the same host.** Stop what uses the database, look, then
restore:

```bash
sudo systemctl stop plenum-web plenum-stream.timer plenum-maintain.timer plenum-backup.timer
# on each node: sudo systemctl stop volttron
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum restore /opt/plenum/backups/plenum-20270101-012300Z.dump
/opt/plenum/venv/bin/plenum restore /opt/plenum/backups/plenum-20270101-012300Z.dump --replace --commit
/opt/plenum/venv/bin/plenum migrate
sudo systemctl start plenum-web plenum-stream.timer plenum-maintain.timer plenum-backup.timer
# on each node: sudo systemctl start volttron
```

The first `restore` changes nothing: it says when the file was taken and
what the database holds now. `--replace --commit` puts the file in the
database's place. If it cannot finish, the database is left as it was and
the command says so. Then publish each building once (9).

**Restore, on a new host.** Do sections 1 to 3 (Postgres, the role and an
empty database, the package, `plenum.env`), put the master key and the
secrets file back where they were, and then, instead of `plenum migrate`
in section 4:

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum restore /path/to/plenum-20270101-012300Z.dump --commit
/opt/plenum/venv/bin/plenum migrate
/opt/plenum/venv/bin/plenum secrets status      # master key: OK
```

If a node writes to this database with its own Postgres role (8), make
that role before restoring, or the restore stops and names it.

**Before an upgrade,** take one: `plenum backup` is the `pg_dump` the
Upgrading section asks for.

## Upgrading

From 0.46.0, one command, as the user that installed Plenum (the owner of
`/opt/plenum/venv`). Take a backup first (`plenum backup`, section 11):

```bash
set -a; . /opt/plenum/plenum.env; set +a
/opt/plenum/venv/bin/plenum upgrade               # says what it would do; changes nothing
/opt/plenum/venv/bin/plenum upgrade --commit      # does it
```

It finds the latest release on GitHub (or the one named:
`plenum upgrade 0.46.1 --commit`), downloads the Plenum wheel and
`constraints.txt`, checks each file's name, the version inside each wheel
and the sha256 GitHub publishes for it, installs the wheel with the
constraints file and the extras installed now, runs `plenum migrate` with
the new code (which also works Brick out again when a release needs it,
section 4), and restarts `plenum-web`. It prints each step as it ends, and
stops at the first that fails, saying what was done and what was not.
It refuses an older release unless given `--force`.

- **A host that cannot reach GitHub:** download the release's files (the
  wheels and `constraints.txt` under its Assets) on another machine, copy
  them into one folder on the host, and run
  `plenum upgrade --from FOLDER --commit`. A library the new release needs
  that pip cannot fetch can be copied into the same folder as a wheel.
- **Restarts:** it restarts with `sudo -n systemctl restart plenum-web`, so
  it never waits for a password. Where it may not (no sudo without a
  password, no systemd, `--no-restart`), it says so and prints the command
  to run by hand, and exits with 2. Another name for the service:
  `--service NAME` or `PLENUM_WEB_SERVICE`. The scheduled jobs
  (`plenum-stream`, `plenum-maintain`, `plenum-backup`) start the new code
  at their next run by themselves.
- **A node on the same host:** where a node package is installed in
  Plenum's venv (the Distech client, 8.7) or in a node's venv on this host
  (`/home/volttron/venv`, or `--node-venv PATH`), its new wheel is installed
  there too and `plenum-node-sync` is restarted. A venv that belongs to the
  `volttron` user is given as a `sudo -u volttron …` command to run. A
  node on another host is upgraded there, by hand (below), when the
  release's row says the node packages changed.
- **Docker:** the first look is upgraded with
  `docker compose pull && docker compose up -d` in the folder that holds
  `compose.yaml`; `plenum upgrade` in a container says so.

`plenum upgrade` does not do a row's "also do" (publishing again, a node
step): read the row of every release between yours and the new one.
There is no MCP tool for it: an upgrade is an action of the host's
operator, in a shell.

**By hand** (and for any upgrade to 0.46.0, since the command comes with it):

```bash
/opt/plenum/venv/bin/pip install -c /path/to/constraints.txt /path/to/new.whl   # both from the release
set -a; . /opt/plenum/plenum.env; set +a; /opt/plenum/venv/bin/plenum migrate
sudo systemctl restart plenum-web
```

Then reload the page in the browser. An assistant connected over MCP has to
reconnect to see new or changed tools.

When a release's row says the published tables gained columns, send the
areas again once the web app is back: `plenum publish changed` lists what
would be published (a dry run), and `plenum publish changed --commit`
publishes it. Without this the store keeps the old columns until each
building is next published.

Migrations are forward-only and additive; take a backup first anyway
(`plenum backup`, section 11).
`plenum migrate` is safe to run when a release has no migration. You can
upgrade across several releases at once: do every "also do" between your
version and the new one, oldest first.

A fresh install needs none of this table.

| Release | Migration | Also do, and what changes for people |
|---|---|---|
| 0.5.5 | 0016 | Credential store. Run `plenum secrets init` once (§8.6). |
| 0.5.6 | 0017 | Sign-in. After `plenum migrate`, make the first admin (§5a) **before** restarting, or no one can sign in. |
| 0.6.0 | 0018 | Distech REST. For Learn, install the driver's client in Plenum's venv (§8.7). |
| 0.6.1 | 0019 | A removed equipment's points go with it; orphans left by 0.6.0 are deleted. |
| 0.6.2 | 0020 | Device status. Credentials now belong to a data source: existing ones become Distech REST, under Data sources › Distech REST › Credentials. |
| 0.7.0 | none | Modbus. Install `modbus-tk` in Plenum's venv (§8.8). |
| 0.7.3 | 0021 | The units list. Stored units are mapped to it; a spelling it does not know shows as *unmapped* on that device's points. Click it once to say which unit it is (`plenum units --unmapped` lists them). |
| 0.7.4 | 0022 | Modbus templates and the agent's Modbus tools. Install `openpyxl` in Plenum's venv for register lists that are spreadsheets (§8.8). |
| 0.7.5 | 0023 | Bound Modbus points are exported to the node. Install `volttron-lib-modbus-driver` on the node, then export and push (§8.8). |
| 0.7.6 | none | Devices behind routers answer Ping and Learn. For the node to poll them its BACnet proxy needs the static-routes build at `post2` (§8.5), then `vctl restart --tag driver` and `pkill -f "protocol_proxy[.]proxy"`. |
| 0.8.0 | 0024 | Mechanical. Load Brick's published release so the plant classes can be picked (§4: `plenum brick-load --file Brick.ttl`). Equipment made earlier by dropping a controller on a room shows as top-level equipment. |
| 0.8.1 | 0025 | Loops and systems; a space can feed equipment. Needs the published Brick release loaded for 0.8.0. |
| 0.8.2 | none | Screens and help only. |
| 0.8.3 | none | Every new equipment asks for a building; equipment leaves the Spatial tree. Equipment made earlier without a location keeps none until it is set. |
| 0.8.4 | 0026 | Points on equipment and spaces, under Brick names. Names an owner adds survive later `plenum brick-load` runs. |
| 0.8.5 | 0027 | Where an equipment's point physically is. Adding a point on a space moves from Spatial to Mechanical. |
| 0.8.6 | 0028 | Points listed in the Mechanical tree; a point's name, qualifier and unit can be changed. A unit set on a point survives later learns. |
| 0.9.0 | none | The line diagram in Mechanical. |
| 0.9.1 | none | Coloured diagram lines; the name shown is Plenum GDF. The command and the wheel are still `plenum`. |
| 0.9.2 | none | The diagram all in grey, or one loop in its colour. |
| 0.10.0 | 0029 | The diagram is editable: links are drawn on it and a moved box stays put. |
| 0.11.0 | 0030 | Utilities. Meters no longer show in Mechanical. |
| 0.11.1 | 0031 | Historian ID on equipment and meters. |
| 0.11.2 | 0032 | Brick's definition of each class is kept: run `plenum brick-load --file Brick.ttl` once more (§4). A client connected over MCP reads and dry-runs only until an admin allows builds (§6a). The web app's agent reads only files dropped into its panel. |
| 0.11.3 | none | Equipment built from a table in one step; the agent can remove an equipment, a loop or a system. |
| 0.11.4 | 0033 | A table's dry run is kept as a plan, built by its id. |
| 0.11.5 | none | Screens only: exhaust boxes under the fan they feed, a name search on the Equipment tab, a second click to deselect. |
| 0.11.6 | none | Light reads of the mechanical model for agents (`collections`, `find_equipment`, `equipment`); `mechanical` over MCP is capped at 100,000 characters. |
| 0.11.7 | 0034 | What a plant, loop or system groups is stored as `rec:includes` (links already there are restated; nothing is rebuilt). The model is validated against the Brick release that was loaded: load it once more so it is kept (`plenum brick-load --file Brick.ttl`, §4), then `plenum validate-brick`. |
| 0.11.8 | 0035 | Utilities and the two diagrams: a meter measures an equipment, a space, a loop or system, or a custom item; seven more water meter types; duplicate a meter; undo with Ctrl+Z. |
| 0.12.0 | 0036 | HVAC zones, and a redrawn mechanical diagram (one loop at a time). Nothing in the model changes: zones are made afterwards, on the screen (Make zone) or by the agent (`add_zones`). Where boxes were put on a loop's old picture is not carried over. |
| 0.12.1 | 0037 | Approved deviations from Brick, under Completeness › Brick check. Nothing in the model changes. |
| 0.12.2 | none | Fix: an equipment put on a loop whose name other buildings also have goes on its own building's loop. |
| 0.13.0 | 0038 | Access tokens, and MCP over HTTP at `/mcp` (§6c). `plenum serve --transport streamable-http` is gone. Nothing changes for a client connected over SSH. |
| 0.13.1 | 0039 | Hidden buildings, and a building's aliases. Nothing is hidden by the upgrade. |
| 0.13.2 | none | *Fed by / Feeds* leaves Spatial; what feeds a room is in Mechanical. |
| 0.13.3 | 0040 | Several meters may carry one utility account. Nothing already entered changes. |
| 0.14.0 | 0041 | Publishing to the data foundation. The wheel brings the ClickHouse client. Then §9: the store's database and account once, the connection in Settings › Data foundation, the Publish page. |
| 0.14.1 | none | Publishes the mechanical area. Its tables are made at the next publish. |
| 0.14.2 | none | Publishes the utilities area. Its tables are made at the next publish. |
| 0.14.3 | none | A building's total is read from the meter typed as a Building Meter. Every published utilities area reads as *changed*: check **Building totals** in Utilities, then publish it again. |
| 0.14.4 | none | `load_attributes` takes its rows in the call, so an assistant over `/mcp` needs no file in the uploads folder. |
| 0.14.5 | none | A building's own record goes with its spatial publish; **Publish all changed** on the Publish page. |
| 0.14.6 | none | An equipment and a meter take aliases. An alias added in a published area shows the area as changed: publish it again. |
| 0.15.0 | 0042 | A wiki page per building (the Wiki screen), published as a fourth area into a new `wiki` table. The table and the `wiki` rows in `coverage` appear with the next publish of anything. |
| 0.15.1 | none | `routes` on the published `serves` table. Every published mechanical area reads as changed: publish one again and `serves` is rewritten for all. |
| 0.15.2 | none | One column description reworded (`serves.routes`). It reaches the store with the next publish of anything. |
| 0.15.3 | none | Example names only: the examples in help, tool text and placeholders no longer name one owner's buildings. Nothing to do beyond the install and restart. |
| 0.16.0 | none | Nothing in Plenum changes. The two node packages moved into this repository and were renamed: `plenum-node-client` is now `plenum-node-credentials`, `volttron-lib-distech-driver` is now `plenum-node-distech`, and their wheels are on Plenum's release page. Where the old ones are installed, swap them (below). |
| 0.16.1 | 0043 | BACnet units under the names bacpypes3 0.1 gives them: kΩ, MΩ, W/mK and W/m²K resolve again. A point learned in between that shows one of these as unmapped is mapped by learning its device again. The node packages are unchanged but for the version number: nothing to do on a node. |
| 0.16.2 | none | The three model pages are named Spatial, Mechanical and Utilities; the name "Draft" is gone from the screens, the help, the assistant and the MCP server (its title is now `Plenum`; the help topic `draft` is now `spatial`). Nothing to do beyond the install and restart. The node packages are unchanged but for the version number. |
| 0.17.0 | none | The new look: one set of colours, type sizes and shapes on every screen, and the navigation in a bar across the top instead of a column on the left. Nothing changes in what a screen does. Nothing to do beyond the install and restart; a browser that still shows the old look needs a hard refresh. The node packages are unchanged but for the version number. |
| 0.17.1 | none | The app says when the session has ended (on coming back to the tab, with the reason on the sign-in page) and when Plenum cannot be reached (a bar across the top that clears itself). Settings and Publish lose their paragraphs of instructions; Settings gets a Help page. A list of types is alphabetical until something is typed. One new route, `/api/ping`, needs no session: if a proxy in front of Plenum restricts paths, let it through. Nothing else to do beyond the install and restart. |
| 0.17.2 | none | The Settings help page says how to connect an AI client of any make to the MCP server (the same recipe as `connect-an-assistant.md`), so the Help button and the agent can answer it. Nothing to do beyond the install and restart. |
| 0.17.3 | none | Connecting an AI client made simple: a new token is shown as the values a client's form asks for, each with a Copy button; the Access tokens card says why a recent connection was refused; the Settings help is four steps. **One host step, once,** for the Download certificate button (a host with a self-signed certificate, section 5): `sudo install -m 644 /var/lib/caddy/.local/share/caddy/pki/authorities/local/root.crt /opt/plenum/plenum-ca.crt`, add `PLENUM_CA_FILE=/opt/plenum/plenum-ca.crt` to `plenum.env`, restart. Without it everything else works and the button is not shown. |
| 0.17.4 | none | Spatial is the tree and the Brick check: the Completeness tab is now Brick check and shows only that (the completeness counts stay with the agent and the CLI), the Review page and the old step-by-step Onboard page are gone too (a dropped file is read, and its decisions made, in the agent), the hand-added mark and the "drop an export" hints are off the tree, and Show hidden sits under the page title, above the tree. Screens only. |
| 0.17.5 | none | Home: the page a person lands on. One row per building with its model (spatial, mechanical, utilities), its point data (points bound, devices, sampling) and whether it is published; what needs attention, as model and as point data (the completeness counts are here now); an "ask the agent" box; and the steps to start on a new install. The logo goes to it. The assistant and MCP clients get the same answer from the new read-only `overview` tool. Nothing to do beyond the install and restart. The node packages are unchanged but for the version number. |
| 0.17.6 | none | Home leaves hidden buildings out of its table, as Spatial does, with the same Show hidden switch above it. Screens only. The node packages are unchanged but for the version number. |
| 0.17.7 | none | Publish: **Publish all** now sends everything that needs it, areas built and never published included (it lists them first); the building-records button is named **Publish building records**; an area that is built and unpublished reads **needs publishing** in yellow, with a line above the table naming those buildings. Home shows the same. `plenum publish changed --first` is the same in a shell. Also: the Brick check is **Ontology check**, on its own page in the top menu (Spatial is the tree alone; the old addresses go to it); windows side by side have a grip between them to drag (Spatial, Mechanical, Utilities, Wiki, and up and down on Data sources), remembered per page in the browser, double-click to reset; Mechanical's Tree / Diagram choice sits under the title; the agent panel's *allow builds* box is gone (a message that starts with "go" is the go). The node packages are unchanged but for the version number. |
| 0.17.8 | none | Spatial opens faster on a large portfolio: it loads sites and buildings only (floors when a building is opened, a node's facts when it is clicked), and the server no longer asks whether each floor and room is hidden one at a time. Nothing to do beyond the install and restart. The node packages are unchanged but for the version number. |
| 0.17.9 | 0044 | An equipment takes facts: manufacturer, model, serial number, asset tag, installed and commissioned dates, and **Control** (BAS, or None (mechanical) for a device with no controller). They show under **Facts** on an equipment in Mechanical, go in one at a time or as columns of the equipment table with the source they came from, and are published with the mechanical area as rows of `attribute`. Run `plenum migrate` after the install (it adds the standard keys; no data is changed), then restart. Republish a building's mechanical area after facts are added to it. The node packages are unchanged but for the version number. |
| 0.18.0 | 0045 | **A node fetches its own device configs.** `plenum-node-sync`, in the `plenum-node-credentials` wheel, runs on the node and keeps the platform driver's config store the one Plenum wants: bind a point and the node polls it within a minute, with no export, copy or `push.sh` (section 8.9). Settings › Nodes shows each node's **device configs** (current, applying, failed, not syncing) and Home lists a node that failed or stopped asking. On the Plenum host: install, `plenum migrate` (four columns on the node; no data is changed), restart. On each node: install the 0.18.0 `plenum_node_credentials` and `plenum_node_distech` wheels, run `plenum-node-sync --dry-run` and read what it would store and delete, then add and start the `plenum-node-sync` service (8.9). A node left without the service works as before, by `plenum conn export-config`. |
| 0.18.1 | none | Fixes to `plenum-node-sync` found on the first live node. As a service it could not run `vctl` at all (`vctl` writes a log file where it is started, and a unit starts in `/`): it now starts `vctl` in `VOLTTRON_HOME`. A first run that could not list the config store no longer records an empty store and skips the takeover. The BACnet proxy is stopped after every driver restart, as section 8.3 says to. An error from `vctl` is reported by its cause, not by the last line of its traceback. **On each node:** install the 0.18.1 `plenum_node_credentials` wheel and restart `plenum-node-sync`. If a 0.18.0 service ran and failed there, delete `$VOLTTRON_HOME/plenum-sync-state.json` first so the first run is done again. Plenum itself is unchanged but for the version number. |
| 0.18.2 | none | **Points from a table.** `bind_table` (the agent and MCP) binds a whole building's points from one table: a row is device, object (`AV5`), target, Brick class, and optionally a qualifier and the point's historian ID. A device does not have to be learned first: on one that was not, the object is taken as written; on one that was, it is checked. Dry run, then built by plan id; nothing is written while a row has a problem. Help › Mechanical has the table. Nothing to do beyond the install and restart; reconnect an AI client to see the new tools. The node packages are unchanged but for the version number. |
| 0.18.3 | 0046 | **A point of a loop or a system.** A point that is no single equipment's (the duct pressure two exhaust fans hold together, a chilled water loop's differential pressure and its setpoint) is bound to its loop or system: `bind_table`, `bind_points` and a drop in Mechanical take a loop or system as the target, by name or `Building/Name`. Mechanical lists a loop's points in its pane. Brick export writes it as `rec:includes` from 0.18.4 (Brick keeps `isPointOf` for equipment and spaces). A loop taken out takes its points with it. Run `plenum migrate`, then restart; reconnect an AI client to see the new tool text. The node packages are unchanged but for the version number. |
| 0.18.4 | none | Brick export of a loop's or system's point says `rec:includes`, the word Brick 1.5 uses for what a loop groups; 0.18.3 wrote `hasPart`, which Brick 1.5 warns about on a loop. Nothing stored changes. Install and restart; no migration. The node packages are unchanged but for the version number. |
| 0.18.5 | none | **A virtual total gives way to the meters under it.** With no Building Meter typed, a building's total is no longer read from a virtual meter when a meter under it measures the building: a site total over a meter for one building and a meter two others share is not read for any of them. Building totals on Draft · Utilities change for such buildings; a published utilities area shows as it was until published again. Install and restart; no migration. The node packages are unchanged but for the version number. |
| 0.18.6 | 0047 | **A missing flag can be answered, and says which load set it.** New tools `missing_locations` (what is flagged, by load) and `review_missing` (still there: the file was not the whole list; takes the flags off and records who and why, for one load, chosen locations or a place). A removed location no longer counts as unreviewed. `partial=true` on `load_locations` and `quick_load` adds and updates without flagging anything: the way to add one building. A load's dry run now says first, in words, which locations it would mark as no longer listed. Run `plenum migrate`, then restart; reconnect an AI client to see the new tools. The node packages are unchanged but for the version number. |
| 0.18.7 | none | **The Publish page, laid out for many buildings.** One line says whether anything needs publishing; buildings are grouped by site and a site that needs nothing is folded; an area with nothing built shows a dash; the added-together meter totals and the recent publishes are folded until clicked. The screen only: what is published and how is unchanged. Install and restart; no migration. The node packages are unchanged but for the version number. |
| 0.18.8 | none | **The building a screen shows is in its heading; the added-totals warning moved.** On Mechanical and Utilities the building picker is beside the screen's name, heading size. The "Totals that add several meters" list is off the Publish page: Utilities marks those totals, and Publish names a building's in the box you confirm before its Utilities go out. The screens only. Install and restart; no migration. The node packages are unchanged but for the version number. |
| 0.18.9 | none | **A large batch of devices no longer stops a node's sampling; a table goes in without a person.** `plenum-node-sync` stops the platform driver while it stores device configs and starts it after: the driver (`volttron-platform-driver` 2.0.0rc9) builds a whole new poll schedule for each device stored while it runs and keeps the old ones, and forty devices stored that way stopped a node for three minutes (§8.9). New MCP tool `upload_table` puts a device list or a bind table in the uploads folder from its text; it works while builds over MCP are off. `import_devices` no longer counts a device whose address names its router as having none. `bind_table` with `under` finds a room of the building by name. `use_read_multiple` is gone from BACnet device configs and cannot be put in a tuning profile: the driver ignores it. **Also do, on each node, before upgrading Plenum:** install the 0.18.9 `plenum_node_credentials` wheel and `sudo systemctl restart plenum-node-sync`; and for BACnet devices behind routers install the proxy at `plenum-2.0.0rc4.post3` (§8.3, §8.5). Then install Plenum and restart; no migration. Each BACnet device's config changes by the one removed setting, so the node stores every BACnet device once at its next sync, with the driver stopped for about half a second a device. Home's "decisions waiting" now counts only what a source disagrees with an operator's edit about; a mapping draft's open questions about a file are not counted, `proposals` with no scope lists every scope with something pending, and new MCP tool `discard_draft` closes a draft that will not be built (never clear one with `decide reject`: a rejection teaches the alias dictionary). An assistant over MCP reconnects to see `upload_table` and `discard_draft`. |
| 0.18.10 | 0048 | **A Brick release is checked before it is loaded; a point says whether it is sampled; the driver is stopped just after the minute.** The Ontology check page names the Brick in use, and an admin upgrades there: **Check a newer release** takes a `Brick.ttl`, checks the model against it without loading it, and shows what the release changes (new findings and findings gone, approved deviations Brick no longer reports or has reworded, classes the model uses that it deprecates); **Load Brick …** then loads the file that was checked. Also `plenum brick-upgrade` and MCP tools `brick_release` and `brick_upgrade` (§4). On Mechanical, equipment opens to its points in every list (by zone, not on a zone, on no loop), and a loop or system opens to its own; a device's points show their object (AV1, BI3; a Modbus register HR100), in the device pane, the naming dialog and the point's panel; a point's panel says whether it is being sampled, since when there is history, and its last sample. Settings › Nodes is a block a node: nothing runs off the box. `plenum-node-sync` stops the driver at :03, just after the minute's publish, when that saves a sample (§8.9; `PLENUM_SYNC_STOP_AT`). **On each node:** install the 0.18.10 `plenum_node_credentials` wheel and `sudo systemctl restart plenum-node-sync`; no device config changes, so nothing is stored. Then install Plenum, `plenum migrate`, restart. An assistant over MCP reconnects to see the two new tools. |
| 0.18.11 | none | **Mechanical lists equipment by type.** The Equipment tab has a third list, **By type**: each kind of equipment with its count, and under it that kind's equipment in name order, each once. A row opens to its points and takes a dropped point; the find box matches an equipment's name or a type's. The screen only. Install and restart; no migration. The node packages are unchanged but for the version number. |
| 0.18.12 | 0049 | **Modbus reads Schneider MOD10000.** Two data types, `int32m10k` and `int64m10k`: 2 or 4 registers of four decimal digits each (0–9999), high register first; `word_swap` for a device that sends the low register first (Micrologic trip units). Energy totals on Micrologic and older PowerLogic meters use it. The node's driver has no such type: it reads the registers as a plain uint32/uint64, and the `sample` view decodes that (migration 0049, exact numeric), after which the scale applies. A register over 9999 is not MOD10000 and reads as no value. `read_modbus` also shows both MOD10000 readings. Install, `plenum migrate`, restart. The node packages are unchanged but for the version number; the next node sync re-stores any device given a MOD10000 point. |
| 0.19.0 | 0050 | **Point data: a building's samples are sent to the data foundation.** The Publish page has a fifth column, **Point data**, with *Start streaming…* and *Stop streaming…* (§9.1, `publish.md`). Starting publishes the building's bound points to a new table `point` and from then on `plenum publish stream` copies their samples to a new table `point_data`, the stored ones first. A point bound later, or changed in its binding, kind, unit or decoding, is held until a person publishes the building's points; a rename or a move is not. A removed point keeps its row (`removed_at`) and its samples. **Two things to do on the host:** install `plenum-stream.service` and `plenum-stream.timer` (§9.1) before starting a building, or nothing flows; and know that `plenum conn maintain` now keeps 90 days (an admin's setting) instead of 30 and never deletes a sample that was not sent, so Postgres grows for buildings that sample and are not streaming. Install, `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. Publishing anything after the upgrade adds a `points` row per building to `coverage` and an empty `point` table. |
| 0.19.1 | 0051 | **Sampling rules: which of a point's samples are kept in the store.** With no rule nothing changes: every sample is sent, as in 0.19.0. A rule keeps fewer for a group of points (a kind of value, or a Brick class and all under it): one every so many minutes on the clock, or one on change with a heartbeat. Rules are set by asking the agent or an assistant over MCP (`sampling_rules`, `set_sampling_rule`, `remove_sampling_rule`), or with `plenum sampling`; the dry run counts the points and names the buildings. *Settings › Sampling rules* lists them, and a point's panel in Mechanical says how it is kept. A rule applies to a building from the next publish of its point data, and never changes how often a device is read (§9.1, `publish.md`). The store's `point` table gains `heartbeat_s`. §9.1 also has what one node and its disks were measured to carry. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the three tools. The node packages are unchanged but for the version number. |
| 0.19.2 | 0052 | **Sampling defaults by kind of value.** Analog points (numbers) keep every sample, as before. Binary and multi-state points are now kept on change, and at least every hour. Settings › Sampling rules reads **Default** (one line per kind of value, with how often the devices are read) and **Rules** (what an owner added); "the standard rule" is gone from the wording. **A building that is streaming reads *streaming · changed* after the upgrade if it has binary or multi-state points**: nothing is kept differently until its point data is published on the Publish page. To keep every sample of them instead, before publishing: `plenum sampling set "binary points" --commit` and the same for `"multi-state points"`. A rule already set for a kind of value is left as it is. |
| 0.20.0 | 0053 | **Data quality: find and show** (`data-quality.md`). Plenum puts each streaming building's samples through five checks in the data foundation (missing, flatline, out of range, spike, counter fault) and lists what it finds on a new page, **Data quality**, by device, with the point's samples on a graph. Every device with points in the store shows two numbers, delivery and data, over the last 7 days, there and in *Data sources*. **Nothing in the store is changed**, and no finding is acted on: that comes in the next releases. The checks run in the existing `plenum-stream` timer, after the send: nothing to install. On the first run after the upgrade each streaming building is looked at 30 days back, over a few runs. Older ranges only when asked: *Check an older range* on the page, `plenum quality check`, or `check_data_quality` over MCP (also `data_quality`, `device_health`). Plenum's store account needs nothing new: the checks only read `point_data`. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the three tools. The node packages are unchanged but for the version number. |
| 0.20.1 | 0054 | **Data quality, put right by the first building's real samples.** The counter check no longer calls equipment starting up a leap: a leap is one step that stands alone, far above the steps either side and above the meter's own busiest steps. A value too near zero to be a reading (3.5e-44) is an *Out of range* finding that says the point's data type is likely wrong at the source. Three or more devices of one node that went quiet together are listed once, as an **Outage**, not once a device. The page lists **Utility** (meters' points) above **Mechanical**, each with its count, and either alone; also `plenum quality list --area` and `area` on `data_quality`. Findings going on now are listed first, and a list that was cut says how many of how many (`plenum quality list --limit`, 500). Install, `plenum migrate`, restart `plenum-web`. The migration takes away the leaps the old rule found and has each building's 30-day window gone through again with the rules as they are now, over the next few timer runs; findings already there are not added twice. The node packages are unchanged but for the version number. |
| 0.20.2 | 0055 | **Data quality: a value next to zero is a zero, and a point that keeps going bad is one finding.** 0.20.1 called a value such as 3.5e-44 a wrongly typed point. It is not: equipment that is off sends a negative zero or the smallest bits a float has where another device sends 0, and the points are set up correctly. The checks now read a value under 1e-30 either side of zero as 0, so that finding is gone, and a power, flow or pressure sensor flat at such a value is off, not a flatline. The samples in the store are untouched. A point that goes out of range again within 30 minutes is the same finding, and it is going on while the point was bad in the last 30 minutes. Install, `plenum migrate`, restart `plenum-web`. The migration takes away the findings 0.20.1 made of such values and has each building's 30-day window gone through again over the next few timer runs. The node packages are unchanged but for the version number. |
| 0.20.3 | 0056 | **Data quality: decide, sensitivity rules, counter rollover.** An operator now says what happens to a finding, on the **Data quality** page, with `plenum quality decide`, or by asking the agent (`decide_data_quality`): **Fix at the source** (it stays listed while it goes on and closes when the data comes back good), **Exclude**, or **Not a problem** (it leaves the list and device health). Any of them can be taken back. The page lists what still wants a person; a filter lists what was decided. **Exclude is recorded in Plenum only: nothing in the store is marked until the release that writes fills**, which will mark the ranges already excluded. **Sensitivity rules** change one check for a kind of value, a Brick class or one point (`set_data_quality_rule`, `remove_data_quality_rule`, `data_quality_rules`; `plenum quality rule` and `plenum quality rules`), and are listed with the defaults in *Settings*, Data quality rules. A rule is used from the next timer run, on new samples. A counter that rolls over (999.9, then 0) is no longer a counter fault. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the four new tools. The migration takes away the "ran backwards" findings inside each building's 30-day window and has the window gone through again over the next few timer runs; a real step back is found again. Still nothing in the store is changed. The node packages are unchanged but for the version number. |
| 0.20.4 | none | **The page menu is in the order the work goes.** Home, Spatial, Mechanical, Utilities, Wiki, Ontology check, Data sources, Data quality, Publish, Settings: Data sources and Data quality now come before Publish. Nothing else changes. Install and restart `plenum-web`; there is no migration. The node packages are unchanged but for the version number. |
| 0.20.5 | 0057 | **Data quality: fills and exclusions, with undo. The first release that changes samples in the store.** On the **Data quality** page a finding that is over gets **Fill…**: four ways (manual value, hold last good value, straight line, counter spread), each drawn over the graph before one is chosen; Plenum says which it would start with, or that it suggests none. Filled samples are written to `point_data` with `quality` = `estimated`; **Exclude** now blanks the range's values and marks them `excluded`. Either way the measured rows are first copied to a new table, `point_data_measured`, which is never deleted from, and every correction can be undone: **Undo** on the finding, or **History** on the page. Also `plenum quality preview`, `fill`, `undo`, `history`, and by asking the agent (`preview_data_quality_fill`, `fill_data_quality`, `undo_data_quality_correction`, `data_quality_corrections`). Number points only; a finding still going on cannot be filled or excluded. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the four new tools. **Ranges excluded under 0.20.3 or 0.20.4 are marked in the store by the next timer run** (those of findings that are over). The store account needs to delete from and insert into its own database, which the documented `GRANT ALL` gives. Nothing needs publishing again. The node packages are unchanged but for the version number. |
| 0.20.6 | 0058 | **Data quality: custom checks.** Beside the five checks Plenum ships with, an owner can save their own: a name, a group of points and a condition that is true of a bad sample, such as `value = 0 and [Supply Fan Run Status] = on`, optionally with how long it must hold. A saved check runs with the five after every send and what it finds is a finding like any other (**Custom check** in the page's filter): decided, filled, undone, counted in device health. The same condition can be run once over a range without saving anything. Both are done by asking the agent (`look_for_data_quality`, `set_data_quality_check`, `remove_data_quality_check`, `data_quality_checks`) or with `plenum quality look`, `custom` and `checks`; saved checks are listed in *Settings*, Custom data quality checks. A condition is written in Plenum's formula language, which can only do arithmetic and comparisons. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the four new tools. A check is used from the next timer run, on new samples. Nothing in the store changes. The node packages are unchanged but for the version number. |
| 0.21.0 | 0059, 0060 | **Data integration: a new page, values adjusted and converted, and virtual points.** **Data integration** (in the menu after Data sources) is where points are joined to the model; Mechanical now only builds the model and shows points to read, and its Devices side is gone. The page has three tabs. **Bind**: drag a device's points onto equipment, loops or spaces, as Mechanical did. **Points**: every point of the building in one table, with the same class or unit set for several at once. **Virtual points**: a point Plenum works out from other points by a formula, such as `[Meter A: Electric Power Sensor] + [Meter B: Electric Power Sensor]`; the formula is checked as it is typed and can be drawn over the last day before it is saved. A virtual point is worked out in the store after each stream run, on its own step; where an input has no value it has none, and where an input was filled it is marked `estimated`. Its rows have `source` = `calculated`. For a meter marked virtual, Plenum proposes the sum of the meters under it. A bound point's value can be **adjusted** (multiply or divide, then add) and **converted** between units of one measure (°F to °C, W to kW): open the point, **Adjust value…**. After the building's points are published again, the point offers **Correct them…** to rewrite the samples already in the store to the new setting, from a date or from the first; what was first sent is kept in `point_data_measured` and the correction can be undone. Also `plenum points list|set|adjust|history|correct|undo-correction`, `plenum virtual list|check|set|remove|proposals|run`, and by asking the agent. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the new tools. **Nothing needs publishing again for the upgrade itself.** A point whose adjustment, or a virtual point whose formula, step or unit is changed is held until its building's points are published. The stream timer needs no change: `plenum store stream` now also works the virtual points out. The store's `point` table gains a `formula` column at the next publish of any building's points (design version 10). The node packages are unchanged but for the version number. |
| 0.22.0 | none | **Trends: a page for looking at points over time.** **Trends** (in the menu after Data quality) reads the data foundation and changes nothing. On the left are the same lists as the left of Mechanical (Systems and loops, Equipment, Spaces) and a fourth, **Utilities**, for the meters; open a row and tick up to 24 points, of one building or several. On the right, the range (the last 24 hours, 7, 30 or 90 days, or two times; drag across a chart to zoom, **Back** to return) and the **Interval** one value stands for (**Auto**, 1, 5 or 15 minutes, 1 hour, 1 day, or **Samples** for every sample as stored, up to 20,000). **Charts** stacks one chart per unit on one time axis, with on/off points as strips, one cursor across them all, undecided data quality findings shaded, and filled or excluded samples marked. **Table** has one row per time and one column per point, and **Download CSV**. With an interval a value is the mean of the samples in it, with the lowest and highest drawn behind the line; a day is a day in the browser's time zone. There are no saved views: the page's address holds the points and the range. **Open in Trends** is on a point's panel and under a finding's graph on Data quality. Also `plenum trend <point id> …` and the agent tool `point_trend`. No migration: install and restart `plenum-web`; reconnect an AI client to see the new tool. Nothing needs publishing again. The node packages are unchanged but for the version number. |
| 0.22.1 | 0061 | **Templates: one virtual point for every equipment of a kind.** On **Data integration**, the **Virtual points** tab has a **Templates** list above the points. A template has a name, the kind of equipment it is for (kinds under it are taken in; a meter is equipment), the point it makes (class, name, unit, step) and a formula that names points by what they are, such as `[Return Air Temperature Sensor] - [Supply Air Temperature Sensor]`: on each equipment a name is read as a point of that name, else as its one point of that Brick class or of a class under it. Saving a template makes no point. **Apply…** lists the equipment that will get the point, those that have it, and those that cannot with why (no such point, two points fit, the name is taken); untick any, then make the points and publish the building's points. Plenum never applies a template by itself: the template's row says how many more equipment can have it. Each point made is an ordinary virtual point that shows its template. Changing a template changes every point it made, after saying how many; a point of a template is changed by hand only after **Detach**. Removing a template keeps its points as ordinary virtual points unless told to remove them. Also `plenum virtual template list|set|apply|remove`, `plenum virtual detach`, and the agent tools `virtual_templates`, `set_virtual_template`, `apply_virtual_template`, `detach_virtual_point`, `remove_virtual_template`. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the new tools. Nothing needs publishing again for the upgrade. The store is unchanged. The node packages are unchanged but for the version number. |
| 0.22.2 | none | **Virtual points pick up samples that come late.** A virtual point is worked out to what has been sent of its building, so when one input's node is down the point has gaps there (or values from the input's last sample) while the rest goes on. Until now it stayed that way after the node came back and delivered what it had kept. Now the run that sends those samples marks every virtual point that reads them, from the oldest late sample, and the calculation that follows works that stretch out again and replaces it; a virtual point that reads another follows one run later. The same holds for a point that was held and is published again, and for a sample that is slow to arrive. There is no limit on how late: a long stretch is done over several runs. `plenum store stream` adds "samples came late for N virtual points, worked out again there" to a building's line when it happens. Nothing is worked out again when no sample came late. Not covered: a sample older than the newest already sent of its own point is still not sent to the store at all. Install and restart `plenum-web`; `plenum migrate` has nothing to do. Nothing needs publishing again. The store is unchanged. The node packages are unchanged but for the version number. |
| 0.23.0 | none | **Look and feel pass.** The workflows are listed down the left side instead of in a dropdown (the dropdown returns on a narrow window). The agent's panel starts closed until a model is connected; a browser that had it open keeps it open. Panes, page titles, buttons, empty panes and the sign-in page are tidied. Data sources: the device list's toolbar stays in view while scrolling. Trends: **Deselect points**. Web only: install the wheel and restart `plenum-web`; `plenum migrate` has nothing to apply. If the page looks unchanged, reload it once. |
| 0.24.0 | 0062 | **Diagnostics: how the install is keeping up** (`diagnostics.md`). A new page for admins, last in the menu, says how each machine, both stores and the scheduled work are doing, over the last 24 hours and week by week since the upgrade: the version running (and each node's), processor, memory and disks of the Plenum host, each node and the data foundation's host, the size of Postgres and of the point data, how old the newest sample is, when each job last ran and how long it took, and the web app's slowest routes. A figure past its warning line is a warning there, on Home (for admins) and as a number beside **Diagnostics** in the menu; it goes away by itself. The lines are an admin's to move at the foot of the page. Also `plenum diagnostics` (exits 1 when there is a warning) and, for an admin's assistant, the MCP tool `diagnostics`. **Nothing to install on the Plenum host:** `plenum-web` takes the figures itself once a minute; the first are a minute after the restart, and the long-term view begins with this week. Install, `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the tool. **Also do, on each node,** for its machine and version to show: install the 0.24.0 `plenum_node_credentials` wheel in the node's venv and `sudo systemctl restart plenum-node-sync`. Until then the page says the node has not reported, and nothing else about the node changes; no device config changes, so nothing is stored. The Distech package is unchanged but for the version number. The scheduled jobs (`plenum-stream`, `plenum-maintain`) now write a row when they end; their units need no change. The store account needs nothing new unless your ClickHouse makes reading `system` tables a grant (`select_from_system_db_requires_grant`): then the page shows the store's sizes only if `system.parts` is granted, and its machine only with `system.asynchronous_metrics` and `system.disks`. `PLENUM_DIAGNOSTICS=off` in `plenum.env` stops the collecting. |
| 0.24.1 | none | **Diagnostics says why a store section is empty.** When the data foundation will not show Plenum's account its system tables, the Diagnostics page (and `plenum diagnostics`) now gives the store's own answer and the grant that settles it (10), instead of "not known" alone. A chart with too little history to draw says that it is collecting, and since when. New: `CHANGELOG.md`. Install, restart `plenum-web`; no migration. **If the store sections of Diagnostics are empty, run the grant in 10 on the store.** The node packages are unchanged but for the version number. |
| 0.24.2 | none | **The documents, followed on a clean machine.** Nothing changes for a running install. The install line (2) now names the extras, `brick` first: without it `plenum brick-load` failed. A command whose extra is missing says which to install. The README and this runbook warn against `pip install plenum` (that name on PyPI is an unrelated project). New: `AGENTS.md`, for an AI assistant reading the repository. |
| 0.25.0 | 0063 | **Alerts: a Diagnostics warning is sent to you** (`alerts.md`). A warning that has stood for five minutes is sent to a webhook, by email, or both, and once more when it has been gone for five minutes. **Nothing is sent until an admin sets where**: Diagnostics, **Alerts** at the foot of the page, then **Send a test** (10). The Plenum host must be able to reach the webhook's address or the mail server. `plenum diagnostics alerts` lists where alerts go and the last ones. Run `plenum migrate`. |
| 0.25.1 | none | **Virtual points: Belongs to and Add a point are found by typing.** On Data integration, **Virtual points**, the two long lists are now boxes you type in, narrowed by kind (Equipment, Meters, Loops and systems, Spaces); every meter can own a virtual point, marked virtual or not; **Add a point** opens on the owner's own points, with **Whole building** to widen it; the template form lists what its kind of equipment has. Nothing stored changes. Install the wheel and restart `plenum-web`; `plenum migrate` has nothing to apply. The node packages are unchanged. |
| 0.26.0 | 0064 | **Activity: who changed what** (`activity.md`). A new page, above Settings in the menu, lists every change to the model and the setup, newest first, with who made it and how (the web app, the agent, an AI assistant, the command line). Everyone who signs in can read it; changes to users, tokens, credentials and settings, and sign-ins, are shown to admins only. **It begins at this upgrade**: nothing earlier is listed. Kept 400 days. `plenum activity` prints it in a shell; an assistant has a new `activity` tool (reconnect the AI client to see it). `plenum load-attributes` now says what it loaded when some rows match nothing, where it said "refused". Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.27.0 | none | **`plenum backup` and `plenum restore`** (11, `backup.md`). `plenum backup --to FOLDER` writes the whole database to one checked file; `plenum restore FILE` puts one back (a dry run until `--commit`, and `--replace` to land on a database that holds Plenum). Diagnostics shows **Backup** under Jobs, and warns when a backup fails or stops coming. **To do on the host: install `plenum-backup.service` and `plenum-backup.timer` (11)**, or no backup is taken, and keep the master key, `plenum.env` and the secrets file somewhere other than the backups. Needs `pg_dump`, `pg_restore` and `psql` on the Plenum host, of the server's version or newer (they are there when Postgres is on the same host). Install, restart `plenum-web`; no migration. The node packages are unchanged but for the version number. |
| 0.28.0 | none | **`plenum demo`: a sample building for a new install** (`demo.md`). In an empty Plenum, `plenum demo --commit` builds one made-up building (spaces, an air handler and its boxes, a meter, devices and bound points; no values) to look around with. **Nothing changes for an install that holds a model**: the command is refused there. Install, restart `plenum-web`; no migration. The node packages are unchanged but for the version number. |
| 0.28.1 | 0065 | **Home, Data sources and the node list no longer slow down as samples pile up.** A device's newest sample was found by reading every stored sample of its points on each load; it is now read from the index, one entry a point. Same values, seconds faster on an install holding days of samples (Diagnostics, **Pages**, shows the before and after). Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.28.2 | 0066 | **Home and Publish open in well under a second.** Whether each building has changed since it was published is worked out once and kept until the model changes (a count in the database, `model_change`, goes up with every saved change), Postgres no longer compiles Plenum's lists before running them (`jit = off` on Plenum's own connections), and Home reads whether a node is sampling from its newest sample instead of counting a day of them. In `overview`, a node's `samples_24h` is now `sampling`. Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.28.3 | 0067 | **0.28.2's speed-up now holds on a running install.** A token being used, a sign-in, the send recording its run and the virtual points job recording its progress no longer count as changes to the model, so what Home and Publish keep is no longer thrown away within minutes. Diagnostics, System, **Model last changed** says when the model last changed and which table it was. Settings, Nodes shows first and fills in its count of a day's samples afterwards. Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.29.0 | 0068 | **History import: a building's past samples, copied into point data.** On **Publish**, a building whose point data has been started has **Import history…** in its Point data column. Past samples are sent to a landing table Plenum makes in the data foundation (`history_landing`: source id, time, value), by **Send a file…** or `plenum history load`, or by anything that can insert there. **Copy into point data** then copies them a month at a time, each row under the published point that carries its source id as its historian id, marked `source = historian`. A point's history stops at its first sample from Plenum; a number in another unit is converted or the point is left out and named; copying twice adds nothing. Source ids no point claims are listed. `plenum history status`, `load`, `copy`, `clear`, `start` and `remove`, with matching tools for a connected assistant. A model point can now be given a historian id after it is bound (`set_historian_id`). Data quality checks do not yet run over imported history. Run `plenum migrate`, restart `plenum-web`. Needs the data foundation; the node packages are unchanged but for the version number. See runbook 9.2 and `publish.md`, History import. |
| 0.30.0 | 0069 | **Sync sources: a system that already holds samples sends them to Plenum.** A second kind of data source beside devices. An admin adds a source on **Data sources**, under the new **Sync sources** kind, or with `plenum sync add`, and is shown its token once. A sender on that system sends its point list, which shows as groups of points and is bound on Data integration like a device's; from then on it sends each bound point's new samples, with the source's own times (`/api/sync/points`, `/api/sync/wanted`, `/api/sync/samples`). Plenum holds how far each point has been received, so a sender keeps no state. Only bound points take samples, and none older than Postgres keeps. A synced point is `origin = sync` in the store, its samples `source = sync`. `examples/sync-sender/` is a reference sender that reads CSV files. No sender for a particular historian ships yet. Run `plenum migrate`, restart `plenum-web`. A proxy in front of Plenum must allow an 8 MB body on `/api/sync/`. The node packages are unchanged but for the version number. See runbook 8.10 and `data-integration.md`, Sync sources. |
| 0.30.1 | none | **A sync source is shown as one data source, and opens as a tree.** On Data sources a sync source is one row and its **Points** are only the ones in the model; its sites are under **Sites**. On Data integration, Bind, the source is one entry that opens as its sites, their equipment and their points, each Bound or Unbound, read a level at a time (`plenum sync points`, `/api/sync-sources/{code}/tree` and `/points`). **Fixed:** a source that only asked what was wanted or sent samples was not marked as heard, so it read *quiet* between its daily point lists. **New in `contrib/skyspark-pod/`:** `plenumHistory`, a sender that runs inside SkySpark 3.1 (point list, new data, past data to the landing table), as source and as a built pod; optional, and nothing in Plenum depends on it. No migration: install the wheel and restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.2 | 0070 | **A sync source can be for one project, and is asked for its point list from Plenum.** **Set…** on a source (Data sources, Sync sources; `plenum sync set CODE --project NAME`) says which one project at the source system it is for: a sender tells Plenum which project it runs in (`X-Plenum-Sync-Scope`), and one in any other is refused (409) with the reason shown on the source. **Learn** (`plenum sync learn CODE`) asks for the point list again; the sender sees the ask at its next call (`send_points` in `/api/sync/wanted`) and the row shows the day and time the list was last learned. The SkySpark sender in `contrib/skyspark-pod` does both: install its new pod. Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.3 | none | **Meters on Bind.** Data integration, Bind lists the building's meters beside equipment, loops and spaces, so a point (utility interval data from a sync source, a meter's own points) can be dragged onto a meter; **All / Equipment / Meters / Loops and systems / Spaces** above the list show one kind or all. Web only: install the wheel, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.4 | none | **Bind shows what is selected.** On Data integration, Bind, a selected row opens to its bound points on the left, and the middle shows the details of the selected meter, equipment, loop or space (a meter's ID, account, Historian ID, what it measures), to read. Web only: install the wheel, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.5 | 0071 | **Steam meters come with Plenum.** Steam Meter and Building Steam Meter are in the list of meter types (Utilities, Add meter), as additions to Brick like the water meters of 0.11.8. A Steam Meter an owner added by hand is the same type and is kept. Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.6 | none | **Historian ID no longer names a product.** The Help for Historian ID (Mechanical, Utilities) and the tip on the field say "the system that holds its history today" with no product given as the example. Wording only. Install and restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.7 | 0072 | **A point bound to a sync source's point takes that point's past data.** Binding fills the point's Historian ID with the id the source lists it under, which is what History import matches a landing row by; one a person set is never replaced. The migration does the same for sync points bound earlier that have none. Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.8 | none | **A point's panel shows its Historian ID and its data source.** The panel gains a Historian ID line that can be edited, names the data source under Read from, and calls a sync source's point *synced* instead of judging it by a poll interval. No migration. Install, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.30.9 | 0073 | **The placeholder source kind is removed.** Data sources no longer lists the fourth polled kind, which never had a driver. `plenum migrate` stops with a message if a device of that kind was typed in; remove it with `plenum conn remove` and run it again. |
| 0.31.0 | 0074 | **MQTT sources: Plenum listens to a broker.** A third kind of data source beside devices and sync sources: a broker that devices and systems already publish to. An admin adds one on **Data sources**, under the new **MQTT** kind, or with `plenum mqtt add`: the broker, TLS or not, a login from the credential store, the topics, and a layout that says how its messages are read (LoRaWAN uplink, JSON with several values, one value per topic, or custom). Devices and values list themselves as they are heard and are bound on Data integration, where the source opens as a tree; only a bound value keeps its samples, stamped with the message's own time where it has one. `plenum mqtt check CODE` tries a source and writes nothing. Plenum never publishes. **Also do, to use it:** install the wheel with the `mqtt` extra (`pip install "plenum-0.31.0-py3-none-any.whl[mqtt]"`) and add the `plenum-mqtt` service (section 8.11). An install that adds no MQTT source needs neither. Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.31.1 | none | **Plenum listens to its MQTT sources by itself.** The web app starts the listener when it starts, and the MQTT library is part of the install: adding an MQTT source needs no extra and no service. One listener listens at a time for a database, so a `plenum-mqtt` service made for 0.31.0 is removed at the upgrade (`sudo systemctl disable --now plenum-mqtt`) or restarted (`sudo systemctl restart plenum-mqtt`): left running, it is still the 0.31.0 code, which does not take turns, and it and the web app throw each other off the broker; `PLENUM_MQTT=off` in `plenum.env` keeps the web app from listening. A broker that closes the connection before answering is now said as that, with the usual cause (its host does not allow Plenum's address), where 0.31.0 said *Unspecified error*. Install the three wheels (the new wheel brings the library with it, so the host needs its package index or the library's wheel beside it, unless 0.31.0 was installed with the `mqtt` extra), restart `plenum-web`. No migration. Also in this release: a building whose points are all on meters can start its point data once its utilities area is published (it was held for a mechanical area it had nothing to publish in), and Trends says on the page why a ticked point shows nothing. |
| 0.32.0 | 0075 | **Plenum's own MQTT broker.** For a site whose devices publish over MQTT and that has no broker: on Data sources, MQTT, the new **Broker** tool switches on a standard Mosquitto that Plenum starts, sets up and stops. An admin gives each device a login with the topics it may publish to (the password is shown once), and adds the MQTT source that listens to it. The screen shows who is connected. Also `plenum broker ...` and six tools. Nothing changes for an install that does not switch it on. **To use it:** install the `mosquitto` package on the Plenum host and stop the system's own copy (section 8.12). Run `plenum migrate`, restart `plenum-web`. The node packages are unchanged but for the version number. |
| 0.32.1 | none | **An MQTT source reads a list of records.** A JSON layout now reads a list in a message, one record a value (`{"id": "sat", "value": 12.5}`), each with its own time where it has one, so one message can carry many readings. Nothing is set for it. A source whose messages already held such lists may list new values; they stay unbound until someone binds them. Install, restart `plenum-web`. No migration. The node packages are unchanged but for the version number. |
| 0.32.2 | none | **The Data quality page is laid out for cleaning.** The page has three tabs. **Clean** lists what was found as sentences; picking one shows the measured trend with the flagged stretch marked, the ways to clean it with the suggested one chosen, and the same trend after cleaning, then one **Commit this fix**. **Rules** holds what counts as a problem, with a form to add or change a rule; these left Settings, which now points there. **History** lists every correction with its Undo. What is stored, the command line and the tools an AI client uses are unchanged, apart from one added filter (`cleaned`). Install, restart `plenum-web`. No migration. The node packages are unchanged but for the version number. |
| 0.33.0 | 0076 | **Automatic cleaning, and critical points.** The Rules tab of Data quality gains two sections. **Critical points** says which points are handled with care, by the kind of point and what it is on; Plenum comes with a list (meters, plant water temperature and flow, plant power, air handler supply air temperature and static pressure) that an operator changes. What is found on a critical point is listed first. **What Plenum cleans without asking** lets Plenum apply its own suggested fix to small problems that are over, on points that are not critical, have a class and have had steady data for a while. It is **off until an operator turns it on**, with a tick for each kind of problem and every limit adjustable, and it says what the next check would clean before it is saved. What it cleans is listed under **Cleaned by Plenum**, shown in History and Activity as "Plenum, by rule", and has the same Undo. Install, `plenum migrate`, restart `plenum-web`. Nothing changes in how data is cleaned until the switch is turned on. An AI client must reconnect to see the four new tools (`data_quality_critical`, `set_data_quality_critical`, `data_quality_auto`, `set_data_quality_auto`). New shell commands: `plenum quality critical`, `plenum quality auto`. The node packages are unchanged but for the version number. |
| 0.33.1 | none | **Automatic cleaning counts on a large building.** On a building with a few thousand points the Rules tab said "What it would clean was not counted" with an error from the data foundation, and a run of automatic cleaning would have stopped the same way: Plenum named every point of the building in one question to the store. It now asks a few hundred at a time. Install, restart `plenum-web`. No migration. The node packages are unchanged but for the version number. |
| 0.34.0 | 0077 | **Haystack sources: Plenum reads a server's stored history.** A fourth kind of data source: a server that already keeps history and answers the open Haystack protocol, such as a building controller with a Haystack service installed. An admin adds one on **Data sources**, under the new **Haystack** kind, or with `plenum haystack add`: the address of its Haystack service and a login from the credential store. **Test** signs in and reads a little; **Learn** lists its points with one read; points are bound on Data integration, where the source opens as a tree. Only a bound point is read: its stored history since the last read, one point and at most one day a request, one request at a time, with a pause that grows when the server answers slowly. No live values are subscribed to and nothing is ever written to the server. Give Plenum a user of its own there that may only read (section 8.14). Nothing is installed or started: `plenum-web` reads by itself. Run `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the four new tools. No new dependency. The node packages are unchanged but for the version number. |
| 0.34.1 | 0078 | **Data quality: fill a whole outage in one go.** On the **Data quality** page an outage, and a line with several points, has **Fill every point with Plenum's suggestion**: Plenum counts first (how many points, by which ways, what is left for you and why), a second press fills them, critical points and points with no suggestion are left, and one **Undo** takes all of it back (a notice above the list, the outage under Cleaned, or one line in History). The count under **What Plenum cleans without asking** now speaks in outages and events first, points second. Also `plenum quality fill-all` and `plenum quality undo ID --batch`, and for an AI client `fill_data_quality_suggested` and `batch` on `undo_data_quality_correction`. Run `plenum migrate`, restart `plenum-web`; reconnect an AI client to see the new tool. The node packages are unchanged but for the version number. |
| 0.34.2 | none | **A Haystack source keeps the server's structure.** With nothing set, Learn now reads where each point is from the server: the site, building and floor it is tagged with, or the folders a controller keeps it in. On Data integration the source opens folder by folder (site, building, floor, equipment, points) where 0.34.0 showed a server with buildings and floors as one long list. A sender to a sync source may say the same with `group_path`. **Also:** on the Data quality page the button that fills a whole outage now says what it does (**Estimate the missing data for all N points**), with a sentence under it, and the count has a tick, **Include the critical points**, off each time, for an outage that is mostly critical points (`--include-critical` in a shell, `include_critical` on the tool; reconnect an AI client to see it). Install, restart `plenum-web`, then press **Learn** on each Haystack source once. No migration. A source whose points carry building or floor tags gets new groups at that Learn: points bound from it under 0.34.0 are listed as missing and must be bound again from the new groups (a source grouped by folders is not affected). The node packages are unchanged but for the version number. |
| 0.35.0 | 0079 | **Three more ways to clean, and rules written as a formula.** On the Data quality page a finding can be filled by **Typical day** (what the point usually reads at that time of the week, from the last four weeks), **From a similar point** (worked out from another point of the same equipment that moves with it) or **From a file** (a time and a value on each line). Plenum uses them only when a person picks them; automatic cleaning and the fill of a whole outage are unchanged. On the Rules tab, **Write a formula** makes a custom check on the page: checked as it is typed, tried on the last 31 days, then saved. A formula can name `hour`, `weekday` and `average(minutes)`; one that names the hour or the day carries a time zone. Install, `plenum migrate`, restart `plenum-web`. Migration 0079 adds two columns to `quality_correction` and one to `quality_check`; nothing already stored changes. Reconnect an AI client to see the new parameters. The node packages are unchanged but for the version number. |
| 0.36.0 | 0080 | **ASHRAE Standard 223, beside Brick.** The 223 ontology ships inside Plenum and is loaded by `plenum migrate` (no separate step). Each Brick class has the 223 class it is written as; a feeds link on Mechanical can say what flows along it (223's mediums); `plenum s223 export` writes the model in 223 and `plenum export-brick --s223` in both standards; the Ontology check page checks a building against 223's rules and keeps what is against the standard apart from what is not recorded yet (inlets, outlets and connections are not held yet and are never made up). Published: `relationship.medium`, `serves.medium` from recorded mediums, `class.s223_class_id`. Install, `plenum migrate`, restart `plenum-web`. **To run the 223 check**, install the wheel with the `s223` extra (`pip install "plenum-0.36.0-py3-none-any.whl[s223]"`); the host needs its package index for that library. Without it everything but the check works. Migration 0080 adds six tables and the `medium` column of `relationship`; nothing already stored changes. Publish a building again to fill the new columns. Reconnect an AI client to see the new tools. Read `docs/ashrae-223.md`. The node packages are unchanged but for the version number. |
| 0.37.0 | 0081 | **Data quality: rules that learn what is usual.** On the Rules tab, **Learn what is usual** makes a rule that takes what is usual from each point's own history, for a kind of point or one point: readings far from what the point has read in the last two weeks, readings that are wrong for the time of the week (from the last four weeks), or a point that moved to a new level and stayed for two days. Each has three levels and is tried on the last 31 days before it is saved. None is on until someone adds one, and they only add findings to the list: nothing is cleaned because of them. A point is left alone until it has days of history. `set_data_quality_check` and `look_for_data_quality` take `method` and `level`; `plenum quality custom` and `look` take `--learn` and `--level`. Install, `plenum migrate`, restart `plenum-web`. Migration 0081 adds two columns to `quality_check`; nothing already stored changes. Also in this release: the 223 export writes a feeds link from a part inside a unit to equipment outside it on the unit, as 223 requires, so the 223 check stops reporting those links as against the standard; run the 223 check again after upgrading. Reconnect an AI client to see the new parameters. The node packages are unchanged but for the version number. |
| 0.38.0 | 0082 | **The agent works with other AI providers.** Settings, **Model connection**, **Provider** lists Anthropic, AWS Bedrock, Google Gemini, Mistral, OpenAI and xAI Grok by name, and **Other or local** for any other server that answers the chat-completions API, a model on your own machine included (you give its address, and a key only when it asks for one). Plenum has more tools than some of these accept in one request: past **Tools sent at once** (128 when blank) the agent is sent the tools that read and finds the rest as it needs them; a change still waits for the go. **Test connection** says what the provider answered in plain words. No migration. Install, `plenum migrate`, restart `plenum-web`; nothing new is downloaded (the library used was already installed as a part of another). An existing model connection is not touched, and the first two providers work as before. New settings for the environment: `PLENUM_LLM_API_KEY`, `PLENUM_LLM_MAX_TOOLS`, and five more values of `PLENUM_LLM_PROVIDER`. Tested against a stand-in built from the providers' published API, not yet against each provider's own service. Read the Help button on Settings. The node packages are unchanged but for the version number. Also in this release: a data quality rule that learns what is usual no longer flags a very steady point for a move nobody would look at, and can be told the least difference that matters (`least`, `--least`, and a box on the form); migration 0082 adds one column to `quality_check`, so run `plenum migrate` before the restart. |
| 0.38.1 | — | **Data quality: every building at once.** With **Building** set to **All buildings**, the Data quality page lists every building whose samples are checked with how much is waiting in it, the worst first (critical points marked), each a click into that building; the building list says the same number after each name. The same list is `GET /api/quality/buildings`, the MCP tool `data_quality_buildings` and `plenum quality buildings`. No migration. Install the wheel and restart the web service; the node packages changed in version number only. |
| 0.39.0 | 0083 | **A project's ASHRAE 223 model is read in.** On **Ontology check**, **223 files read in**: choose a building and pick the project's 223 file. It is read first: Plenum says what is new, what it matched (equipment and spaces by name, points by BACnet device and object, so bound points keep their history), how many connection points, connections and junctions it holds, how many feeds links follow from them, and whether the file passes 223's rules. **Read it in** keeps it; **Take out** removes an import as one piece. Mechanical shows an equipment's **Inlets and outlets**. Return ducts and pipes are held as connections and make no feeds link. What Plenum has no table for is kept as said and written back (`plenum s223 export --as-read`). A sample comes with Plenum: `plenum s223 import "Demo Building" --sample` on the `plenum demo` building. New commands `plenum s223 import`, `imports`, `remove-import`, `connections`; new tools `s223_import`, `s223_imports`, `s223_import_remove`, `s223_connections`. Install the wheel **with the `s223` extra** (`plenum-0.39.0-py3-none-any.whl[s223]`; the extra was missing from the 0.37.0 to 0.38.1 packages by mistake, so the 223 check could not be installed with those), `plenum migrate`, restart `plenum-web`. Migration 0083 adds tables; nothing stored changes. After reading a file in, run the 223 check and publish the building again. Reconnect an AI client to see the new tools. Read `docs/ashrae-223.md`. The node packages are unchanged but for the version number. |
| 0.40.0 | none | **The sample building has values.** `plenum demo values --commit` writes made-up values for the sample building's thirty points (a week back, one a minute, then up to now on each later run), with five kinds of fault planted for Data quality to find; `plenum demo` now also says what each of its points is. The web app shows **Simulated values** at the top of every page while they are there, and `status` reports `simulated_values`. With Docker, `docker compose --profile analytics up` does it by itself. **Nothing to do on an install with real buildings:** the command refuses anywhere but the sample building. Install, restart `plenum-web`; no migration. The node packages are unchanged but for the version number. |
| 0.40.1 | none | **A sync source keeps its own arrangement inside a site.** A listed point may say where its equipment is inside its group (`equip_path`); the site then opens to floors, rooms and equipment as the source arranges them. Groups are not renamed, so nothing bound moves. The side menu's group titles read as headings. No migration. Install, restart `plenum-web`. To see the arrangement from a source that uses the pod in `contrib/skyspark-pod`, install the 0.40.1 pod there and send the point list again. The node packages are unchanged but for the version number. |
| 0.40.2 | 0084 | **History in a unit spelled another way is copied.** "ACH" and its longer spellings mean `/h` (air changes per hour), and percent and percent relative humidity count as one measure, so a copy of history no longer leaves such points out. Install, `plenum migrate`, restart `plenum-web`. Migration 0084 adds unit spellings; a spelling you mapped yourself is kept. Copy the months again for points that were left out. The node packages are unchanged but for the version number. |
| 0.40.3 | none | **Correcting stored samples and working out virtual points open the store.** Both stopped with `module 'plenum.ops.core' has no attribute 'open_store'`: correcting a point's earlier samples after its adjustment changed (the page, `plenum points correct`, `plenum points undo-correction`, the assistant's tools), and the run that works virtual points out after each stream. No migration. Install, restart `plenum-web`. A correction that failed changed nothing and can be run again; virtual points are worked out from where they stopped on the next run. The node packages are unchanged but for the version number. |
| 0.41.0 | 0085 | **Bring in past data: ask a sync source for its history, in Plenum.** On Data sources, Sync sources, **Past data** on a source: pick a site and how far back. Plenum holds the request, the source's sender picks it up at its next call and sends a month at a time, newest first, to the landing table, and Plenum copies each month to the points as it comes in (`plenum sync past CODE`, tools `past_data`, `bring_in_past_data`, `cancel_past_data`, `retry_past_data`). Only points that claim one of the source's ids by their historian id are asked for; a later ask sends only what is new. **Fixed:** a dry run of `plenum history copy` counts what the copy would add, also with `--again`. Install, `plenum migrate`, restart `plenum-web`. **The sender has to be updated too**: a sender from before 0.41.0 keeps sending new data and never picks a request up. The one in `contrib/skyspark-pod` is rebuilt: copy the new pod to the source's server and restart it there. The sender needs its settings for the store (it writes past data there itself). `PLENUM_PAST_DATA=off` keeps the web app from copying (`plenum sync past CODE --work` then does). The node packages are unchanged but for the version number. See `data-integration.md`, Bring in past data. |
| 0.41.1 | none | **A point's state names reach the store.** The published `point` table has a new column, `states`: for a multi-state point the number in `val_num` to its name as JSON (`{"1": "Occupied", "2": "Unoccupied"}`), for an on/off point `{"false": "Off", "true": "On"}`, null when Plenum does not know them. Learn of a controller read over REST now reads state text (Learn of a BACnet device already did). Install the Plenum wheel and the controller node wheel **in Plenum's environment too** (Learn runs there, section 8.7), restart, then **Learn again** each device whose points should get names and publish the building's point data. **Also fixed:** on a host not kept in UTC, a history copy ran past a point's first sample of its own by the host's offset. If your host is not in UTC and you copied history, copy again the month each building began streaming (`plenum history copy BUILDING --month YYYY-MM --again`, dry run first): the copy now takes the overlapping copied samples out. |
| 0.42.0 | none | **A point says what it is, not only its name.** The Ontology check page has a new panel, **Classes too general for their names** (`plenum too-general`, MCP `too_general`): valve points left on their box or air handler instead of on a valve part, and points whose device name and class disagree. Points can be moved to another owner or to a new part of their equipment, keeping id, binding and history (`move_points`, `plenum edit move-point`). **Also:** the virtual point form tells meters that share a name apart (building and meter ID in pickers; a formula naming a shared owner is refused with the choices), shows a meter's tree, and defaults a sync-source input's step to its sample spacing. Install the Plenum wheel and restart; node wheels unchanged. After moving points, publish the building. Reconnect an AI client to see the three new tools (`too_general`, `move_points`, `virtual_meter`). |
| 0.42.1 | none | **Start streaming all.** The Publish page starts every building whose point data is not streaming in one confirm (`plenum publish start --all`). **Fixes from a second campus.** Mechanical refuses a meter and points to Utilities; making zones keeps the medium on the box links; the Brick export reads "ft²"; a blank room name falls back to the room number (`name_fallback`); the ASHRAE 170 space type is asked only of healthcare rooms; an import onto a system says the diagram draws loops; `mech loops` names buildings; systems fold on Mechanical; the too-general check no longer flags heat meters' "heat flow". Install the Plenum wheel and restart; node wheels unchanged but for the version. Reconnect an AI client to see the updated tool descriptions. |
| 0.43.0 | none | **Campus loops.** A building's loop is joined to a campus loop across the equipment both share (a heat exchanger, or entry pumps): **Connect to a supplying loop…** on Mechanical, MCP `connect_loops`, `plenum mech connect-loops`. Which loop supplies which is worked out. With one building showing, equipment in other buildings is greyed and not walked past. A loop on the site is published once with no building; `loop` has supplied-by columns. Install the Plenum wheel and restart; node wheels unchanged but for the version. Publish the mechanical area of the buildings on a campus loop again. Reconnect an AI client to see the new tool. |
| 0.43.1 | none | **Fix: point data stuck behind a silent point.** A building with one point that has no samples (a meter that reports nothing) was never sent past the oldest sample in Postgres; its other points stopped reaching the store. Now each run goes straight to the earliest waiting sample, and buildings that were stuck catch up within a few runs. Building codes and entity classes are labelled where they show. Install the Plenum wheel and restart; node wheels unchanged but for the version. |
| 0.44.0 | none | **Which sensor a setpoint is for.** A new link between two points, sensor held to setpoint (ASHRAE 223 `hasSetpoint`): the Ontology check has a new section, **Setpoints and their sensors**, listing setpoints whose owner has more than one sensor of their quantity, with one button to link the pairs the names agree on; the store's `point` table gains `setpoint_for_id` and `setpoint_for_name` on setpoint rows at the next publish of point data; the 223 export writes `s223:hasSetpoint`; MCP `setpoints_to_link`, `link_setpoints`, `unlink_setpoint`; CLI `plenum setpoints`. Also (was 0.43.2, never released alone): **the Ontology check page reads the same way top to bottom.** Five sections (with the new one), each a heading, one line on what it checks, its release box, its button and its results: **Brick**, **Point class vs. name** (was "Classes too general for their names"), **ASHRAE 223** and **Read in a 223 file** (was "223 files read in"). Every check button says **Check** / **Check again**; both release boxes have the same **Check a newer release** button and the same version line; table headers are in sentence case. The 223 columns are **Fails the standard** and **Missing info** (were "Against the standard" and "Not recorded yet"; `plenum s223 check` says the same), and 223 findings read without the standard's backticks, with "It" for the thing listed under them. Also: a tree `root` name that several locations share (a "Level 02" in every building) is refused with each match and its building; ask again as "Level 02 (Building)" or by id. Nothing else changes. Install the wheel and restart `plenum-web`; there is no migration. The node packages are unchanged but for the version number. |
| 0.44.1 | none | **Fix: the Setpoints and their sensors check listed plain pairs.** A sensor counts as a candidate for a setpoint only if it fits best (same quantity, most class words in common), so a VAV box's zone temperature setpoints are no longer asked about because the box also has a discharge air sensor. Links already made are unchanged. Install the Plenum wheel and restart `plenum-web`; no migration; node wheels unchanged but for the version. |
| 0.44.2 | none | **Home shows synced points apart from sampled ones.** A new Synced column counts the points a sync or Haystack source sends, judged by when the source was last in touch, not by the age of its newest sample (which carries the source's own time). Devices and Sampling cover only devices Plenum reads itself; a sync source's sites are no longer counted as devices, and a source out of touch is its own line under Needs attention instead of a failing device. `overview` gains `synced`, `sync_sources`, `synced_at`, `syncing`. Install the Plenum wheel and restart `plenum-web`; no migration; node wheels unchanged but for the version. |
| 0.45.0 | 0086, 0087 | **Steps:** install with the release's `constraints.txt`, `plenum migrate`, restart `plenum-web`, then `plenum publish changed` (a dry run that lists the mechanical and utilities areas to send again for the new columns) and `plenum publish changed --commit`; reconnect AI clients. Point data needs no publishing again. **From feedback from a second campus modelling.** Where a list mixes buildings, each equipment name has its building in front (its code, else its name); the stored name is unchanged (`display_name`, `building_code`). **Add a fact…** on Mechanical defines a design fact of the site's own, listed with **Remove…** (MCP `site_facts`, `remove_attribute_def`; `plenum edit facts`, `plenum edit undefine`). A fact that is an http(s) address is a link. `plenum mech classes` and the type picker name the nearest classes when none matches. A loop diagram puts producers and supplying joints on the source side. Which way water goes between two joined loops can be stated (supplied by, supplies, both ways), stored only when stated (migration 0086), and published in `loop.supply_stated`, `loop.supply_both_ways`. **Equipment out of service** (migration 0087): `set_service`, `plenum mech service`, **Service** on Mechanical; its points are not read nor sent to the store from that day, data quality and Home leave them out, and `equipment`, `meter` and `point` gain the status and day. `points` takes `compact=true` (id, name, class and unit only); its "no unit" filter lists only number points. **New: `constraints.txt`**, attached to the release, holds the library versions tested; install with it: `pip install -c constraints.txt plenum-0.45.0-py3-none-any.whl` (section 2). `anthropic` is capped below 3, `brickschema` below 0.10, `pyshifty` below 0.8. `compose.yaml` runs Postgres 17.12 and ClickHouse 26.8.69.10. Node wheels unchanged but for the version. |
| 0.45.1 | none | **One virtual point's formula no longer stops every virtual point, or the checks.** A formula is kept written with its points' full names, which could be longer than the 500 characters the calculation then allowed; the first such formula ended every run of the virtual points, and `plenum publish stream` then skipped the data quality checks. A virtual point's limit is now its 12 points (a bound of 10,000 characters, checked on the formula as kept); a point that cannot be worked out shows *stopped* with the reason and the others go on; the checks run even when the virtual points fail. Install the Plenum wheel and restart `plenum-web`; no migration; nothing needs publishing again. Points that were stuck are worked out by the next stream runs. Node wheels unchanged but for the version. |
| 0.45.2 | 0088, 0089 | **Steps:** install the Plenum wheel with the release's `constraints.txt`, `plenum migrate`, restart `plenum-web`, reconnect AI clients. Nothing needs publishing again for the upgrade. **A virtual point can leave a step empty when an input has no reading** (`virtual_point.missing`, `carry` or `gap`; migration 0088): every existing point and template keeps `carry`, so no value changes. A new point under Energy Sensor or Usage Sensor starts on `gap`. To switch existing usage totals: `plenum virtual missing gap` (a dry run listing them; a building narrows it), then `--commit`, then `plenum publish changed` and `plenum publish changed --commit`; each switched point is worked out again over its whole history. Template points are switched on their template (`plenum virtual template set --template NAME --missing gap --commit`). MCP: `missing` on `set_virtual_point`, `check_virtual_point`, `set_virtual_template`; new `set_virtual_missing`. A history copy now has the virtual points reading it work the copied months out again. **The data quality checks read the model once a run**, not once a building. **`plenum publish stream` runs the virtual points and the checks when one building's send failed** (not when nothing was sent). **Diagnostics**: the store's freshness counts only points Plenum reads itself (devices, MQTT), with a Sync sources block for the rest; only nodes that read devices are listed and counted. Node wheels unchanged but for the version. |
| 0.45.3 | none | **Steps:** install the Plenum wheel with the release's `constraints.txt`, restart `plenum-web`, reconnect AI clients. No migration; nothing needs publishing again. **Data integration:** **Bind** and **Unbind** buttons above the middle of the Bind tab (dragging still works); **Remove** on a bound point is now **Unbind**, and the Points table has **Unbind** on each row. **Point class vs. name** and **Setpoints and their sensors** moved from the Ontology check (which keeps a count and a link) to **Needs attention** on the Points tab; setpoints are linked a row at a time, ticked, or every suggested one, and the links made are listed with **Unlink**. A zone's temperature setpoint is never offered a discharge or supply air temperature sensor, and the one zone air temperature sensor of its owner, or of the spaces it feeds, is the suggestion; links already made are unchanged. MCP: new `setpoint_links`; `setpoints_to_link` and `link_setpoints` answer in short form unless `detail=true`. CLI: `plenum setpoints links`. **The data quality checks no longer hold up the send:** findings are written together, a building behind is checked six hours at a time with each piece kept, the run's time is kept inside a building, and `plenum publish stream` gives the virtual points and the checks only what the send leaves of `--total-seconds` (270; keep it under the timer's interval). The timer unit needs no change. A run that ended on its time shows as *worked, more to do* on Diagnostics. Node wheels unchanged but for the version. |
| 0.45.4 | 0090 | **Steps:** install the Plenum wheel with the release's `constraints.txt`, `plenum migrate`, then load Brick once more so each class's quantity is kept: `plenum brick-load --file <the Brick.ttl you loaded before>` (§4), or `plenum brick-load` if you use the packaged copy. Restart `plenum-web`, reconnect AI clients. Nothing needs publishing again. Without the Brick load everything works; only the unit suggested from the same quantity waits for it. **Data integration, Needs attention** is one list of plain sentences for the building chosen, each with its fix and the suggestion chosen, and an **Undo**: **Wrong type** (was Point class vs. name), **Setpoint not matched** (was Setpoints and their sensors; the page says match and unmatch), and **No unit**, new on the list, with a unit suggested only from units the model already carries. Alike lines are one line with **Match all N like this** and the like. **Leave it** keeps a wrong-type line off the list (migration 0090, `point_check_left`). **Points that rightly have no unit:** **It has none** on a line (`set_points` `no_unit`, `plenum points set ID… --has-no-unit --commit`) takes it off the list and out of the No unit count for good; it is not published and holds nothing. Counts by the Brick ontology (occupancy count, cycle counts) are never asked; migration 0090 marks them; an owner's class can be added with `no_unit` (MCP `add_point_class`). A heating or cooling request is not in Brick: answer **It has none** on its points, or add its class saying it has none. MCP: new `needs_attention`; `no_unit` on `set_point`, `set_points`, `add_point_class`. CLI: `plenum points attention`. The Ontology check's two lines read "N points may be the wrong type" and "N setpoints are not matched to a sensor". Node wheels unchanged but for the version. |
| 0.46.0 | none | **Steps (by hand, the last time):** install the Plenum wheel with the release's `constraints.txt`, `plenum migrate` (no new migration, but it works Brick out again from the copy kept in the database: the quantities 0.45.4 asked a `brick-load --file` for, with no file; it says "Brick worked out again"), restart `plenum-web`, reconnect AI clients (two new tools; `brick_load` takes `packaged`). Nothing needs publishing again. Where a node package is installed on this host, its 0.46.0 wheel can wait: the node packages are unchanged but for the version number. **`plenum upgrade`**: from here, an upgrade is `plenum upgrade` (a dry run) and `plenum upgrade --commit` (Upgrading, above): download, check, install with the constraints file, migrate, restart; `--from FOLDER` for a host without GitHub. **Brick with no file:** `plenum brick-load` with no `--file` works out again from the Brick already loaded (§4); `--packaged` loads the packaged copy in its place (what no `--file` did before). **Fix:** `plenum virtual missing gap` no longer skips a point whose inputs' owner has two spaces in its name; names in `[..]` match whatever their spaces. **Checks that learn:** "Unusual for this point" compares an hour with the same time of day (the hour either side) of the two weeks before, so a daily routine is not flagged; "at least N" is counted from the nearest edge of the usual range, not its middle: a check with N set finds less. **Ask**, a new page for every signed-in user, answers questions from the data foundation with an agent that only reads: it uses the model connection the agent panel uses, and the store set under Settings, Data foundation. Its queries run in the store's read-only mode with a time limit of 30 seconds, at most 1,000 rows returned and 100 million read; `PLENUM_ASK_MAX_SECONDS`, `PLENUM_ASK_MAX_ROWS` and `PLENUM_ASK_MAX_ROWS_TO_READ` in `plenum.env` move them (`docs/ask.md`). Nothing to grant the store's account: it reads the store's own `system.tables` and `system.columns` for its database, and if the account may not, Plenum's own list of tables is used. New MCP tools `list_store_tables` and `query_store`; new commands `plenum store-tables` and `plenum store-query`. Each question and query is kept in Activity (area Ask). The agent panel's conversations are now tied to the person and dropped after an hour without use. **Docker first look:** `docker compose up` now starts the data foundation and the made-up values by itself; `docker compose up postgres plenum` starts without it. The node packages are unchanged but for the version number. |
| 0.46.1 | none | **Steps:** `plenum upgrade 0.46.1` (a dry run), then `plenum upgrade 0.46.1 --commit`; or by hand: install the Plenum wheel with the release's `constraints.txt`, restart `plenum-web`. No migration; nothing needs publishing again. The node packages are unchanged but for the version number. **Point check**, a new page under Point data below Trends, is the list that was Needs attention above Data integration's Points table (wrong type, setpoint not matched, no unit), with the same buttons. **Ontology check** is named **Model check**, and no longer shows the two point counts. Old links open the new pages. An AI client sees the same tools; their descriptions name Point check. |
| 0.47.0 | none | **Steps:** where `plenum upgrade` of 0.46.0 or 0.46.1 stops with a `PermissionError` on a node's venv, install this one by hand: the Plenum wheel with the release's `constraints.txt`, restart `plenum-web`. Otherwise `plenum upgrade 0.47.0`, then `--commit`. **On each node, do this one:** install the 0.47.0 `plenum_node_credentials` wheel in the node's venv and `sudo systemctl restart plenum-node-sync`. Before it, each time a node took new device settings it stopped the driver's BACnet proxy just after starting the driver, and the driver never starts a proxy again: sometimes every BACnet device went quiet until the next restart. The Distech package is unchanged but for the version number. No migration; nothing needs publishing again. **Alerts** are set up in three steps, and email can go through **Microsoft 365** as well as a mail server (`alerts.md`); an install that sends already goes on as it is. **New warnings:** a group of devices that goes quiet while its building still sends, and a device that does not come back after its node takes new settings; a device long dead does not warn by itself. `plenum upgrade` no longer stops at a node's venv it may not read: it gives the commands for that venv instead. |
| 0.48.0 | none | `plenum upgrade 0.48.0`, then `--commit`. No migration; nothing needs publishing again. The node packages are unchanged but for the version number. **New: a light address for an assistant, `/mcp/lite`** (on the host, `plenum serve --lite`): three tools that find and call all the others, for a client that sends its whole tool list to its model or takes no more than 128 tools; the same token, roles, dry runs and switch for builds. `/mcp` is as it was, and a reverse proxy that passes `/mcp` passes it. **For an assistant connected over MCP:** tools that take something away are marked destructive, so a client that asks before those will now ask (remove, clear, unbind, cancel, undo, and `set_wiki`); `learned_points` and `sync_points` return 200 rows a call and `past_data` ten requests without their months, each with `total` and `truncated` (`offset`, `limit`, `find`; `months=true`): a script that read the whole list in one call passes a `limit` or reads on. A request made over MCP (Bring in past data, Learn on a sync source) is recorded under the token's user instead of "agent". Diagnostics, Pages, times MCP tool calls. The store Plenum publishes to is called the **data foundation** in the app and the docs (wording only). See `connect-an-assistant.md`. |
| 0.48.1 | none | `plenum upgrade 0.48.1`, then `--commit`. No migration. The node packages are unchanged but for the version number. **Then publish:** every streaming building with devices reads *streaming · changed* once; **Publish all** on the Publish page, or `plenum publish changed` (a dry run) and `plenum publish changed --commit`. Until then readers see what they saw, and the new tables are empty. Samples keep flowing before and after; no point is held. **New in the data foundation:** `device` (the devices of a building, with their addresses) and `device_serves` (what each controls, down to the rooms), and `device_id` / `device_name` on `point`. Device addresses are readable by every account that can read the data foundation; no login is. See `publish.md`, Devices. |
| 0.48.2 | 0091 | **Diagnostics says whether VOLTTRON is keeping up on each node, and staying up.** A new section, **VOLTTRON nodes**: the share of each node's polls on time over the last hour, the polls its driver skipped, its processes, and restarts and stalls in 24 hours, with warnings (`diagnostics.md`). Install, `plenum migrate`, restart `plenum-web`; the share appears after about ten minutes. **Also do, on each node:** install the 0.48.2 `plenum_node_credentials` wheel and `sudo systemctl restart plenum-node-sync`. Until then the page counts readings only. No device config changes, so nothing is stored and the driver is not restarted. `plenum-node-sync` reads the log file VOLTTRON was started with (`-l`, as in §8.4a) for the skipped polls; if yours logs elsewhere, set `PLENUM_SYNC_VOLTTRON_LOG` in its unit. The Distech package is unchanged but for the version number. |
| 0.49.0 | 0092 | **Standard design facts for equipment.** Install, `plenum migrate`, restart `plenum-web`, reconnect AI clients. Nothing needs publishing again until design facts are filled in; then publish the building's model as usual. Each type of equipment has its design facts under **Design** in its Facts (a chiller's Design cooling capacity, a pump's Design flow and head, a fan's Design airflow and Motor power; [`design-facts.md`](design-facts.md) lists all of them with their keys and units). A value is in the fact's unit, or in another of the same kind given with it (`plenum edit set TARGET KEY VALUE --unit kW`, `set_attribute` `unit`); a unit of another kind is refused. A design schedule loads as an equipment table, and a header may end with its unit in brackets, `Design airflow (L/s)`. They are published in `attribute` and written by the ASHRAE 223 export as properties with a quantity kind and aspects. **If the site had defined a fact with one of the standard keys** (say `design_airflow`), it becomes the standard one: its label, unit and values are kept. New units `ftH₂O`, `mH₂O`, `kW/ton`; `MBH` and `bhp` are read as units unless the site mapped them already, and a design fact that is a power reads `ton` and `tons` as tons of refrigeration. Migration 0092 adds `attribute_def.quantity_kind`, `aspects`, `not_for`. Node wheels unchanged but for the version. |
| 0.49.1 | 0093, 0094 | **A point says whether it is a running total, a meter whether it measures generation, and a loop which site it is on.** `plenum upgrade 0.49.1`, then `--commit` (or install, `plenum migrate`, restart `plenum-web`), and reconnect AI clients. The node packages are unchanged but for the version number. **Then publish each building once more:** its points, its utilities area if it has meters, and its mechanical area if it has loops or systems each read *changed*. **Publish all** on the Publish page, or `plenum publish changed` (a dry run) and `plenum publish changed --commit`. The first publish adds the columns: `totalized` on `point`, `is_generation` on `meter`, and `site_id`, `site_code` and `site_name` on `loop`. A building not yet published again has `totalized` and the site empty, and `is_generation` false. Samples keep flowing before and after; no point is held. **Then look at the energy and usage points a sync source sends** (`origin` is `sync` in the `point` table). Until 0.49.1 Data quality took them for running totals; now they are undecided, published as empty and not checked as counters, until someone says. Points Plenum works out are the same. Tick **Totalized** on the ones that are running totals, and click **Not a running total** on the ones that are not (Data integration, the point's panel), or several at once with `plenum points set <point id> … --totalized --commit` (or `--not-totalized`), and publish the building's points again. Do this before letting Plenum clean such a point on its own: a running total is filled by its known total, any other point by a straight line. Points read from a device need nothing: an energy or usage point is a running total by default, as before. Untick one that sends amounts per interval. See `publish.md`, the `point` table. **Then tick Generation on the meters that measure what the site produces**, such as solar (Utilities, the meter's panel, or `plenum mech generation METER yes`), and publish their buildings' utilities area again. No building total changes. Migration 0093 adds `point.totalized`; 0094 adds `equipment.generation`. |
| 0.49.2 | none | **Icons in the side panel.** `plenum upgrade 0.49.2`, then `--commit` (or install the Plenum wheel with the release's `constraints.txt` and restart `plenum-web`). No migration; nothing needs publishing again. The node packages are unchanged but for the version number. Reload the page in the browser to see the icons. |

**Swapping the node packages at 0.16.0.** The old and the new Distech
package hold the same files, so take the old one out first. On the Plenum
host, if the Distech client was installed there (8.7):

```bash
/opt/plenum/venv/bin/pip uninstall -y volttron-lib-distech-driver
/opt/plenum/venv/bin/pip install --no-deps plenum_node_distech-0.16.0-py3-none-any.whl
sudo systemctl restart plenum-web
```

On each node, as the `volttron` user in the node's venv:

```bash
pip uninstall -y volttron-lib-distech-driver plenum-node-client
pip install plenum_node_credentials-0.16.0-py3-none-any.whl
pip install --no-deps plenum_node_distech-0.16.0-py3-none-any.whl
vctl restart --tag driver
```

Nothing in a device's config changes: `driver_type: distech` and
`secret://plenum/<name>` read as before.
