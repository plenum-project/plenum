"""Scheduled work times itself (0.24.0, docs/diagnostics.md).

Each piece of scheduled work writes one row to `job_run` when it ends:
what it was, when it began, how long it took, how much it handled, and the
error if it failed. Diagnostics reads the rows; nothing else does.

Recording never fails the job it records: a database that has not been
migrated yet, or a connection the job left broken, loses the row and
nothing more.

This module imports nothing of Plenum's, so that any operation can use it.
"""

from __future__ import annotations

import datetime as dt
import functools
import time
from collections.abc import Callable
from typing import Any

import psycopg

# The jobs, in the order Diagnostics lists them, with what a person calls each.
JOBS = {
    "send": "Send to the store",
    "virtual": "Virtual points",
    "checks": "Data quality checks",
    "maintain": "Daily maintenance",
    "publish": "Publish",
    "backup": "Backup",  # 0.27.0: `plenum backup`, run by a timer or by hand
}
MAX_ERROR = 500


# How a run that ended on its time, with work left for the next, says so in
# its scope (0.45.3): Diagnostics reads it as "worked, more to do".
MORE_TO_DO = "more to do"


def record(
    conn: psycopg.Connection,
    job: str,
    started_at: dt.datetime,
    seconds: float,
    amount: int | None = None,
    unit: str | None = None,
    scope: str | None = None,
    error: str | None = None,
) -> None:
    """Write one run. Best effort: it never raises."""
    try:
        conn.rollback()  # whatever the job left open is not this row's to commit
        with conn.cursor() as cur:
            cur.execute(
                "insert into job_run (job, scope, started_at, seconds, amount, unit, error) "
                "values (%s, %s, %s, %s, %s, %s, %s)",
                (
                    job,
                    scope,
                    started_at,
                    seconds,
                    amount,
                    unit,
                    error[:MAX_ERROR] if error else None,
                ),
            )
            # the week's row, for the long-term view (job_run itself is kept 90 days)
            week = started_at.astimezone(dt.UTC).date()
            week -= dt.timedelta(days=week.weekday())
            figures = [(job, seconds)]
            if amount is not None:
                figures.append((f"{job}:amount", float(amount)))
            cur.executemany(
                "insert into diag_week (machine, key, week, total, n, highest) "
                "values ('job', %s, %s, %s, 1, %s) on conflict (machine, key, week) do update "
                "set total = diag_week.total + excluded.total, n = diag_week.n + 1, "
                "highest = greatest(diag_week.highest, excluded.highest)",
                [(k, week, v, v) for k, v in figures],
            )
        conn.commit()
    except psycopg.Error:
        try:
            conn.rollback()
        except psycopg.Error:
            pass


def timed(
    job: str, describe: Callable[[Any, dict[str, Any]], dict[str, Any] | None]
) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """Time an operation whose first argument is the connection.

    `describe` reads the operation's result, and the keyword arguments it
    was called with, and gives what to record:
    `amount`, `unit`, `scope`, `error`, any of them; or None when the run is
    not one to record (another run was at work, a dry run)."""

    def decorate(fn: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(fn)
        def wrapper(conn: psycopg.Connection, *args: Any, **kwargs: Any) -> Any:
            started_at = dt.datetime.now(dt.UTC)
            t0 = time.monotonic()
            try:
                result = fn(conn, *args, **kwargs)
            except Exception as exc:
                record(
                    conn,
                    job,
                    started_at,
                    time.monotonic() - t0,
                    error=f"{type(exc).__name__}: {exc}",
                )
                raise
            said = describe(result, kwargs)
            if said is not None:
                record(conn, job, started_at, time.monotonic() - t0, **said)
            return result

        return wrapper

    return decorate


def first_error(problems: list[str], items: list[Any] = ()) -> str | None:
    """The first thing that went wrong in a run, or None."""
    for item in items:
        error = getattr(item, "error", None)
        if error:
            name = getattr(item, "name", None)
            return f"{name}: {error}" if name else str(error)
    return problems[0] if problems else None
