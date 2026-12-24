# Diagnostics

Diagnostics says how the install itself is doing: each machine, the two stores, and the work Plenum does on a schedule. It is there to show, before it becomes a problem, whether Plenum is keeping up as buildings are added. It changes nothing in the model or the store.

Only an admin sees the page. It names this install's hosts, versions and disks.

## The two views

- **Recent** is the last 24 hours, a value every five minutes. It answers "is something wrong now".
- **Long term** is a value a week, back to the first week Plenum kept them. It answers "is it getting slower as we add buildings". At the top of this view is the number of points in the model over the same weeks: read every other chart against it. Work that grows in step with the points is healthy; work that grows faster is the early warning.

**Refresh** reads the figures again. The page does not refresh by itself: a page that asked on a timer would keep a forgotten tab signed in.

Move over a chart to read the value at a time. A dashed line across a chart is its warning line.

## The sections

- **System**: the version of Plenum that is running, the host, Postgres, the data foundation, and the version of Plenum's packages on each node. A node on another version than the host is marked: when a release changes the node packages, each node is upgraded too. It also says when the model last changed and which table the change was to. Home and Publish keep what they worked out until the model changes, so on an install nobody is editing this should be hours old; if it is always a few minutes, those pages are working everything out on every load, and the table named is the reason to report.
- **Machines**: processor, memory and each disk of the Plenum host, of each node, and of the data foundation's host. A node reports once a minute through `plenum-node-sync`; a node whose packages are older than 0.24.0 does not report and says so. A node here is a VOLTTRON node that reads devices, as on Data sources. Sync, MQTT and Haystack sources, and Plenum's own broker, are not nodes: they have no machine of their own to report, and they are not listed here or counted under Size of the model.
- **VOLTTRON nodes**: whether the VOLTTRON that polls the devices is keeping up and staying up, for each node.
  - **Polls** gives the share on time over the last hour. A poll is late or missed when the node's driver skipped it because it was running behind, or when its readings were not stored within two minutes. Watch the chart in **Long term** as devices are added: a share that sinks slowly is a node with too much to do, long before gaps show in the data. Give its devices a longer poll interval, or move some to another node.
  - **Processes** lists the VOLTTRON platform, its agents and the BACnet or Modbus proxy its driver uses, with how long each has been running, and counts restarts and stalls over 24 hours. A stall is the driver running while nothing comes from any device. Restarts Plenum makes itself, to store new settings, are counted apart.
- **Stores**: how big Postgres is, how many days of samples it holds and how many of its connections are in use; how big the point data is in the data foundation.
- **Size of the model**: buildings, equipment, points, devices, nodes, and the samples sent to the store in 24 hours.
- **Freshness**: how old the newest sample is in the data foundation, and in Postgres. When Postgres is fresh and the store is not, the send to the store has stopped. When neither is, the nodes have. The store's figures count the points Plenum reads itself: devices its nodes poll and MQTT sources it listens to. Points a sync or Haystack source sends (utility data, another historian) arrive hours or days late by nature, so a building whose points all come from such sources is not counted there; the **Sync sources** block shows instead how long since the source longest out of touch was last heard from, as Home judges them. The **Devices** block counts the devices a node polls that are sending now, and says for each node whether every device came back after the node last took new settings (a point bound, a device added, a publish that changed them).
- **Jobs**: the scheduled work (the send to the store, the virtual points, the data quality checks, the daily maintenance, the backup) and each publish a person makes: when it last ran, how long it took, how much it handled, and whether it worked. A run of the data quality checks that used its time and left buildings to catch up reads *worked, more to do*: the next runs go on. The line on a job's chart is the time between its own runs: a job that takes longer than that is falling behind.
- **Pages**: the web app's ten slowest routes, as the server timed them. A tool an assistant calls over MCP is timed with them and reads `MCP` and the tool's name.

## Warnings

What is past its warning line is a warning for as long as it is, and goes away by itself. There is nothing to acknowledge. An admin also sees the warnings on Home, and their number beside **Diagnostics** in the menu.

Plenum warns when:

- a disk is fuller than its line;
- memory or the processor has been over its line for ten minutes;
- a node, or the data foundation, has not answered for ten minutes;
- the newest sample in the store for a streaming building is older than its line;
- a group of devices goes quiet while the rest of the building still sends: half or more, and at least three, of the devices one node reads in one building over one protocol. The building itself looks fresh then, so this is the warning that says a whole protocol stopped;
- a device that was sending when its node took new settings has not sent since;
- more than 10% of a node's polls were late or missed in the last hour;
- a VOLTTRON process a node had (the platform, its driver, the historian, the BACnet proxy) has not been running for five minutes, or the node is stalled;
- VOLTTRON on a node restarted or stalled more than twice in 24 hours, besides the restarts Plenum made;
- a job failed, took longer than the time between its runs, or stopped running;
- Postgres has more of its connections in use than its line.

**Warning lines**, at the foot of the page, lists each line. Type a number and **Save** to move one; **Reset** puts back Plenum's own.

If you already watch your machines with a monitoring tool, keep it: this page adds what such a tool cannot know, which is Plenum's own work. `plenum diagnostics` prints the same figures in a shell and exits 1 when there is a warning, for a script to watch.

## Alerts: a warning sent to you

A warning on this page waits for someone to open it. **Alerts**, at the foot of the page, sends it out instead: to a webhook, by email, or both.

- A warning is sent when it has stood for five minutes ("started"), and once more when it has been gone for five minutes ("ended"). Nothing is repeated in between, and a warning that comes and goes within five minutes is not sent.

To set it up, under **Alerts**:

1. **Who gets the alerts?** Type the email addresses.
2. **How does your organization send email?** Pick one; only its boxes are shown.
   - **Mail server**: your organization's mail server (SMTP), its port, and the account that signs in to it. These are the same settings other systems in the building use to send email. **Security** and **Port** go together: leave the port empty for the usual one.
   - **Microsoft 365**: for an organization whose mail is in Microsoft 365. It needs an app registration in your organization's Microsoft Entra: its **Tenant ID**, its **Application ID** and a **Client secret** (the secret's Value), with the application permission Mail.Send and admin consent; and **Send as**, the mailbox the alerts come from. It sends over HTTPS, so it works from a server that is not let through to the mail server.
   - **Webhook**: to a chat channel, a paging service or your own program instead of email. Plenum posts each alert to the **Webhook address** as JSON. After saving, the page shows only the address's host: with most tools, whoever has the address can post.
3. **Try it**: **Save and send me a test** saves what you typed and sends a test at once. The page then says whether it went, and if not, why, in words. **Save only** saves without a test. **Plenum's address** is the address you open Plenum at; each alert links to it.

Passwords and secrets are never shown again. Changing from one way to another keeps what you typed for the first. A saved webhook goes on getting alerts beside email until you click **Stop sending to the webhook**.

If the test says this server can't reach your mail server, the settings may still be right: a mail server is often open to some servers and closed to others. Try another port, or another way to send.

**The last alerts** lists what stood and what was sent. If a send fails, Plenum tries again each minute, five times, and then shows the reason beside the alert.

Data quality findings are not sent, only this page's warnings. And Plenum cannot tell you that Plenum itself is down: if the host or its web service stops, nothing is there to send. Watch that from outside.

## Backup

**Backup**, under Jobs, is `plenum backup`: the command that writes the whole database to one file on the host. It shows when the last one ran, how long it took, the file and its size. A backup that failed is a warning, and so is one that has stopped coming once they were coming on a schedule. "Last ran: never" means Plenum's own backup has not been set up; whoever runs the host sets a nightly one (the runbook, section 11). A backup is taken and put back on the host, from the command line; nothing on this page starts one.

## What it cannot see

- Postgres on another host than Plenum's. Postgres answers for the database, not for the machine under it.
- A data foundation that does not show Plenum's account its system tables. The page then says what the store answered and the grant that settles it: an account that may grant runs it on the store once, and the figures appear within a minute.
- A single poll a device did not answer. The node's driver repeats a device's last values, with the current time, for up to three poll intervals after it last read it, so one or two unanswered polls look like readings that did not change. Polls the driver *skipped* are counted, from the driver's log.
- Who restarted VOLTTRON. A restart someone made by hand counts like one it made itself.
- The controllers and the network to them. Device health, on Data quality and Data sources, is where that shows.
- Your browser. Page times are the server's.

## When there are no figures

Plenum's web service takes the figures once a minute while it runs. Just after a start or an upgrade the first are a minute away, and a time when the service was down is a gap on the charts.
