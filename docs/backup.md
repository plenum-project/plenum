# Backup and restore

Built in 0.27.0. No migration. The commands are in the runbook, section
11; this is the design and its limits.

## What it is for

Everything a person built in Plenum is in one Postgres database: the model,
the devices and their points, the mappings, the virtual points, the rules,
the Wiki, the users, what was decided about every finding. Before 0.27.0
the runbook said "back up Postgres with `pg_dump`" and left the rest to the
reader: which options, where the file goes, whether it worked, how it is
put back. A backup nobody has checked and a restore nobody has tried are
the usual way data is lost.

`plenum backup` and `plenum restore` are those steps, done one way, checked,
and visible on Diagnostics.

## plenum backup

```
plenum backup --to FOLDER [--keep N] [--without-samples]
```

- Runs Postgres's own `pg_dump` on the whole database and writes
  `plenum-<UTC date>-<UTC time>Z.dump` in the folder. The folder is made
  for its owner only (mode 700) and the file is readable by its owner only
  (600).
- **A file with a backup's name is a whole backup.** The dump is written
  under another name, read back with `pg_restore --list`, and only then
  renamed. A run that fails leaves no file.
- **It is a plain `pg_dump` archive.** `pg_restore` reads it on a host
  with no Plenum. Nothing about it is Plenum's own format.
- `--keep N` deletes the folder's older backups beyond the newest N. It
  touches only files named as Plenum names them. Without `--keep` nothing
  is ever deleted.
- `--without-samples` leaves out the samples still held in Postgres (the
  last days, by the retention setting). They are most of the file's size
  on a busy install. Those already sent are in the analytics store; those
  not yet sent would be lost with the database.
- `PLENUM_BACKUP_DIR` in `plenum.env` is the folder when `--to` is not
  given.
- The database's password goes to `pg_dump` in its environment, never on
  its command line.
- It takes no lock that stops Plenum working. Run it while everything
  runs.

**Each run is recorded** as the job **Backup**, and so appears on
Diagnostics, under Jobs, with when it last ran, how long it took, the
file and its size. The warnings every job has apply to it:

- a backup that **failed** is a warning, with `pg_dump`'s own reason;
- once backups have been coming on a schedule (three or more runs), a
  backup that **has not come** for three times its usual gap is a warning.
  The gap is never taken as less than a day, so a few runs by hand set no
  schedule.

With Alerts set up (0.25.0), both are sent to you.

An install that has never run `plenum backup` shows "Last ran: never"
under Backup and no warning. Plenum cannot know that you back up another
way (a snapshot of the VM, your own `pg_dump`), and a warning that stands
for ever teaches people to ignore warnings.

## What is not in the file

| Not in it | Why | What to do |
|---|---|---|
| The credential store's master key | A backup that carries the key that opens it protects nothing (`decisions.md`, "How the store is protected"). The file holds device logins only as ciphertext. | Keep a copy of the key somewhere other than the backups (runbook 8.6). Without it, stored logins must be typed in again. |
| `plenum.env` and the secrets file | They hold the database password, the model key, the alert webhook. | Keep copies with the master key. |
| Point data in the analytics store | It is in another database, and it is where the years of samples live. Postgres keeps only the last days. | Back the store up with its own tools. The published model tables there need no backup: any publish rebuilds them. |
| The uploads folder | Files already loaded into the model are in the database. | Nothing, unless you want the original files. |
| A node's VOLTTRON configuration | It is on the node. | The device list and each driver's settings are in Plenum and can be exported to the node again (runbook 8). |
| Database roles | Roles belong to the Postgres server, not to a database. | On a new server, make the roles first (runbook 1 and 8). |

## plenum restore

```
plenum restore FILE [--replace] [--commit]
```

- **A dry run unless `--commit`.** The dry run reads the file with no
  database and says when it was taken and which migration it holds, and
  what the database holds now.
- **It does not land on a Plenum by accident.** A database that already
  holds Plenum is replaced only with `--replace`.
- **It refuses while anything else is connected**, and says to stop
  `plenum-web`, the timers and each node's VOLTTRON. A restore under a
  running Plenum would mix two states.
- **It refuses a backup taken by a newer Plenum** than the one installed.
  A backup from an older Plenum is restored, and `plenum migrate` then
  brings it up to date: this is the way back from an upgrade that went
  wrong (install the older wheel, or migrate forward again).
- **What was there is set aside, not dropped, until the backup is in.**
  With `--replace`, the schemas in the database are renamed
  (`plenum_before_restore_<time>`), the backup is restored in one
  transaction (`pg_restore` writes the SQL, `psql` runs it and stops at
  the first error), and only when that succeeds are the old ones dropped. If
  the restore cannot finish, they are renamed back and the command says
  nothing was changed. If the host loses power in the middle, the old
  schemas are still there under the other name.

## After a restore

- Start `plenum-web`, the timers and the nodes.
- Publish each building once. The store's model tables then match what
  was restored.
- The send to the store resumes from where the backup stood. A sample
  sent again replaces the earlier row when the store next tidies its
  files (`publish.md`, Point data); until then a plain `select` over the
  overlap can see both.
- Changes made between the backup and the restore are gone from the
  model, and from Activity, which is restored with everything else.
- Access tokens and passwords are as they were at the backup. A token
  made since then no longer works.

## Limits

- **Plenum does not schedule its own backups.** A systemd timer does
  (runbook 11), like the other scheduled work. `plenum-web` could, but a
  backup that depends on the web service being up is the wrong way round.
- **The file is on the same host until you move it.** A backup on the disk
  that fails is not a backup. Point `--to` at a mounted share or copy the
  folder off the host; Plenum does not upload anywhere.
- **The file is not encrypted.** It holds the whole model, usernames,
  password hashes and encrypted device logins. Keep the folder private or
  on an encrypted volume.
- **Restore is from the command line on the host only.** No page, route or
  assistant tool can run a backup or a restore: one writes a file on the
  host, the other replaces the database.
- **The client tools (`pg_dump`, `pg_restore`, `psql`) must be the
  server's version or newer.** `pg_dump` refuses an older client and the
  command passes on its reason. Where the host keeps several versions
  (Debian, Ubuntu, Red Hat), Plenum takes the server's own.
- **Newer tools than the server are allowed for.** A newer `pg_dump`
  writes a setting an older server does not know (`transaction_timeout`,
  from 17), and a plain `pg_restore` then stops on it. `plenum restore`
  leaves that setting out for a server too old for it. Restoring such a
  file by hand with `pg_restore`, expect that one error and ignore it.
- Not a point-in-time recovery. For that, use Postgres's own WAL
  archiving; nothing in Plenum gets in its way.
