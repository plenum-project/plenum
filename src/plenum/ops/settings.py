"""Settings that belong to the database: what the model is about, not how
the host reaches a model provider (that is `plenum.settings`, the secrets
file). One Plenum is one owner; the owner's name is the root of the tree."""

from __future__ import annotations

import psycopg

OWNER_NAME = "owner_name"
MCP_BUILDS = "mcp_builds"  # "on": a client connected over MCP may change the model


def get_setting(conn: psycopg.Connection, key: str) -> str | None:
    with conn.cursor() as cur:
        cur.execute("select value from setting where key = %s", (key,))
        row = cur.fetchone()
    conn.rollback()
    return row[0] if row else None


def set_setting(conn: psycopg.Connection, key: str, value: str | None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "insert into setting (key, value) values (%s, %s) "
            "on conflict (key) do update set value = excluded.value, updated_at = now()",
            (key, value),
        )
    conn.commit()


def owner(conn: psycopg.Connection) -> dict[str, str | None]:
    return {"owner_name": get_setting(conn, OWNER_NAME)}


def mcp_builds_allowed(conn: psycopg.Connection) -> bool:
    """Whether a client connected over MCP (`plenum serve`) may change the
    model. Off unless an admin turned it on: over MCP nothing in Plenum hears
    the operator say go, so by default such a client reads and dry-runs."""
    return get_setting(conn, MCP_BUILDS) == "on"


def set_mcp_builds(conn: psycopg.Connection, allow: bool) -> None:
    set_setting(conn, MCP_BUILDS, "on" if allow else "off")
