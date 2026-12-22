# Alerts

Built in 0.25.0 (2026-12-07). The owner asked what Plenum was still
missing; this was the first answer, and he said to build it. How it works
is the author's call throughout, and each call is marked as one.

Diagnostics says what is over its line, to someone who opens the page.
An alert is the same warning, sent to someone who is not looking: a node
that stopped reporting on a Friday night should not wait for Monday.

This reverses one line of the Diagnostics design, "no email and no other
notice outside Plenum", which was decided the same morning as "not for
now". Nothing else about Diagnostics changes.

## What is sent

**Every Diagnostics warning, and nothing else** (author's call). The list
is in [`diagnostics.md`](diagnostics.md): a disk past its line, memory or
the processor over its line for ten minutes, a node or the data
foundation that stopped answering, a streaming building whose newest sample is
too old, a job that failed, ran long or stopped running, Postgres short
of connections.

Data quality findings and device health are not sent. A building has
findings every day, and a notice that arrives every day is one people
stop reading. They may get a daily summary later; see "Not in 0.25.0".

**Twice for each warning, and no more:**

- **Started**, when the warning has stood for five minutes.
- **Ended**, when it has been gone for five minutes.

Nothing is repeated while it stands. A warning that comes and goes within
five minutes is never sent and leaves no trace. A warning that goes away
for two minutes and comes back is the same alert, not a new one. The five
minutes are fixed (author's call): the warnings that matter are the ones
that stay, and one more setting is one more thing to get wrong.

Warnings that become due in the same minute go out as one message.

## Where it is sent

An admin sets it on the Diagnostics page, under **Alerts**, at the foot,
in three steps (0.47.0): who gets the alerts, how the organization sends
email, and a test. The ways:

- **Mail server**: one the owner already has (SMTP).
- **Microsoft 365**: an app registration, over HTTPS (0.47.0).
- **Webhook**: Plenum posts JSON to an address. This is the vendor-neutral
  way to reach a chat channel, a paging service, an automation tool or a
  program of the owner's own.

Email goes one way at a time. A webhook can be on beside it.

With nothing set, alerts are still kept and listed on the page, marked
"not sent: nowhere to send to".

**Save and send me a test** saves and sends one message to each place that
is set, and says, for each, whether it got through and why not.

Until 0.47.0 the page showed every box at once: the people, the mail
server's seven settings, the webhook. The first owner to fill it in could
not tell which belonged together or which were needed. So a step asks one
question, a box says in a line what goes in it, and only the boxes of the
way picked are shown.

### What a webhook receives

```json
{
  "text": "Started: disk / on the Plenum host is 88% full\n\nPlenum 0.25.0 on plenum-1. See https://plenum.example.org/diagnostics.",
  "source": "plenum",
  "host": "plenum-1",
  "version": "0.25.0",
  "url": "https://plenum.example.org/diagnostics",
  "alerts": [
    {
      "event": "started",
      "id": "host/disk:/",
      "text": "disk / on the Plenum host is 88% full",
      "since": "2026-12-07T21:26:00+00:00"
    }
  ]
}
```

`event` is `started`, `ended` or `test`. `id` is the same for the start
and the end of one warning, so a receiver can pair them. `text` at the
top is the whole notice in words: chat tools whose incoming webhooks take
a `text` field show it as the message. A tool that wants another shape
(some want `content`, some a card) needs a small relay in between; Plenum
does not carry a format per product (author's call: that list never
ends, and it would name vendors). `url` is null until **Plenum's
address** is set.

An answer of 200 to 299 is taken as received. Anything else, or no answer
in ten seconds, is a failed send.

### Email

Plain text, one message, to every address listed. The subject says the
host and the warning.

**Through a mail server.** Security is STARTTLS (the default, port 587),
SSL (465) or none (25). The From address defaults to `plenum@` the host's
name; many mail servers want a real one.

**Through Microsoft 365** (0.47.0). Many organizations have their mail
there, and many networks let only listed servers through to a mail server,
while HTTPS is open. Plenum signs in as an app registration (OAuth client
credentials, at `login.microsoftonline.com`) and sends as one mailbox
through Microsoft Graph (`graph.microsoft.com`). What the organization's
Microsoft administrator makes once, in Microsoft Entra:

1. An app registration, single tenant. Its **Overview** shows the
   Directory (tenant) ID and the Application (client) ID.
2. Under **API permissions**, the Microsoft Graph **application**
   permission `Mail.Send`, and admin consent for it.
3. Under **Certificates & secrets**, a client secret. Copy its **Value**;
   it is shown once, and it expires on the date chosen.
4. `Mail.Send` as given lets the app send as any mailbox. Limit it to the
   one Plenum sends as, with Exchange Online's role based access control
   for applications.

A message is not kept in the mailbox's Sent items. The addresses are the
worldwide service's; the separate national clouds are not supported yet.

**Another way to send** is one row in `EMAIL_WAYS`
(`src/plenum/ops/alerts.py`), its settings in `plenum.settings`, and one
row in the page's list (`ui/src/Alerts.tsx`).

**A failure is said in words to act on**, not as the library's error:
"this server can't reach your mail server", "did not accept the user name
or password", "the client secret has expired". A mail server that cannot
be reached is often open to other servers and closed to this one, so the
message says that the settings may still be right.

## When a send fails

Plenum tries again each minute, five times, then stops and shows the
reason on the page beside the alert. A failed start whose warning has
ended is not sent late. If the webhook takes it and the mail server does
not, both are tried again and the webhook gets it twice (author's call:
a duplicate is better than a miss).

## Where the settings are kept

In the app's secrets file on the Plenum host (`~/.plenum/secrets.env`, or
`PLENUM_SECRETS_FILE`), with the model's keys, mode 0600. Not in the
database: a `pg_dump` carries no address and no password.

Without `PLENUM_ALERT_SEND_BY` (an install set up before 0.47.0), email
goes through the mail server when one is set, else through Microsoft 365
when a tenant is, and a webhook that is set is used too.

The webhook's address is treated as a secret, because with most chat
tools whoever has the address can post. The page shows its host only. The
mail password and the client secret are never shown again.

The same values can be set in `plenum.env` instead. Those win, and the
page shows them as "set by the server":

```bash
PLENUM_ALERT_WEBHOOK_URL=https://…
PLENUM_ALERT_EMAIL_TO=ops@example.org,me@example.org
PLENUM_ALERT_SEND_BY=mail-server     # or microsoft365, or webhook (no email)
PLENUM_SMTP_HOST=smtp.example.org
PLENUM_SMTP_PORT=587
PLENUM_SMTP_SECURITY=starttls        # or ssl, or none
PLENUM_SMTP_USER=…
PLENUM_SMTP_PASSWORD=…
PLENUM_SMTP_FROM=plenum@example.org
PLENUM_M365_TENANT=…                 # with PLENUM_ALERT_SEND_BY=microsoft365
PLENUM_M365_CLIENT_ID=…
PLENUM_M365_CLIENT_SECRET=…
PLENUM_M365_SENDER=plenum@example.org
PLENUM_PUBLIC_URL=https://plenum.example.org
```

## How it runs

- **`plenum-web` sends**, on the thread that already takes the minute's
  figures, right after it takes them. No new service, no new timer.
  `PLENUM_DIAGNOSTICS=off` stops alerts along with the collecting.
- **What was sent is one table**, `alert` (migration 0063): a row for each
  time a warning stood, with when it began, when "started" and "ended"
  were sent, and why the last send failed. Ended alerts are kept 90 days.
  The page lists the last twenty.
- **Two web processes on one database send once**: the check takes a lock.
- **From a shell:** `plenum diagnostics alerts` lists where alerts go and
  the last ones; `plenum diagnostics alerts --test` sends a test.
- **Admins only**, like the rest of Diagnostics, reading included.
- **Not through an assistant.** There is no MCP tool and no agent tool
  that sets where alerts go: an address to post an install's state to is
  not something to change from a chat.

## What it cannot do

- **Tell you that Plenum itself is down.** When the Plenum host or
  `plenum-web` is down, nothing is there to send. Watch that from outside:
  have a monitor ask `https://<host>/api/ping`, or have systemd tell you
  (`OnFailure=` on `plenum-web.service`). A receiver that expects a
  regular "still alive" message is not supported yet.
- **Send what Diagnostics cannot see.** "What it cannot see" in
  [`diagnostics.md`](diagnostics.md) applies here unchanged.
- **Tell a restart from a recovery.** After `plenum-web` has been down for
  more than ten minutes, the figures behind some warnings are missing for
  a few minutes. A warning that stood before can be reported as ended and
  then started again.

## What it exposes

- Plenum now makes outbound connections it did not make before: to the
  webhook's address, to the mail server, or to Microsoft's sign-in and
  Graph. All are set by an admin, on
  an admin's page. The address must be `http` or `https`.
- An alert's text names hosts, disks, node codes and building names, and
  goes to whoever receives the webhook or the email.

## Not in 0.25.0

- A daily summary of data quality findings and device health.
- Repeating an alert that has stood for a long time.
- A regular "still alive" message.
- Choosing which warnings are sent, or sending different ones to
  different people.
