# Diagnostics

Decided 2026-12-07 with the owner, built in 0.24.0. A page that says how
the install is doing: each machine, the two stores, and the work Plenum
does on a schedule. It is there to answer one question before it becomes a
problem: **is Plenum keeping up as buildings are added?**

Where a line below is the author's call and not the owner's, it says so.

## Why

The worry it answers is growth. An install starts with one building and
ends with a campus, and nobody can say beforehand which part gets slow
first: the disk under Postgres, a job that works through every point, a
page that lists a whole building, a node with too many devices.

Two ways to find out were considered.

- **A load test**: make a pretend campus of the size expected, put it
  through a test install and see what breaks. Not chosen. It answers for
  made-up data on one host, once.
- **Measure the real install, all the time.** Chosen. Buildings are added
  one at a time, so each step is small and a trend shows long before
  anything breaks. And every owner who installs Plenum gets the same early
  warning for their own site, without anyone running a test for them.

Rewriting parts of Plenum in a faster language was also raised and set
aside. The heavy work is done by Postgres and the data foundation, not by
Plenum's own code, and the nodes are VOLTTRON, which is Python either way.
If this page ever shows a job whose time is spent in Plenum's own
arithmetic, that one piece can be rewritten then, with a measurement to
justify it.

## What it is, and what it is not

Diagnostics is a page for looking. It changes nothing and has no settings
of its own beyond the warning lines.

It is not a monitoring product. From 0.25.0 a warning that stands is sent
to a webhook or by email ([`alerts.md`](alerts.md)); that is all it sends. An
owner who already runs monitoring (Prometheus, Zabbix, a cloud's own) keeps
using it for the machines; this page adds what such a tool cannot know,
which is Plenum's own work. `plenum diagnostics` exits 1 when there is a
warning, so such a tool can watch Plenum through it.

## The page

Menu: **Diagnostics**, last, after Settings. Admins only: the page names
hosts, versions and disks. A user of another role does not have it in the
menu, and the server refuses its routes (`/api/diagnostics`, reading
included).

Sections, top to bottom. Each has its figures on the left and one chart on
the right, with its warning line drawn across.

**System** also says when the model last changed and which table the
change was to (0.28.3): Home and Publish keep what they worked out until
then, so a time that is always minutes old on a quiet install names a
table that is written all the time.

**System.** Plenum's version, the host's name and operating system,
Postgres's version, the data foundation, the database migration the
install is on. The version is the first thing on the page, in full: before
0.24.0 it was only in small print at the foot of Home, where the owner did
not find it (it is still there, for everyone who is not an admin). Each
node shows the version of the Plenum packages installed on it, and a node
on another version than the host is marked: a release that changes the
node packages is the one upgrade step that is easy to miss.

**Machines.** One group per machine, the Plenum host first:

| Machine | What is shown | How it is read |
|---|---|---|
| The Plenum host | Processor in use, memory in use, each disk | `plenum-web` reads its own host (`plenum/machine.py`) |
| Each node (a VOLTTRON node that reads devices; since 0.45.2 not a sync, MQTT or Haystack source, which has no machine of its own) | The same, and when it last reported | `plenum-node-sync` sends it to Plenum once a minute, with the node's token |
| The data foundation's host | Processor, memory, each of the store's disks | From the store's own system tables, with Plenum's store account |
| Postgres, when it is on another host | Not its machine: see below | — |

Memory in use is what programs cannot have back: the page cache does not
count. A disk is a file system that can be written to; read-only mounts
and boot partitions are left out.

**VOLTTRON nodes** (0.48.2). One group per node that polls devices. The
owner asked for it: Plenum depends on VOLTTRON, and until then saw only what
follows when it is in trouble (a device gone quiet, a building behind). A
node falling a little further behind each week showed nowhere.

*Polls.* The share of the node's polls on time over the last hour, with the
rounds of readings due and come, and the polls the driver skipped.

- **Due** is worked out from the poll intervals of the devices the node
  holds a config for. A device silent for an hour (three intervals, when
  that is longer) is not counted: that is Device health's to show, and one
  dead controller would otherwise read as VOLTTRON running late for good.
- **Come** is counted from the samples in Postgres, a whole minute at a
  time, two minutes behind now. A round is all of a device's points with
  one time. The minute is cut at half past, since the driver publishes on
  the minute.
- **Skipped** is the driver's own word. When it is running late its poll
  scheduler lets polls go to catch up, and writes one log line for each.
  `plenum-node-sync` counts those lines and sends the number each minute.
  It is needed because of what the driver does next: it goes on publishing
  a device's **last values, with the current time**, until they are three
  poll intervals old. So readings can come on time with no poll behind
  them. (Seen with `volttron-platform-driver` 2.0.0rc9: a device stopped
  answering, and its readings went on for two more rounds.)
- A skipped poll can also be a reading that did not come, so the larger of
  the two is taken as late, never the sum.

*Processes.* The platform, each agent it runs, and the protocol proxy the
driver starts, with how long each has run; restarts and stalls in 24 hours;
the versions of VOLTTRON and its driver; and the last five events. The node
reads its processes from `/proc` and Plenum compares: another process under
the same name is a restart. An agent that restarts with the platform, or a
proxy with the driver, is part of that one restart. The restart
`plenum-node-sync` makes to store new settings is marked as Plenum's. A
**stall** is the driver running for ten minutes or more with nothing from
any device for five (three intervals, when longer).

Looking adds nothing to VOLTTRON's load: no message goes over its bus, so
the figures still come when the bus is what is stuck. The price is that the
count of skipped polls goes by the wording of a log line. The page says so
when the node's driver is a version Plenum has not been checked against
(`CHECKED_DRIVERS` in `ops/node_watch.py`; the words are `SKIPPED` in the
node package's `volttron_watch.py`), and says why when the log cannot be read.

**Stores.**

- Postgres: the database's size, the size of the samples it holds and how
  old the oldest is, connections in use of the most allowed, the longest
  query running now.
- The data foundation: the size of the point data and of everything Plenum
  published, the samples in `point_data`, the most parts in one partition.

**Size of the model.** Buildings (shown ones), equipment, points, bound
points, virtual points, devices, nodes, and the samples sent to the store
in 24 hours. These are the numbers every other chart is read against: a
job that takes twice as long with twice the points is healthy, one that
takes four times as long is not.

**Freshness.** How old the newest sample in the data foundation is, for
the streaming building furthest behind and for the middle one. And how old
the newest sample in Postgres is, so that a node that stopped and a send
that stopped can be told apart.

Since 0.45.2 the store's figures are taken from the points Plenum reads
itself: devices its nodes poll, and MQTT sources it listens to (its own
broker is one). A point a sync source or a Haystack source sends carries
the source's own times and can arrive a day or two late by nature, utility
data above all; Home judges those by when the source was last in touch
(0.44.2), and so does this page. A building whose points all come from
such sources is left out of the furthest-behind and middle figures, and a
**Sync sources** block says how many sources have streaming points and how
long it has been since the one longest out of touch last asked what to
send (a sync source's sender) or was read (a Haystack source). That is a
figure to read, with no warning line of its own: a source that stops is
already a failed device on Home and Data integration.

Since 0.47.0 a **Devices** block judges the devices a node polls, because
a building's newest sample hides the ones that stopped: on a real install
every BACnet device of four buildings went quiet for twenty minutes after
a node took new settings, and each building stayed fresh on its other
devices. The block says how many devices send now and, for each node,
whether every device that was sending came back after its last new
settings. A single quiet device is Device health's to show, and a building
wholly behind is the freshness warning's. MQTT devices are left out: they
send when they like, so there is no interval to be late against. A device
that did not come back is told until it sends, or until the node takes new
settings again.

**Jobs.** One block per piece of scheduled work, with when it last ran,
how long it took, how much it handled and whether it failed:

- the send to the store, in samples;
- the virtual points, in points worked out; a point that could not be
  worked out fails the run, named with why, while the others are still
  worked out (0.45.1);
- the data quality checks, in points checked;
- the daily maintenance (`plenum conn maintain`);
- a person's publish, with the building and the area.

The chart is the run time. Its warning line is the time between the job's
own runs, taken from when it has run (the middle gap of its last twenty):
a send that takes longer than the five minutes between sends is falling
behind. A publish has no schedule and so no line.

**Pages.** The ten slowest routes of the web app, by the time half of the
requests come within, with the mean, the time nineteen in twenty come
within, and how often each was asked for. A route is kept as its pattern
(`GET /api/trends`), never as the address asked for, so no building's or
point's id is kept.

### Recent and long term

Every chart has the same two views, switched once for the whole page:

- **Recent**: the last 24 hours, a value every five minutes. It answers
  "is something wrong now".
- **Long term**: a value a week, back to the install's first week. It
  answers the question the page exists for. At the top of this view is the
  number of points in the model over the same weeks.

The design first said the model's size would be drawn *behind* each
long-term chart. Built, that is two scales on one chart, which reads as
if the two lines could be compared by height when they cannot. The points
have their own chart at the top instead, on the same weeks (author's call).

The page asks for its figures when it is opened, when the view is switched
and on **Refresh**. It never asks on a timer: every ask counts as activity,
and a timer would keep a forgotten tab signed in for good. For the same
reason the menu's mark is refreshed when an admin moves to another page.

### Warnings

Each kind of figure has one warning line, with a default an admin can move
at the foot of the page (**Warning lines**), with `plenum diagnostics line`,
or back to Plenum's own:

| What | Warns when | Line |
|---|---|---|
| A disk | fuller than the line | 80% |
| Memory | over the line for ten minutes | 90% |
| Processor | over the line for ten minutes | 90% |
| A node | has not reported for | 10 minutes |
| The data foundation | has not answered for ten minutes | — |
| Freshness | the newest sample in the store for a streaming building, from the points Plenum reads itself, is older than | 15 minutes |
| Devices as a group (0.47.0) | half or more, and at least three, of the devices one node reads in one building over one protocol have sent nothing for this long, while other devices of the building still send | 15 minutes, the line above; three poll intervals for a device read less often |
| Devices after a change (0.47.0) | a device that sent in the hour before its node last took new settings has sent nothing since | the same |
| A node's polls (0.48.2) | more of them were late or missed over the last hour than. Not said beside the two below, which explain it | 10% |
| A VOLTTRON process (0.48.2) | the platform, an agent or a proxy the node had has not been running for five minutes. Not an agent that was removed, nor a proxy no device is read through | — |
| A stalled node (0.48.2) | its driver runs, and nothing has come from any of its devices for five minutes | — |
| Restarts and stalls (0.48.2) | more in 24 hours, besides Plenum's own, than | 2 |
| A scheduled job | failed; took longer than the time between its runs; or has not run for three times that. A data quality run that ended on its time with buildings left to catch up is not a failure: its Result reads *worked, more to do* (0.45.3) | its own |
| Postgres connections | more in use than | 80% of the most allowed |

A crossed line is a warning while it is crossed and goes away by itself.
Nothing is acknowledged or closed. "Has not run" is only said of the send,
the virtual points and the checks while a building is streaming: with none
they have nothing to do.

**Home** shows a line to admins when there is at least one warning: how
many, the first in words ("Disk / on the Plenum host is 84% full"), and a
link to Diagnostics. With no warnings Home shows nothing about it. The
owner asked for this on Home. The number of warnings is also shown beside
**Diagnostics** in the menu, which since 0.23.0 is in view on every page
(author's call; the owner was asked and went on to "build it").

As first built (0.24.0) nothing left Plenum: no email and no other notice.
From 0.25.0 a warning that has stood for five minutes is sent out
([`alerts.md`](alerts.md)).

## How it is kept

Author's calls, all of them.

- **Nothing new to install on the Plenum host.** `plenum-web` takes the
  figures itself, once a minute, on a thread of its own: its host, the two
  stores, what the nodes last sent, the model's size. There is no new
  service and no new timer. While `plenum-web` is down there are no
  figures, and the gap on the chart says so. Two web processes on one
  database take one set of figures between them. `PLENUM_DIAGNOSTICS=off`
  in the environment file stops the collecting; the page then shows what
  was kept before.
- **A node reports through the service it already runs.** `plenum-node-sync`
  (0.24.0) posts the node's own figures and the version of its packages to
  `/api/node/status` once a minute, with the node's token. A node whose
  packages are older does not report, and the page says so; a Plenum older
  than 0.24.0 answers a newer node with "not found", which the node notes
  once and ignores.
- **Jobs time themselves** (`ops/jobs.py`). Each scheduled job writes a row
  when it ends: what it was, when it began, how long it took, how much it
  handled, the error if it failed. Writing the row can never fail the job:
  on a database that has not been migrated the row is lost and nothing
  more. A run that found another run at work, or had nothing to do, writes
  none.
- **Routes are timed in the web app**, counted in fixed buckets of
  milliseconds an hour and a route at a time, never one row a request.
- **Kept in Postgres** (migration 0062): a minute's figures (`diag_sample`,
  30 days), a job's runs (`job_run`, 90 days), route times (`page_time`, 30
  days), what each node last said (`node_report`), and one row a week per
  figure (`diag_week`, kept for good; each minute's figure is added to its
  week as it is written, so no job rolls anything up). A year of weekly
  rows is a few thousand rows. The data foundation is not used: Diagnostics
  works for an install that has no store, and is readable when the store is
  the thing that is down.
- **Reading a machine needs no new dependency** on Linux: `/proc` and the
  standard library. Elsewhere the processor figure is the load average
  against the cores, memory is not known, and the one disk is the root's.
  The node package carries a copy of the same file, and a test keeps the
  two the same.
- **What it costs.** Each minute: a handful of counts in Postgres, one read
  of the newest sample by the time index, and four small reads of the
  store's system tables. Nothing reads a building's samples.
- **Also from the command line and for an assistant**: `plenum diagnostics`
  prints the figures and warnings, `plenum diagnostics --json` the whole
  answer, and the MCP tool `diagnostics` reads it for an admin.

## What it cannot see

- **Postgres on another host.** Postgres answers for the database (size,
  connections, queries) and not for the machine under it. For that host's
  processor, memory and disk an owner uses their own monitoring. With
  Postgres on the Plenum host, which is the documented install, nothing is
  missed.
- **Another account's queries.** The longest query running is the longest
  Plenum's own Postgres role is shown; the historian's, under another
  role, are not.
- **A data foundation that needs a grant, or a managed one,** may not
  let Plenum's account read its system tables. The page then says so,
  with the store's own answer and the grant that settles it (0.24.1;
  runbook 10). Many ClickHouse servers need that grant: the first real
  install did.
- **A poll a device did not answer**, until it is three intervals old: the
  driver repeats the last values. Its log names each failed read, but also
  every point a controller does not have, so the lines do not say which
  polls failed whole.
- **Who restarted VOLTTRON.** By hand or by itself reads the same.
- **The controllers and the network between them and a node.** Device
  health on *Data quality* and *Data sources* is where that shows.
- **The browser.** Page times are the server's. A slow chart on a slow
  laptop is not seen.
- **Why a building's data stopped.** A streaming building whose node is
  down is a freshness warning like one whose send is stuck. The two
  freshness figures side by side are how a person tells which.

## Not in 0.24.0

- Email or any notice outside Plenum (decided against for now; built in
  0.25.0, [`alerts.md`](alerts.md)).
- A node's own VOLTTRON figures, once a node carries a whole building
  (built in 0.48.2, from its processes and its log; the message bus's
  backlog is not among them).
- Publishing the weekly figures to the data foundation, for an owner who
  wants them beside the data.
- Long-term route times: the Pages table is the last 24 hours, or the last
  30 days on the long-term view.
