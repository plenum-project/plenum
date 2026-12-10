"""Connection helper.

The database is configured by one environment variable, `PLENUM_DATABASE_URL`,
a standard Postgres URL such as `postgresql://plenum@localhost:5432/plenum`.
Site-specific settings never live in this repository.
"""

from __future__ import annotations

import contextvars
import os
from contextlib import contextmanager

import psycopg

ENV_VAR = "PLENUM_DATABASE_URL"
SCHEMA = "plenum"


def database_url(url: str | None = None) -> str:
    """Return the database URL from the argument or the environment."""
    url = url or os.environ.get(ENV_VAR)
    if not url:
        raise RuntimeError(f"set {ENV_VAR} (e.g. postgresql://plenum@localhost:5432/plenum)")
    return url


# Who a connection is working for, and how they came in: ("alice", "web").
# `connect` tells the database, and the database keeps what that person
# changes (migration 0064, docs/activity.md). Unset, the connection is
# Plenum's own work (a scheduled job, a node) and nothing is kept.
ACTING: contextvars.ContextVar[tuple[str, str] | None] = contextvars.ContextVar(
    "plenum_acting", default=None
)
VIA = ("web", "agent", "assistant", "cli")


@contextmanager
def acting(who: str | None, via: str):
    """Connections opened inside are `who`'s, made `via` one of `VIA`."""
    if not who:
        yield
        return
    token = ACTING.set((who, via))
    try:
        yield
    finally:
        ACTING.reset(token)


def connect(url: str | None = None) -> psycopg.Connection:
    """Open a connection with the `plenum` schema first on the search path."""
    conn = psycopg.connect(database_url(url))
    who = ACTING.get()
    with conn.cursor() as cur:
        cur.execute(f"set search_path = {SCHEMA}, public")
        # Postgres compiles a statement to machine code when it expects it to
        # be costly. Plenum's lists are many small lookups that the planner
        # prices high and that then run in milliseconds, so the compiling was
        # most of the wait: half a second and more on the node and device
        # lists (0.28.2). Nothing here runs long enough to earn it back.
        cur.execute("set jit = off")
        if who is not None:
            cur.execute(
                "select set_config('plenum.actor', %s, false), set_config('plenum.via', %s, false)",
                who,
            )
    conn.commit()
    return conn
