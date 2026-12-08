"""Forward-only SQL migrations.

Migrations are plain `.sql` files in `plenum/db/migrations/`, named
`NNNN_description.sql`, applied in order inside one transaction each and
recorded in `plenum.schema_migration`. There is no down migration: a change is
reversed by a new migration.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

import psycopg

MIGRATIONS_PACKAGE = "plenum.db.migrations"

BOOTSTRAP = """
create schema if not exists plenum;
create table if not exists plenum.schema_migration (
    version    text primary key,
    applied_at timestamptz not null default now()
);
"""


def available_migrations() -> list[tuple[str, Path]]:
    """All (version, path) pairs shipped with the package, in order."""
    root = resources.files(MIGRATIONS_PACKAGE)
    found = []
    for entry in root.iterdir():
        if entry.name.endswith(".sql"):
            version = entry.name.removesuffix(".sql")
            found.append((version, Path(str(entry))))
    return sorted(found)


def applied_migrations(conn: psycopg.Connection) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(BOOTSTRAP)
        cur.execute("select version from plenum.schema_migration")
        return {row[0] for row in cur.fetchall()}
    # commit happens in migrate()


def migrate(conn: psycopg.Connection) -> list[str]:
    """Apply every pending migration. Returns the versions applied."""
    done = applied_migrations(conn)
    conn.commit()
    applied: list[str] = []
    for version, path in available_migrations():
        if version in done:
            continue
        sql = path.read_text(encoding="utf-8")
        with conn.cursor() as cur:
            cur.execute(sql)
            cur.execute("insert into plenum.schema_migration (version) values (%s)", (version,))
        conn.commit()
        applied.append(version)
    return applied
