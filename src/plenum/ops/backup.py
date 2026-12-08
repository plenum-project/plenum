"""Backup and restore (0.27.0, docs/backup.md).

`plenum backup` writes Plenum's whole Postgres database to one file with
Postgres's own `pg_dump`, checks that the file reads back, and records the
run so that Diagnostics can say when the last one was and warn when one
fails or stops coming. `plenum restore` puts such a file back.

The file is a plain `pg_dump` custom-format archive: `pg_restore` reads it
with no Plenum installed. It never holds the credential store's master key
or the secrets file; those are backed up apart, on purpose (`docs/decisions.md`, "How the
store is protected").
"""

from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import subprocess  # noqa: S404 - runs Postgres's own pg_dump and pg_restore, by fixed arguments
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from plenum.db import database_url
from plenum.db.migrate import available_migrations
from plenum.ops import jobs
from plenum.ops.results import Result

DIR_ENV = "PLENUM_BACKUP_DIR"
NAME = re.compile(r"^plenum-\d{8}-\d{6}Z\.dump$")
# the connection, handed to pg_dump and pg_restore in their environment: a
# password on a command line can be read by anyone on the host
_PG_KEYS = (
    "host hostaddr port user password sslmode sslrootcert sslcert sslkey passfile options"
).split()
_PG_ENV = {key: "PG" + key.upper() for key in _PG_KEYS} | {"dbname": "PGDATABASE"}
MAX_SAID = 600


def _env(url: str | None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    for key, value in conninfo_to_dict(database_url(url)).items():
        if key in _PG_ENV and value is not None:
            env[_PG_ENV[key]] = str(value)
    return env


def _tool(name: str, major: int | None = None) -> str:
    """Where a Postgres client tool is. Given the server's major version,
    the tool of that version is taken first where the host keeps several
    (Debian and Ubuntu, Red Hat): a newer pg_dump writes settings an older
    server does not know."""
    if major is not None:
        for folder in (f"/usr/lib/postgresql/{major}/bin", f"/usr/pgsql-{major}/bin"):
            path = Path(folder) / name
            if path.is_file() and os.access(path, os.X_OK):
                return str(path)
    path = shutil.which(name)
    if path is None:
        raise ValueError(
            f"{name} is not on this host: install the Postgres client tools, of the "
            "server's version or newer (on Debian and Ubuntu: postgresql-client-16)"
        )
    return path


def _major(conn: psycopg.Connection) -> int:
    return conn.info.server_version // 10000


# A setting a newer pg_dump or pg_restore writes at the head of what it
# restores, by the first server version that knows it. An older server
# stops on it, so it is left out there: it only resets a timeout.
_NEWER_SETTINGS = {b"SET transaction_timeout = 0;": 17}
_HEAD_LINES = 60


def _for_server(line: bytes, number: int, major: int) -> bool:
    """Whether a line of the restore script is sent to a server of `major`."""
    if number > _HEAD_LINES:
        return True
    return _NEWER_SETTINGS.get(line.strip(), 0) <= major


def _said(err: bytes | str) -> str:
    text = err.decode("utf-8", "replace") if isinstance(err, bytes) else err
    text = " ".join(text.split())
    return text[-MAX_SAID:] if text else "it gave no reason"


def _size(n: int) -> str:
    step = float(n)
    for unit in ("bytes", "KB", "MB", "GB"):
        if step < 1024 or unit == "GB":
            return f"{step:,.0f} {unit}" if unit == "bytes" else f"{step:,.1f} {unit}"
        step /= 1024
    return f"{n:,} bytes"


@dataclass
class Backup(Result):
    action: str = "backup"
    file: str | None = None
    bytes: int | None = None
    seconds: float | None = None
    migration: str | None = None  # the newest migration in the database backed up
    without_samples: bool = False
    removed: list[str] = field(default_factory=list)  # older backups deleted (--keep)
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def _folder(to: str | None) -> Path:
    where = to or os.environ.get(DIR_ENV)
    if not where:
        raise ValueError(f"say where to write it: --to FOLDER, or set {DIR_ENV} in plenum.env")
    folder = Path(where).expanduser()
    if folder.exists() and not folder.is_dir():
        raise ValueError(f"{folder} is a file: --to names the folder backups are kept in")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder.resolve()


def backup(
    conn: psycopg.Connection,
    url: str | None = None,
    to: str | None = None,
    keep: int | None = None,
    without_samples: bool = False,
) -> Backup:
    """Write the database to `plenum-<UTC time>.dump` in the folder `to`.

    The file is written under another name and renamed once `pg_restore`
    has read it back, so a file with a backup's name is a whole backup.
    `keep` deletes this folder's older backups beyond the newest `keep`;
    `without_samples` leaves out the samples still held in Postgres."""
    result = Backup(without_samples=without_samples)
    if keep is not None and keep < 1:
        raise ValueError("--keep is how many backups to keep in the folder: 1 or more")
    folder = _folder(to)
    major = _major(conn)
    pg_dump, pg_restore = _tool("pg_dump", major), _tool("pg_restore", major)
    started = dt.datetime.now(dt.UTC)
    t0 = time.monotonic()
    final = folder / f"plenum-{started:%Y%m%d-%H%M%S}Z.dump"
    part = final.with_suffix(".part")
    with conn.cursor() as cur:
        cur.execute("select max(version) from schema_migration")
        result.migration = cur.fetchone()[0]
    conn.rollback()
    args = [pg_dump, "--format=custom", "--no-password"]
    if without_samples:
        args.append("--exclude-table-data=volttron.data*")
    error: str | None = None
    try:
        fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "wb") as out:
            done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                args, env=_env(url), stdout=out, stderr=subprocess.PIPE, check=False
            )
        if done.returncode != 0:
            error = f"pg_dump stopped: {_said(done.stderr)}"
        else:
            read = subprocess.run(  # noqa: S603
                [pg_restore, "--list", str(part)], capture_output=True, check=False
            )
            if read.returncode != 0:
                error = f"the file did not read back: {_said(read.stderr)}"
    except OSError as exc:
        error = f"could not write {part}: {exc}"
    if error is None:
        os.replace(part, final)
        result.file, result.bytes = str(final), final.stat().st_size
        if keep is not None:
            have = sorted(p for p in folder.iterdir() if NAME.match(p.name) and p.is_file())
            for old in have[:-keep]:
                old.unlink()
                result.removed.append(str(old))
        result.notes.append(
            "Not in the file: the credential store's master key, plenum.env and the secrets "
            "file (keep copies of them somewhere else), and the point data in the analytics "
            "store (back the store up with its own tools)."
        )
    else:
        result.problems.append(error)
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
    result.seconds = time.monotonic() - t0
    jobs.record(
        conn,
        "backup",
        started,
        result.seconds,
        amount=result.bytes,
        unit="bytes" if result.bytes is not None else None,
        scope=result.file or str(folder),
        error=error,
    )
    return result


@dataclass
class Contents(Result):
    """What a backup file holds, read without a database."""

    action: str = "backup_contents"
    file: str | None = None
    bytes: int | None = None
    taken_at: str | None = None  # as pg_dump wrote it
    postgres: str | None = None
    migration: str | None = None
    migrations: int = 0
    schemas: list[str] = field(default_factory=list)


def contents(file: str) -> Contents:
    path = Path(file).expanduser()
    if not path.is_file():
        raise ValueError(f"no file {path}")
    pg_restore = _tool("pg_restore")
    listed = subprocess.run(  # noqa: S603
        [pg_restore, "--list", str(path)], capture_output=True, check=False
    )
    if listed.returncode != 0:
        raise ValueError(f"{path} is not a backup pg_restore can read: {_said(listed.stderr)}")
    got = Contents(file=str(path), bytes=path.stat().st_size)
    for line in listed.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("; Archive created at "):
            got.taken_at = line.split(" at ", 1)[1].strip()
        elif line.startswith(";     Dumped from database version: "):
            got.postgres = line.split(": ", 1)[1].strip()
        elif not line.startswith(";"):
            m = re.match(r"^\d+; \d+ \d+ SCHEMA - (\S+) ", line)
            if m:
                got.schemas.append(m.group(1))
    rows = subprocess.run(  # noqa: S603
        [
            pg_restore,
            "--data-only",
            "--schema=plenum",
            "--table=schema_migration",
            "--file=-",
            str(path),
        ],
        capture_output=True,
        check=False,
    )
    versions: list[str] = []
    copying = False
    for line in rows.stdout.decode("utf-8", "replace").splitlines():
        if line.startswith("COPY plenum.schema_migration"):
            copying = True
        elif line == "\\.":
            copying = False
        elif copying and line:
            versions.append(line.split("\t")[0])
    if not versions:
        raise ValueError(f"{path} reads as a Postgres backup, but not one of a Plenum database")
    got.migration, got.migrations = max(versions), len(versions)
    return got


def _play(url: str | None, file: str, major: int) -> str | None:
    """Restore `file` into the database in one transaction. None when it
    went in, else why it did not (and then nothing of it is in).

    `pg_restore` turns the archive into SQL and `psql` runs it, stopping at
    the first error. Between the two, a setting the server is too old to
    know is left out, so that a backup taken with newer client tools goes
    back into the server it came from."""
    info = conninfo_to_dict(database_url(url))
    with tempfile.TemporaryFile() as said:
        reader = subprocess.Popen(  # noqa: S603 - fixed arguments, no shell
            [_tool("pg_restore", major), "--file=-", file],
            stdout=subprocess.PIPE,
            stderr=said,
        )
        writer = subprocess.Popen(  # noqa: S603
            [
                _tool("psql", major),
                "--single-transaction",
                "--set=ON_ERROR_STOP=1",
                "--quiet",
                "--no-psqlrc",
                "--no-password",
                "--output=/dev/null",
                f"--dbname={info.get('dbname') or ''}",
            ],
            env=_env(url),
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=said,
        )
        try:
            for number, line in enumerate(reader.stdout, start=1):
                if _for_server(line, number, major):
                    writer.stdin.write(line)
            writer.stdin.close()
        except BrokenPipeError:  # psql stopped at an error and is no longer reading
            reader.kill()
        finally:
            reader.stdout.close()
        read, wrote = reader.wait(), writer.wait()
        if read == 0 and wrote == 0:
            return None
        said.seek(0)
        return _said(said.read())


@dataclass
class Restore(Result):
    action: str = "restore"
    committed: bool = False
    file: str | None = None
    taken_at: str | None = None
    migration: str | None = None
    replaces: list[str] = field(default_factory=list)  # schemas in the database it would replace
    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def restore(url: str | None, file: str, replace: bool = False, commit: bool = False) -> Restore:
    """Put a backup back into the database at `url`. A dry run unless
    `commit`. A database that already holds Plenum is replaced only with
    `replace`; what was there is set aside under another name until the
    backup is in, and put back if it does not go in."""
    got = contents(file)
    result = Restore(file=got.file, taken_at=got.taken_at, migration=got.migration)
    known = [v for v, _ in available_migrations()]
    if got.migration > max(known):
        result.problems.append(
            f"the backup was taken by a newer Plenum (its newest migration is {got.migration}; "
            f"this install knows up to {max(known)}). Install that version or a newer one, "
            "then restore."
        )
    elif got.migration not in known:
        result.problems.append(
            f"the backup's newest migration, {got.migration}, is not one this Plenum has"
        )
    schemas = got.schemas or ["plenum"]
    conn = psycopg.connect(database_url(url))
    try:
        with conn.cursor() as cur:
            cur.execute(
                "select n.nspname from pg_namespace n where n.nspname = any(%s) and exists "
                "(select 1 from pg_class c where c.relnamespace = n.oid) order by 1",
                (schemas,),
            )
            result.replaces = [r[0] for r in cur.fetchall()]
            cur.execute(
                "select count(*) from pg_stat_activity "
                "where datname = current_database() and pid <> pg_backend_pid() "
                "and backend_type = 'client backend'"
            )
            others = cur.fetchone()[0]
        conn.rollback()
        if result.replaces and not replace:
            result.problems.append(
                "this database already holds Plenum. To put the backup in its place, add "
                "--replace: everything now in the database is lost."
            )
        if others:
            busy = (
                f"{others} other connection{'s are' if others != 1 else ' is'} open on this "
                "database. Stop what uses it first: plenum-web, the timers (plenum-stream, "
                "plenum-maintain and any other), and each node's VOLTTRON."
            )
            (result.problems if commit else result.notes).append(busy)
        if got.migration < max(known):
            result.notes.append(
                f"The backup is from an older Plenum (migration {got.migration}): run "
                "`plenum migrate` after restoring."
            )
        result.notes.append(
            "Stored device logins can be read only with the master key that was in use when "
            "the backup was taken (`plenum secrets status` after restoring)."
        )
        if not commit or result.problems:
            return result

        stamp = f"{dt.datetime.now(dt.UTC):%Y%m%d%H%M%S}"
        aside = {s: f"{s}_before_restore_{stamp}" for s in result.replaces}
        with conn.cursor() as cur:
            for old, new in aside.items():
                cur.execute(
                    sql.SQL("alter schema {} rename to {}").format(
                        sql.Identifier(old), sql.Identifier(new)
                    )
                )
        conn.commit()
        failed = _play(url, got.file, conn.info.server_version // 10000)
        with conn.cursor() as cur:
            if failed is not None:
                for old, new in aside.items():
                    cur.execute(
                        sql.SQL("alter schema {} rename to {}").format(
                            sql.Identifier(new), sql.Identifier(old)
                        )
                    )
                result.problems.append(f"the restore stopped and nothing was changed: {failed}")
            else:
                for new in aside.values():
                    cur.execute(sql.SQL("drop schema {} cascade").format(sql.Identifier(new)))
                result.committed = True
        conn.commit()
    finally:
        conn.close()
    if result.committed:
        result.notes.append(
            "Then start plenum-web, the timers and the nodes again, and publish each building "
            "once so the analytics store's tables match what was restored."
        )
    return result
