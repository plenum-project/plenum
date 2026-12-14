"""The Haystack reader (0.34.0). The web app runs it in a thread of its own;
`plenum haystack run` runs it as a process. One reads at a time.

On the Plenum host. For each Haystack source that is switched on it keeps
one worker, and a worker does one thing at a time to its server: sign in, a
Learn when a person asked for one, or a round over the bound points, asking
each for the history newer than what Plenum has. What a request means and
what is written is `ops.haystack`; this file is the loop and the pace.

The pace (docs/data-integration.md, Haystack sources):

- one request at a time a source, and a pause after each;
- the pause doubles when the server answers slowly or not at all, and comes
  back down as it answers quickly again;
- one day of one point a request, so a point that is far behind catches up
  over many small requests and never in one large one;
- a round that has points still behind is followed at once by another, at
  the same pace; otherwise the next round waits for the source's `every_s`;
- after several requests in a row with no answer the round is given up and
  tried again later: a server that is down is not hammered.

It never subscribes to anything and never writes to a server.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import signal
import threading
import time

import psycopg

from plenum import haystack_client as hc
from plenum.db import connect
from plenum.ops import haystack

log = logging.getLogger("plenum.haystack")

EVERY = 5.0  # seconds between two looks at what a person set up
REPORT_EVERY = 5.0  # seconds between two reports of a worker that is busy
SLOW = 3.0  # seconds: an answer slower than this lengthens the pause
MAX_PAUSE = 30.0  # seconds
GIVE_UP_AFTER = 5  # requests in a row with no answer
IDLE = 30.0  # seconds between looks for bound points when a source has none to ask
RETRY = 60.0  # seconds before a server that could not be reached is tried again
# One reader for a database, whoever starts it (the web app, `plenum haystack
# run`, several web workers): two would ask a server for everything twice.
LOCK = 0x706C6873  # "plhs"
WAIT = 30.0


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Worker:
    """One source's reading, in a thread of its own with its own connection
    to Postgres."""

    def __init__(self, cfg: haystack.ReadConfig, database_url: str | None) -> None:
        self.cfg = cfg
        self.database_url = database_url
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self._run, name=f"plenum-haystack-{cfg.code}", daemon=True
        )
        self.client: hc.Client | None = None
        self.pause = cfg.pause_ms / 1000
        self.by_day = False  # the server takes whole days only (found by asking)
        self.next_round = 0.0  # time.monotonic() of the next round
        self.next_try = 0.0  # ... of the next sign-in after a failure
        self.last_report = 0.0
        # A recent day that held nothing is not written down as asked for (it
        # may yet fill: `ops.haystack.SETTLE`), so that the point is asked
        # from its newest sample again at the next round. Within the rounds
        # that follow at once, how far each such point got is kept here.
        self.progress: dict[str, dt.datetime] = {}
        self.catching_up = False

    def start(self) -> None:
        self.thread.start()

    def end(self) -> None:
        self.stop.set()

    def tune(self, cfg: haystack.ReadConfig) -> None:
        """Take up a change that needs no new sign-in (the pace, the filter)."""
        if cfg.every_s != self.cfg.every_s:
            self.next_round = 0.0
        self.cfg = cfg

    # --- the thread

    def _run(self) -> None:
        conn: psycopg.Connection | None = None
        try:
            while not self.stop.is_set():
                try:
                    if conn is None or conn.closed:
                        conn = connect(self.database_url)
                    self._turn(conn)
                except psycopg.Error as exc:
                    log.warning("%s: Postgres: %s; tried again", self.cfg.code, exc)
                    try:
                        if conn is not None:
                            conn.close()
                    except psycopg.Error:
                        pass
                    conn = None
                except Exception:  # noqa: BLE001 - a worker must not die of one odd answer
                    log.exception("%s: a turn failed", self.cfg.code)
                    if conn is not None and not conn.closed:
                        conn.rollback()
                self.stop.wait(EVERY)
        finally:
            if conn is not None and not conn.closed:
                try:
                    haystack.report(conn, self.cfg.node_id, connected=False, last_error="stopped")
                except psycopg.Error:
                    pass
                conn.close()

    def _turn(self, conn: psycopg.Connection) -> None:
        cfg = self.cfg
        if cfg.problem:
            haystack.report(conn, cfg.node_id, connected=False, last_error=cfg.problem)
            return
        if self.client is None:
            if time.monotonic() < self.next_try:
                haystack.report(conn, cfg.node_id)  # still here; the error stands
                return
            if not self._sign_in(conn):
                return
        if haystack.learn_asked(conn, cfg.node_id):
            self._learn(conn)
            if self.client is None:
                return
        if time.monotonic() >= self.next_round:
            self._round(conn)
        else:
            haystack.report(conn, cfg.node_id, connected=True)

    def _lost(self, conn: psycopg.Connection, why: str) -> None:
        self.client = None
        self.next_try = time.monotonic() + RETRY
        log.warning("%s: %s", self.cfg.code, why)
        haystack.report(conn, self.cfg.node_id, connected=False, last_error=why)

    def _sign_in(self, conn: psycopg.Connection) -> bool:
        cfg = self.cfg
        try:
            client = cfg.client()
            way = client.login()
            server = haystack.server_name(client.about())
        except hc.HaystackError as exc:
            self._lost(conn, str(exc))
            return False
        self.client = client
        self.pause = cfg.pause_ms / 1000
        log.info("%s: signed in to %s (%s)", cfg.code, cfg.uri, server or "a Haystack server")
        haystack.report(
            conn, cfg.node_id, connected=True, last_error=None, signed_in_as=way, server=server
        )
        return True

    def _learn(self, conn: psycopg.Connection) -> None:
        cfg = self.cfg
        assert self.client is not None  # noqa: S101 - `_turn` signs in first
        haystack.report(conn, cfg.node_id, connected=True, learning=True, learn_error=None)
        try:
            records = self.client.read(cfg.learn_filter, haystack.MAX_LEARN)
        except hc.ServerSaid as exc:
            # the server is there and will not read this filter: the Learn has
            # ended, with its reason, so it is not asked for over and over
            haystack.end_learn(conn, cfg.node_id)
            log.warning("%s: learn: %s", cfg.code, exc)
            haystack.report(conn, cfg.node_id, connected=True, learning=False, learn_error=str(exc))
            return
        except hc.HaystackError as exc:
            haystack.report(conn, cfg.node_id, learning=False, learn_error=str(exc))
            self._lost(conn, str(exc))
            return
        got = haystack.take_learned(conn, cfg, records)
        note = None
        if len(records) >= haystack.MAX_LEARN:
            note = (
                f"the server has more than {haystack.MAX_LEARN:,} records for this filter: "
                "only that many are listed. Narrow the filter"
            )
        log.info("%s: learned %s", cfg.code, got)
        haystack.report(conn, cfg.node_id, connected=True, learning=False, learn_error=note)

    def _rest(self, seconds: float) -> None:
        self.stop.wait(max(seconds, 0.0))

    def _round(self, conn: psycopg.Connection) -> None:
        """Ask each bound point for its history after what Plenum has, a day
        at most each, at the pace above."""
        cfg = self.cfg
        assert self.client is not None  # noqa: S101
        began = time.monotonic()
        points = haystack.due(conn, cfg.node_id)
        base = cfg.pause_ms / 1000
        behind = requests = failed = in_a_row = read = 0
        if not self.catching_up:
            self.progress.clear()
        for point in points:
            if self.stop.is_set():
                return
            now = _now()
            got_to = self.progress.get(point.connection_point_id)
            if got_to is not None and got_to > point.start:
                point = dataclasses.replace(point, start=got_to)
            end = min(now, point.start + haystack.SLICE)
            if (end - point.start).total_seconds() < 1:
                continue
            asked = time.monotonic()
            error: str | None = None
            rows: list = []
            try:
                rows, self.by_day = haystack.read_history(
                    self.client, point.external_id, point.start, end, self.by_day
                )
                in_a_row = 0
            except hc.ServerSaid as exc:  # this point, not the server
                error, in_a_row = str(exc), 0
                failed += 1
            except hc.HaystackError as exc:
                error = str(exc)
                failed += 1
                in_a_row += 1
            took = time.monotonic() - asked
            requests += 1
            read += 1
            haystack.store_history(conn, cfg.node_id, point, rows, end, now, error)
            if error is None and end < now:
                behind += 1
                if not rows:
                    self.progress[point.connection_point_id] = end
            if in_a_row >= GIVE_UP_AFTER:
                haystack.report(conn, cfg.node_id, requests=requests, failed=failed)
                self._lost(conn, f"no answer to {in_a_row} requests in a row: {error}")
                return
            # the pace: longer after a slow answer or none, shorter again after quick ones
            if error is not None and in_a_row or took > SLOW:
                self.pause = min(max(self.pause * 2, 1.0), MAX_PAUSE)
            else:
                self.pause = max(base, self.pause / 2)
            if time.monotonic() - self.last_report > REPORT_EVERY:
                self.last_report = time.monotonic()
                haystack.report(
                    conn, cfg.node_id, connected=True, requests=requests, failed=failed,
                    pause_ms=int(self.pause * 1000),
                )  # fmt: skip
                requests = failed = 0
            self._rest(self.pause)
        took = time.monotonic() - began
        haystack.report(
            conn, cfg.node_id, connected=True, last_error=None, requests=requests, failed=failed,
            cycle_at=_now(), cycle_s=round(took, 1), cycle_points=read, behind=behind,
            pause_ms=int(self.pause * 1000),
        )  # fmt: skip
        if read:
            log.info("%s: %s points read in %.0f s, %s still behind", cfg.code, read, took, behind)
        # points still behind are carried on with at once; otherwise wait. With
        # no point to ask, look again soon: a point bound now is read from then
        self.catching_up = behind > 0
        wait = cfg.every_s if read else min(cfg.every_s, IDLE)
        self.next_round = time.monotonic() if behind else began + wait


def _step(conn: psycopg.Connection, workers: dict[str, Worker], database_url: str | None) -> None:
    """Take up what a person changed: a source added, switched off, or to be
    signed in to anew."""
    wanted = {c.node_id: c for c in haystack.read_config(conn)}
    for nid in list(workers):
        cfg = wanted.get(nid)
        worker = workers[nid]
        gone = cfg is None or cfg.fingerprint() != worker.cfg.fingerprint()
        if gone or cfg.problem != worker.cfg.problem or not worker.thread.is_alive():
            workers.pop(nid).end()
    for nid, cfg in wanted.items():
        if nid in workers:
            workers[nid].tune(cfg)
        else:
            workers[nid] = Worker(cfg, database_url)
            workers[nid].start()


def run(
    database_url: str | None = None,
    every: float = EVERY,
    stop: threading.Event | None = None,
) -> int:
    """Read until stopped (SIGTERM, Ctrl-C, or `stop` set). Only one reader
    reads for a database (`LOCK`): another waits, and takes over when the
    first is gone."""
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
    workers: dict[str, Worker] = {}
    conn: psycopg.Connection | None = None
    mine = False
    try:
        while not stop.is_set():
            try:
                if conn is None or conn.closed:
                    conn, mine = connect(database_url), False
                if not mine:
                    mine = _take(conn)
                    if not mine:
                        stop.wait(WAIT)
                        continue
                    log.info("reading; sources are looked at every %s s", every)
                _step(conn, workers, database_url)
            except psycopg.Error as exc:
                # the lock went with the connection: stop reading, so a reader
                # that takes it meanwhile does not read beside this one
                for worker in workers.values():
                    worker.end()
                workers.clear()
                log.warning("Postgres: %s; tried again", exc)
                try:
                    if conn is not None:
                        conn.close()
                except psycopg.Error:
                    pass
                conn, mine = None, False
            stop.wait(every)
    finally:
        for worker in workers.values():
            worker.end()
        for worker in workers.values():
            worker.thread.join(timeout=10)
        if conn is not None and not conn.closed:
            conn.close()
    return 0


def _take(conn: psycopg.Connection) -> bool:
    """Is this the reader that reads? Held until the connection closes."""
    with conn.cursor() as cur:
        cur.execute("select pg_try_advisory_lock(%s)", (LOCK,))
        got = cur.fetchone()[0]
    conn.commit()
    return bool(got)


def start_in_background(database_url: str | None = None) -> threading.Event:
    """Start the reader in a thread of this process, as the web app does.
    -> the event that stops it."""
    stop = threading.Event()
    threading.Thread(
        target=run, args=(database_url, EVERY, stop), name="plenum-haystack", daemon=True
    ).start()
    return stop
