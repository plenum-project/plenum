# A first look in one command: `docker compose up`

For someone who wants to see Plenum before installing anything. One command
starts Plenum, its database, its data foundation (ClickHouse) and a sample building with
made-up values on your own computer. It needs
[Docker](https://docs.docker.com/get-started/get-docker/) and nothing else:
no Python, no Postgres, no Node.

**To use the agent and Ask you need a model API key.** The agent panel
and the Ask page are run by a language model, and Plenum ships none: bring
a key from any provider Plenum supports (or a model you run yourself) and
paste it in Settings, **Model connection**, once you are signed in, or put
it in a `.env` file before you start ([below](#the-agent-in-the-web-app)).
Everything else works without one.

**This is not how Plenum is run for real.** It listens on your computer
only, over plain http, with nothing backed up. A host that gathers a
building's data is installed as [`deploy.md`](deploy.md) and
[`runbook.md`](runbook.md) say.

## Start it

```bash
git clone https://github.com/plenum-project/plenum
cd plenum
docker compose up
```

Without git: save
[`compose.yaml`](https://raw.githubusercontent.com/plenum-project/plenum/main/compose.yaml)
into an empty folder and run `docker compose up` there.

The first start downloads three images and takes a minute or two. It ends by
printing this:

```
================================================================
  Plenum is ready:  http://localhost:8420

    username   admin
    password   (24 characters, made up on your computer)

  This password was made up for this install and is shown once,
  here. Change it under Settings > Users. If you lose it:
    docker compose exec plenum plenum user password admin
================================================================
```

Open <http://localhost:8420> and sign in. No password ships with Plenum:
this one is made up on your computer at the first start, and it is printed
that one time.

What you see is the sample building `plenum demo` builds
([`demo.md`](demo.md)): a campus, a building, two levels and nine rooms, an
air handler and its four boxes, a meter, five devices and thirty bound
points. Nothing is polled, so its values are made up, and about a minute
after the start they are in the data foundation ([below](#the-data-foundation-and-the-made-up-values)).

## Then give it an assistant

Plenum is built to be worked with an AI assistant, and clicking through the
pages alone does not show what it is for. There are two ways, and you can
use both.

### The agent in the web app

It needs a model, and a key for it that you bring. No key ships in the
image.

**On the page.** Signed in as `admin`, open **Settings**, **Model
connection**. Choose the provider, type the model's name as the provider
spells it, paste your key, **Save**, then **Test connection**. Click
**Show agent** at the top of any page and ask: "What is in Demo Building,
and what is missing?" The same connection runs the Ask page.

**Or before you start.** Put the same settings in a file named `.env`
beside `compose.yaml`, then `docker compose up`:

```bash
PLENUM_LLM_PROVIDER=<provider>       # anthropic, bedrock, gemini, mistral, openai, xai or compatible
PLENUM_LLM_MODEL=<the model's name>
PLENUM_LLM_API_KEY=<your key>        # anthropic: ANTHROPIC_API_KEY
# for bedrock: AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_REGION
# PLENUM_LLM_BASE_URL=<your gateway>  # only for a gateway of your own, or for compatible
```

**A model on your own computer.** Choose **Other or local**
(`compatible`) and give the address of the program that runs the model.
From inside the container your computer is `host.docker.internal`, not
`localhost`: for a program listening on port 11434, the Base URL is
`http://host.docker.internal:11434/v1`. No key is needed when the program
asks for none. Use a model that can use tools, set its context to 32,000
tokens or more, and put 20 to 40 in **Tools sent at once**.

Settings then shows those fields as **set by the server**. The Help button
on Settings explains each field. Your key stays on your computer, in the
`.env` file or in Plenum's own folder, and what the agent reads of the
sample building is sent to the model's provider.

### The assistant you already use

Any assistant that speaks MCP can work in this Plenum, with no key in
Plenum at all.

**One that connects to an address.** In Plenum, Settings, **Access
tokens**: name a token and **Create token**. Copy the three values it shows
into your client's form for adding an MCP server
([`connect-an-assistant.md`](connect-an-assistant.md) goes through it). The
address is `http://localhost:8420/mcp`. A few clients accept only an
`https` address; for those, use the next way.

**One that starts a program.** Give its form for adding an MCP server:

| Field | Value |
|---|---|
| Command | `docker` |
| Arguments, in order | `exec` · `-i` · `plenum` · `plenum` · `serve` |

No token is needed: the program runs inside the container, as the person
who started it.

Either way, ask it "Using Plenum, what is in Demo Building, and what is
missing?" A connected assistant reads and shows what it would build, and
changes nothing, until you turn on Settings, MCP, **Allow builds over
MCP**. Keep your assistant's own approval prompt on.

### Ask: questions answered from the store

**Ask**, in the menu, is a second agent with one job: it answers questions
from the data foundation, and it can only read. Click a sample question
("What does AHU-1 serve?", "Show AHU-1's supply air temperature by hour
over the last day.") or type your own. Under each answer it shows the
query it ran, the rows as a table and, when they are numbers over time or
by name, a chart. It uses the same model connection as the agent, so it
too needs your key. [`ask.md`](ask.md) says how it is kept to reading.

## The data foundation and the made-up values

Publish, Trends, Data quality and Ask need a data foundation (ClickHouse), and
`docker compose up` starts one (from 0.46.0; before, it took
`--profile analytics`, which still works and now changes nothing). A
ClickHouse runs beside Plenum and, if no store is set yet, Settings,
**Data foundation** is filled in for you. It then gives the sample
building values, publishes it and keeps its samples going to the store.
About a minute after the start the output says so:

```
Simulated values: the sample building has a week of made-up values and a new
one every minute. Open Trends and Data quality. Nothing in them is measured.
```

- **Trends:** pick AHU-1's temperatures, or a box's airflow, over 7 days.
- **Data quality:** choose Demo Building. Five kinds of fault are planted
  in the values on purpose: missing data, a stuck value, a spike, a
  reading out of range and a device that stopped. Open one, pick a way to
  clean it, see the result drawn before anything is written, commit, and
  undo it on the History tab.
- **Publish:** every area is published and the point data is streaming.
- **Ask:** "Which zones ran warmest yesterday?"

The values are simulated, and Plenum says so at the top of every page
(**Simulated values**). No device is read. [`demo.md`](demo.md) says how
they are made. To have the store without them:
`PLENUM_TRY_VALUES=no docker compose up`.

**A lighter start, without the store.** On a small computer, or to see the
model pages only: `docker compose up postgres plenum`. Trends, Data
quality and Ask then say there is no store.

## Stop, start again, start over

| To | Run, in the folder with `compose.yaml` |
|---|---|
| Stop it and keep everything | `Ctrl-C`, or `docker compose stop` |
| Start it again | `docker compose up` (no new password is printed; yours still works) |
| Run it in the background | `docker compose up -d`, then `docker compose logs plenum` to read the sign-in |
| Take a newer release | `docker compose pull`, then `docker compose up` |
| Throw it all away | `docker compose down -v` |
| Have the data foundation and no made-up values | `PLENUM_TRY_VALUES=no docker compose up` |
| Start without the data foundation | `docker compose up postgres plenum` |
| Use another port | `PLENUM_TRY_PORT=8421 docker compose up` |
| Use one release, not the newest | `PLENUM_VERSION=0.35.0 docker compose up` (0.35.0 is the first with an image) |
| Run a Plenum command | `docker compose exec plenum plenum status` |
| Build the image from the clone | `docker compose up --build` |

Everything is kept in three Docker volumes: the database, Plenum's own
folder (the key that stored passwords are encrypted with, anything typed on
Settings, uploads, backups) and the data foundation. `down -v` deletes
them, and the next `docker compose up` is a first start again, with a new
password.

Postgres and ClickHouse are fixed releases in `compose.yaml` (from 0.45.0;
before, ClickHouse was the newest of the day). A store made by a newer
ClickHouse may not start on the older one: if `docker compose logs
clickhouse` says so, remove its volume alone (`docker compose down`, then
`docker volume rm plenum_plenum-store`) and start again. Only made-up values and what was published are in it; publish again
from Plenum.

To try your own files with no sample building in the way, throw it all
away and start an empty Plenum: `PLENUM_TRY_SAMPLE=no docker compose up`.
The sample goes only into an empty Plenum and is never mixed into a model
([`demo.md`](demo.md)).

## What is in it, and what is not

| | |
|---|---|
| Plenum | The release, with the web app built in, the `brick` and `xlsx` extras, and Postgres's client tools for Settings, Backup |
| Postgres 17 | 17.12, in its own container. No port is opened on your computer |
| ClickHouse | 26.8, a long-term support release, in its own container; left out by `docker compose up postgres plenum`. No port is opened on your computer |
| Where it listens | `127.0.0.1:8420`: this computer only |
| Passwords | The admin's is made up at the first start. The database's and the store's are fixed in `compose.yaml`, and only the containers can reach either |

Not in it: https, live data (a VOLTTRON node polls devices; runbook
section 8), Plenum's own MQTT broker (the image has no Mosquitto), and a
schedule for backups. To move from a first look to a real install, start
at [`deploy.md`](deploy.md); a model built here can be carried over with
`plenum backup` and `plenum restore` ([`backup.md`](backup.md)).

## If something goes wrong

| What you see | What to do |
|---|---|
| `Cannot connect to the Docker daemon` | Docker is installed and not running. Open the Docker app (on a Mac, `open -a Docker`), wait until it says the engine is running, then `docker compose up` again. |
| `port is already allocated` | Something else uses 8420. `PLENUM_TRY_PORT=8421 docker compose up`, and open that port. |
| The sign-in was printed and has scrolled away | `docker compose logs plenum` shows it again. |
| The password is lost | `docker compose exec plenum plenum user password admin` asks for a new one (12 characters or more). |
| "Plenum could not reach its database" | `docker compose logs postgres` says why. Most often the disk is full. |
| The agent panel or Ask says it has no model | Settings, Model connection, then **Test connection**. A field marked **set by the server** comes from `.env`: change it there and run `docker compose up` again. |
| Ask, Trends or Data quality say there is no store | It was started without one (`docker compose up postgres plenum`). `docker compose up` starts it. |
