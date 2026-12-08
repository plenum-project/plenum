"""0.27.0: backup and restore (docs/backup.md). A backup is a whole file or no
file; it reads back without a database; a restore is a dry run until told,
never lands on a Plenum by accident, and leaves the database as it was when
it cannot finish."""

from __future__ import annotations

import datetime as dt
import os
import shutil
import stat
import sys
from pathlib import Path

import psycopg
import pytest

from plenum import cli, ops
from plenum.ops import backup as bk
from plenum.ops import diagnostics

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TEST_URL  # noqa: E402

EX = Path(__file__).resolve().parents[1] / "examples"

if shutil.which("pg_dump") is None and not os.environ.get("CI"):
    pytestmark = pytest.mark.skip(reason="the Postgres client tools are not installed")


def _count(url=TEST_URL):
    with psycopg.connect(url) as conn:
        return conn.execute("select count(*) from plenum.entity").fetchone()[0]


def test_a_backup_is_one_private_file_that_reads_back(db, tmp_path):
    ops.load_locations(db, EX / "locations.csv", commit=True)
    b = bk.backup(db, TEST_URL, str(tmp_path / "kept"))
    assert b.ok and b.bytes > 0 and b.migration
    file = Path(b.file)
    assert bk.NAME.match(file.name) and list(file.parent.iterdir()) == [file]
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    assert stat.S_IMODE(file.parent.stat().st_mode) == 0o700
    got = bk.contents(b.file)
    assert got.migration == b.migration and got.taken_at and "plenum" in got.schemas
    # Diagnostics has the run, with where it went and how big it was
    with db.cursor() as cur:
        cur.execute("select scope, amount, unit, error from job_run where job = 'backup'")
        assert cur.fetchall() == [(b.file, b.bytes, "bytes", None)]
    db.rollback()


def test_the_password_is_not_on_the_command_line(db, tmp_path, monkeypatch):
    seen = []
    real = bk.subprocess.run

    def run(args, **kw):
        seen.append((list(args), kw.get("env") or {}))
        return real(args, **kw)

    monkeypatch.setattr(bk.subprocess, "run", run)
    assert bk.backup(db, TEST_URL, str(tmp_path)).ok
    word = psycopg.conninfo.conninfo_to_dict(TEST_URL).get("password")
    args, env = seen[0]
    assert all(word not in a for a in args) if word else True
    assert env.get("PGPASSWORD") == word


def test_a_backup_that_fails_leaves_no_file_and_is_a_warning(db, tmp_path):
    bad = psycopg.conninfo.make_conninfo(TEST_URL, dbname="no_such_database_here")
    b = bk.backup(db, bad, str(tmp_path))
    assert not b.ok and "pg_dump stopped" in b.problems[0]
    assert list(tmp_path.iterdir()) == []
    texts = [w.text for w in diagnostics.warnings(db).warnings]
    assert any(t.startswith("backup failed: pg_dump stopped") for t in texts)


def test_keep_removes_only_older_backups(db, tmp_path):
    other = tmp_path / "notes.txt"
    other.write_text("mine")
    old = []
    for day in (1, 2, 3):
        p = tmp_path / f"plenum-2026010{day}-000000Z.dump"
        p.write_bytes(b"x")
        old.append(p)
    b = bk.backup(db, TEST_URL, str(tmp_path), keep=2)
    assert b.ok and sorted(b.removed) == [str(old[0]), str(old[1])]
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [other.name, old[2].name, Path(b.file).name]
    )
    with pytest.raises(ValueError, match="1 or more"):
        bk.backup(db, TEST_URL, str(tmp_path), keep=0)


def test_where_to_write_has_to_be_said(db, monkeypatch, tmp_path):
    monkeypatch.delenv(bk.DIR_ENV, raising=False)
    with pytest.raises(ValueError, match="--to FOLDER"):
        bk.backup(db, TEST_URL)
    monkeypatch.setenv(bk.DIR_ENV, str(tmp_path))
    assert bk.backup(db, TEST_URL).file.startswith(str(tmp_path))


def test_a_file_that_is_not_a_plenum_backup_is_refused(tmp_path, capsys):
    junk = tmp_path / "junk.dump"
    junk.write_text("not a backup")
    with pytest.raises(ValueError, match="not a backup pg_restore can read"):
        bk.contents(str(junk))
    assert cli.main(["--database-url", TEST_URL or "x", "restore", str(junk)]) == 2
    assert "not a backup" in capsys.readouterr().err


def test_restore_is_a_dry_run_and_never_lands_on_a_plenum_unasked(db, tmp_path):
    ops.load_locations(db, EX / "locations.csv", commit=True)
    b = bk.backup(db, TEST_URL, str(tmp_path))
    had = _count()
    db.close()
    r = bk.restore(TEST_URL, b.file)
    assert not r.committed and "plenum" in r.replaces
    assert any("--replace" in p for p in r.problems)
    r = bk.restore(TEST_URL, b.file, commit=True)  # still refused: no --replace
    assert not r.committed and _count() == had


def test_restore_puts_back_what_the_backup_held(db, tmp_path):
    ops.load_locations(db, EX / "locations.csv", commit=True)
    b = bk.backup(db, TEST_URL, str(tmp_path))
    had = _count()
    with db.cursor() as cur:
        cur.execute("delete from entity where kind = 'location'")
    db.commit()
    assert _count() < had
    # while something else is connected, nothing is touched
    r = bk.restore(TEST_URL, b.file, replace=True, commit=True)
    assert not r.committed and any("other connection" in p for p in r.problems)
    db.close()
    r = bk.restore(TEST_URL, b.file, replace=True, commit=True)
    assert r.committed and r.ok, r.problems
    assert _count() == had
    with psycopg.connect(TEST_URL) as conn:
        left = conn.execute(
            "select count(*) from pg_namespace where nspname like '%before_restore%'"
        ).fetchone()[0]
    assert left == 0


def test_a_restore_that_cannot_finish_leaves_the_database_as_it_was(db, tmp_path, monkeypatch):
    ops.load_locations(db, EX / "locations.csv", commit=True)
    b = bk.backup(db, TEST_URL, str(tmp_path))
    had = _count()
    db.close()
    real = bk._tool
    # a psql that stops at once, as it does at the first statement the server refuses
    monkeypatch.setattr(
        bk, "_tool", lambda name, major=None: "false" if name == "psql" else real(name, major)
    )
    r = bk.restore(TEST_URL, b.file, replace=True, commit=True)
    assert not r.committed and "nothing was changed" in r.problems[0]
    assert _count() == had


def test_a_backup_from_a_newer_plenum_is_refused(db, tmp_path, monkeypatch):
    b = bk.backup(db, TEST_URL, str(tmp_path))
    db.close()
    monkeypatch.setattr(bk, "available_migrations", lambda: [("0001_initial", None)])
    r = bk.restore(TEST_URL, b.file, replace=True, commit=True)
    assert not r.committed and "newer Plenum" in r.problems[0]


def test_a_backup_that_stopped_coming_is_a_warning(db):
    now = dt.datetime.now(dt.UTC)
    from plenum.ops import jobs

    for days in (9, 8, 7):  # three nightly runs, then nothing for a week
        jobs.record(db, "backup", now - dt.timedelta(days=days), 4.0, amount=1000, unit="bytes")
    texts = [w.text for w in diagnostics.warnings(db).warnings]
    assert any(t.startswith("backup has not run for") for t in texts), texts
    # a few by hand within the hour are not a schedule to hold anyone to
    with db.cursor() as cur:
        cur.execute("delete from job_run")
    db.commit()
    for minutes in (200, 190, 180):
        jobs.record(db, "backup", now - dt.timedelta(minutes=minutes), 4.0)
    assert not [w for w in diagnostics.warnings(db).warnings if w.id == "job/backup"]


def test_a_setting_the_server_is_too_old_for_is_left_out_of_a_restore():
    # pg_dump 17 writes this at the head of an archive; Postgres 16 stops on it
    line = b"SET transaction_timeout = 0;\n"
    assert not bk._for_server(line, 9, 16)
    assert bk._for_server(line, 9, 17) and bk._for_server(line, 9, 18)
    assert bk._for_server(b"SET statement_timeout = 0;\n", 3, 16)
    # only at the head: the same text further down is a row of somebody's data
    assert bk._for_server(line, bk._HEAD_LINES + 1, 16)


def test_a_backup_made_with_newer_client_tools_goes_back_into_an_older_server(
    db, tmp_path, monkeypatch
):
    """What CI met: pg_dump 17 beside a Postgres 16. Stood in for here by a
    pg_restore that writes the newer setting at the head of its script."""
    if db.info.server_version >= 170000:
        pytest.skip("this server knows the setting")
    ops.load_locations(db, EX / "locations.csv", commit=True)
    b = bk.backup(db, TEST_URL, str(tmp_path))
    had = _count()
    db.close()
    real = bk._tool
    newer = tmp_path / "pg_restore"
    newer.write_text(
        "#!/bin/sh\n"
        'case "$*" in *--file=-*--data-only*|*--data-only*--file=-*) ;; '
        '*--file=-*) echo "SET transaction_timeout = 0;" ;; esac\n'
        f'exec {real("pg_restore")} "$@"\n'
    )
    newer.chmod(0o700)
    monkeypatch.setattr(
        bk, "_tool", lambda name, major=None: str(newer) if name == "pg_restore" else real(name)
    )
    r = bk.restore(TEST_URL, b.file, replace=True, commit=True)
    assert r.committed, r.problems
    assert _count() == had
    # and with the setting let through, this server does refuse it: the stand-in is a fair one
    monkeypatch.setattr(bk, "_for_server", lambda line, number, major: True)
    r = bk.restore(TEST_URL, b.file, replace=True, commit=True)
    assert not r.committed and "transaction_timeout" in r.problems[0]
    assert _count() == had
