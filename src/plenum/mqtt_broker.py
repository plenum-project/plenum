"""Running Plenum's own MQTT broker (0.32.0; docs/data-integration.md).

The broker is a standard Mosquitto, a program on the Plenum host. This file
is what runs it: one thread of the web app (or `plenum mqtt broker run`)
that, every few seconds, reads what a person set (`ops.broker.run_config`),
writes the broker's three files, starts it when it should run and is not,
tells it to read its logins again when they changed, starts it anew when
where it listens changed, and stops it when it is switched off. It reads
the broker's own log for who connected and who left.

Nothing here decides who may log in or publish what: that is `ops.broker`,
and the files are written from it.

One part of Plenum runs the broker for a database, the one that holds a
Postgres advisory lock, as with the listener (`mqtt_listener.LOCK`).
"""

from __future__ import annotations

import datetime as dt
import getpass
import logging
import os
import re
import shutil
import signal
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg

from plenum.db import connect
from plenum.ops import broker

log = logging.getLogger("plenum.broker")

EVERY = 5.0
LOCK = 0x706C6D62  # "plmb"
WAIT = 30.0
DIR_VAR = "PLENUM_BROKER_DIR"
BINARY_VAR = "PLENUM_MOSQUITTO"
_SBIN = "/usr/sbin:/usr/local/sbin:/opt/homebrew/sbin:/opt/homebrew/opt/mosquitto/sbin"

# the broker's log, as Mosquitto 2 writes it
_CONNECTED = re.compile(
    r"New client connected from (?P<address>\S+?)(?::\d+)? as (?P<client>.+?) "
    r"\(.*?u'(?P<user>[^']*)'\)"
)
_GONE = re.compile(
    r"Client (?P<client>.+?) (?:disconnected|closed its connection|has exceeded timeout"
    r"|already connected)"
)


def broker_dir() -> Path:
    """PLENUM_BROKER_DIR, else ~/.plenum/broker for the user running Plenum."""
    return Path(os.environ.get(DIR_VAR) or Path.home() / ".plenum" / "broker")


def find_binary() -> str | None:
    """The Mosquitto on this host: PLENUM_MOSQUITTO, else where it is installed."""
    named = os.environ.get(BINARY_VAR)
    if named:
        return named if Path(named).is_file() else None
    return shutil.which("mosquitto") or shutil.which("mosquitto", path=_SBIN)


def version(binary: str) -> str | None:
    try:
        out = subprocess.run(  # noqa: S603 - the broker's own binary, asked what it is
            [binary, "-h"], capture_output=True, text=True, timeout=5, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"mosquitto version (\S+)", out.stdout + out.stderr)
    return found.group(1) if found else None


def conf_text(cfg: broker.RunConfig, where: Path) -> str:
    """The broker's settings file. Devices connect on `port`, from anywhere;
    Plenum's own listener on `local_port`, from this host only. Nobody gets in
    without a login, and a login does only what the topic rules allow."""
    lines = [
        "# Written by Plenum. Do not edit: it is written again.",
        "per_listener_settings false",
        "allow_anonymous false",
        f"password_file {where / 'passwd'}",
        f"acl_file {where / 'acl'}",
        "persistence true",
        f"persistence_location {where / 'data'}/",
        "autosave_interval 60",
        "log_dest stderr",
        "log_type error",
        "log_type warning",
        "log_type notice",
        "connection_messages true",
        "log_timestamp false",
        f"pid_file {where / 'mosquitto.pid'}",
    ]
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        lines.append(
            f"user {getpass.getuser()}"
        )  # else it changes to a user that cannot read these
    lines += ["", f"listener {cfg.local_port} 127.0.0.1", "", f"listener {cfg.port}"]
    if cfg.cert_file and cfg.key_file:
        lines += [f"certfile {cfg.cert_file}", f"keyfile {cfg.key_file}"]
    return "\n".join(lines) + "\n"


def kept_out(line: str | None, where: Path) -> str:
    """What to add to the reason when Mosquitto says it cannot open a file
    Plenum has just written and can read itself: then the host keeps
    Mosquitto to its own folders (an AppArmor profile, on newer Ubuntu), and
    one rule lets it into Plenum's."""
    if not line or "unable to open" not in line.lower():
        return ""
    return (
        f". Plenum wrote that file and can read it, so the host is keeping Mosquitto "
        f"out of {where}: on Ubuntu, an AppArmor profile limits it to its own folders. "
        f"Add the line 'owner {where}/** rwk,' to /etc/apparmor.d/local/mosquitto and "
        f"run 'sudo apparmor_parser -r /etc/apparmor.d/mosquitto' (runbook 8.12)"
    )


def _write(path: Path, text: str) -> bool:
    """Write a file only this user reads. -> it changed."""
    if path.is_file() and path.read_text() == text:
        return False
    tmp = path.with_name(path.name + ".new")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)
    return True


class Runner:
    """The broker's process, and what its log said about who is connected."""

    def __init__(self, where: Path | None = None) -> None:
        self.where = where or broker_dir()
        self.proc: subprocess.Popen | None = None
        self.listeners: tuple | None = None
        self.error: str | None = None
        self.version: str | None = None
        self.last_line: str | None = None
        self._lock = threading.Lock()
        self._clients: dict[str, tuple[str, str]] = {}  # client name -> (login, address)
        self._seen: dict[str, dict[str, Any]] = {}  # login -> {address, at}

    # --- the log -----------------------------------------------------------------------

    def _read(self, proc: subprocess.Popen) -> None:
        for raw in proc.stderr:  # ends when the broker does
            line = raw.strip()
            if line:
                self.heard(line)

    def heard(self, line: str) -> None:
        """One line of the broker's log."""
        now = dt.datetime.now(dt.UTC).isoformat()
        with self._lock:
            self.last_line = line
            found = _CONNECTED.search(line)
            if found:
                user = found["user"]
                self._clients[found["client"]] = (user, found["address"])
                self._seen[user] = {"address": found["address"], "at": now}
                return
            found = _GONE.search(line)
            if found and found["client"] in self._clients:
                user, address = self._clients.pop(found["client"])
                self._seen[user] = {"address": address, "at": now}

    def clients(self) -> dict[str, Any]:
        """By login: is it connected, how many times, from where, and when it
        last came or went."""
        with self._lock:
            out = {
                user: {"connected": False, "clients": 0, **seen}
                for user, seen in self._seen.items()
            }
            for user, _address in self._clients.values():
                out.setdefault(user, {"connected": False, "clients": 0})
                out[user]["connected"] = True
                out[user]["clients"] += 1
        return out

    # --- the process -------------------------------------------------------------------

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def _stray(self) -> None:
        """A broker left by a Plenum that was killed holds the ports: end it."""
        pid_file = self.where / "mosquitto.pid"
        try:
            pid = int(pid_file.read_text().strip())
            cmdline = Path(f"/proc/{pid}/cmdline").read_bytes().decode(errors="replace")
        except (OSError, ValueError):
            return
        if "mosquitto" in cmdline and str(self.where) in cmdline:
            try:
                os.kill(pid, signal.SIGTERM)
                for _ in range(30):
                    os.kill(pid, 0)
                    threading.Event().wait(0.1)
            except OSError:
                pass

    def start(self, binary: str, cfg: broker.RunConfig) -> None:
        self._stray()
        with self._lock:
            self._clients.clear()
        self.proc = subprocess.Popen(  # noqa: S603 - the broker, with the settings written above
            [binary, "-c", str(self.where / "mosquitto.conf")],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
        )
        self.listeners = cfg.listeners()
        threading.Thread(
            target=self._read, args=(self.proc,), name="plenum-broker-log", daemon=True
        ).start()
        log.info("broker started on port %s (pid %s)", cfg.port, self.proc.pid)

    def stop(self) -> None:
        proc, self.proc = self.proc, None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            log.info("broker stopped")
        with self._lock:
            self._clients.clear()

    def step(self, cfg: broker.RunConfig) -> None:
        """Bring the broker to what was set."""
        if not cfg.enabled:
            self.stop()
            self.error = None
            return
        if cfg.problem:
            self.stop()
            self.error = cfg.problem
            return
        binary = find_binary()
        if binary is None:
            self.stop()
            self.error = (
                "Mosquitto is not installed on the Plenum host. Install its package "
                "(mosquitto), and Plenum starts it within seconds"
            )
            return
        self.version = self.version or version(binary)
        self.where.mkdir(parents=True, exist_ok=True)
        os.chmod(self.where, 0o700)
        (self.where / "data").mkdir(exist_ok=True)
        logins = _write(self.where / "passwd", cfg.passwd)
        logins = _write(self.where / "acl", cfg.acl) or logins
        _write(self.where / "mosquitto.conf", conf_text(cfg, self.where))
        if self.running() and self.listeners != cfg.listeners():
            self.stop()  # where it listens changed: only a new start takes that up
        if self.proc is not None and self.proc.poll() is not None:
            # it ended by itself: a port in use, a certificate it cannot read
            self.error = f"the broker stopped: {self.last_line or 'no reason given'}"
            self.error += kept_out(self.last_line, self.where)
            log.warning(self.error)
            self.proc = None
            return  # tried again at the next turn
        if not self.running():
            try:
                self.start(binary, cfg)
            except OSError as exc:
                self.error = f"the broker could not be started: {exc}"
                return
            self.error = None
        elif logins:
            self.proc.send_signal(signal.SIGHUP)  # read the logins and the topic rules again
            log.info("broker told to read its logins again")
            self.error = None
        else:
            self.error = None


def run(
    database_url: str | None = None,
    every: float = EVERY,
    stop: threading.Event | None = None,
    where: Path | None = None,
) -> int:
    """Run the broker until stopped. Only one part of Plenum runs it for a
    database (`LOCK`): another waits, and takes over when the first is gone."""
    stop = stop or threading.Event()
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
    runner = Runner(where)
    conn: psycopg.Connection | None = None
    mine = False
    try:
        while not stop.is_set():
            try:
                if conn is None or conn.closed:
                    conn, mine = connect(database_url), False
                if not mine:
                    with conn.cursor() as cur:
                        cur.execute("select pg_try_advisory_lock(%s)", (LOCK,))
                        mine = bool(cur.fetchone()[0])
                    conn.commit()
                    if not mine:
                        stop.wait(WAIT)
                        continue
                runner.step(broker.run_config(conn))
                broker.report(
                    conn, runner.running(), runner.error, runner.version, runner.clients()
                )
            except psycopg.Error as exc:
                # the broker goes on: devices need not notice that Postgres is away.
                # Only the lock is gone, and it is asked for again.
                log.warning("Postgres: %s; the broker runs on as it was", exc)
                try:
                    if conn is not None:
                        conn.close()
                except psycopg.Error:
                    pass
                conn, mine = None, False
            stop.wait(every)
    finally:
        runner.stop()
        if conn is not None and not conn.closed:
            try:
                conn.rollback()
                broker.report(conn, False, "stopped", runner.version, {})
            except psycopg.Error:
                pass
            conn.close()
    return 0


def start_in_background(database_url: str | None = None) -> Callable[[], None]:
    """Run the broker from a thread of this process, as the web app does.
    -> what stops it. That waits for the broker to have ended: a process that
    exits with the thread still running would leave the broker behind."""
    stop = threading.Event()
    thread = threading.Thread(
        target=run, args=(database_url, EVERY, stop), name="plenum-broker", daemon=True
    )
    thread.start()

    def end() -> None:
        stop.set()
        thread.join(timeout=20)

    return end
