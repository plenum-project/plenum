"""Work that depends only on the model, kept until the model changes.

Migration 0066 keeps a count that goes up with every transaction that
writes to a table of the model (`model_change`, by trigger). `kept` reads
that count, and hands back what was worked out under the same count the
last time, or works it out again. Kept in this process's memory: a second
process (the CLI, an assistant's own server) works it out once for itself.

The count is read before the work. A change that commits while the work
runs leaves an answer that is newer than its count, and the next call sees
a count that moved and works it out again: never the other way around.

`MAX_AGE_S` is a second lock on the same door. Should a table that a kept
answer reads ever be left unwatched, the answer is wrong for at most that
long.
"""

from __future__ import annotations

import copy
import time
from collections.abc import Callable
from typing import Any, TypeVar

import psycopg

T = TypeVar("T")

MAX_AGE_S = 600.0

# tables whose writes do not move the count, and why. Everything else in the
# schema is watched (migration 0066 and every later migration that adds a
# table: `select watch_model('the_table')`).
NOT_WATCHED = {
    "model_change": "this table",
    "s223_check": "written by Plenum itself (the 223 check); no published area reads it",
    "activity": "written beside the change it names",
    "alert": "written by Plenum itself (alerts)",
    "diag_sample": "written by Plenum itself (diagnostics), each minute",
    "diag_week": "written by Plenum itself (diagnostics)",
    "job_run": "written by Plenum itself (diagnostics), with every job",
    "page_time": "written by Plenum itself (diagnostics), each minute",
    "node_report": "written by a node, each minute",
    "node_service": "written by a node, each minute",
    "node_event": "written by Plenum itself (diagnostics)",
    "node_watch": "written by Plenum itself (diagnostics), each minute",
    "device_poll": "written by Plenum itself (diagnostics), each minute",
    "sync_mark": "written by a sync source, with every batch of samples",
    "sync_contact": "written by a sync source, with every call",
    "sync_list": "written by a sync source, while its point list arrives",
    "mqtt_source": "a broker and how its messages are read: nothing published",
    "mqtt_status": "written by the MQTT listener, every few seconds",
    "haystack_source": "a server and how it is read: nothing published",
    "haystack_status": "written by the Haystack reader, every few seconds",
    "haystack_cursor": "written by the Haystack reader, with every request",
    "mqtt_broker": "Plenum's broker and where devices connect: nothing published",
    "mqtt_broker_login": "a device's login to Plenum's broker: nothing published",
    "mqtt_broker_status": "written by the part of Plenum that runs its broker, every few seconds",
    "history_request": "a person's ask for a source's past data: nothing published",
    "history_request_month": "written by Plenum and the sender, as a request for past data goes",
    "history_sent": "written by Plenum, with every month of past data a sender sends",
    "history_copy": "written by Plenum, with every month of past data it copies (0089)",
    "sync_setting": "which project a sync source is for and a learn asked of it: nothing published",
    "quality_building": "written by the data quality job, every five minutes",
    "quality_point": "written by the data quality job, every five minutes",
    "quality_point_day": "written by the data quality job, every five minutes",
    "quality_finding": "written by the data quality job, every five minutes",
    "quality_trust": "written by the data quality job, every five minutes",
    "point_stream": "written by the send to the store, every five minutes",
    "point_stream_batch": "written by the send to the store, every five minutes",
    "auth_event": "the sign-in trail",
    "credential_event": "the credential store's own trail",
    "user_session": "sessions come and go with every sign-in",
    # 0.28.3 (migration 0067): seen moving the count all day on a real install
    "node_token": "a node using its token writes when (last_used_at)",
    "access_token": "an assistant using its token writes when (last_used_at)",
    "app_user": "a sign-in writes when (last_login_at)",
    "point_stream_building": "the send writes its last run, every five minutes; read on every load",
}
# watched for what a person sets only: a node writes the rest each minute
# (acquisition_node), the virtual points job how far it has worked (virtual_point)
WATCHED_COLUMNS = {
    "acquisition_node": ("code", "label", "kind", "host", "notes"),
    "virtual_point": ("formula", "inputs", "step_s", "template_id", "missing"),
}

_kept: dict[tuple[str, str], tuple[str, float, Any]] = {}


def stamp(conn: psycopg.Connection) -> str | None:
    """The model's count now, with the database and the table it came from
    (a schema that was dropped and built again starts a new count). None on
    a database older than migration 0066, and inside a transaction that has
    itself changed the model and not committed: what it sees is not what
    anyone else sees, and may never be, so nothing is kept from it."""
    with conn.cursor() as cur:
        cur.execute("select to_regclass('plenum.model_change')::oid")
        oid = cur.fetchone()[0]
        if oid is None:
            return None
        cur.execute(
            "select current_database(), coalesce(sum(n), 0), count(*), "
            "nullif(current_setting('plenum.model_changed', true), '') "
            "= txid_current_if_assigned()::text from plenum.model_change"
        )
        db, n, rows, mine = cur.fetchone()
    if mine:
        return None
    return f"{conn.info.host}:{conn.info.port}/{db}/{oid}/{n}/{rows}"


def last_change(conn: psycopg.Connection) -> tuple[Any, str] | None:
    """When the count last moved and the table that moved it (the first one
    its transaction wrote to); None when it never has, or on a database
    older than migration 0067. Diagnostics shows it: a count that moves
    all day on an install nobody is editing names the table to look at."""
    with conn.cursor() as cur:
        cur.execute(
            "select 1 from information_schema.columns where table_schema = 'plenum' "
            "and table_name = 'model_change' and column_name = 'tbl'"
        )
        if cur.fetchone() is None:
            return None
        cur.execute(
            "select at, tbl from plenum.model_change where at is not null order by at desc limit 1"
        )
        row = cur.fetchone()
    return (row[0], row[1]) if row else None


def kept(conn: psycopg.Connection, name: str, work: Callable[[], T]) -> T:
    """`work()`, or the answer it gave the last time if the model has not
    changed since. The caller gets a copy of its own."""
    now_stamp = stamp(conn)
    if now_stamp is None:
        return work()
    place = now_stamp.rsplit("/", 2)[0]
    had = _kept.get((place, name))
    if had and had[0] == now_stamp and time.monotonic() - had[1] < MAX_AGE_S:
        return copy.deepcopy(had[2])
    answer = work()
    _kept[(place, name)] = (now_stamp, time.monotonic(), answer)
    return copy.deepcopy(answer)


def forget() -> None:
    _kept.clear()
