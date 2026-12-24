"""What VOLTTRON on this node is doing, for Plenum's Diagnostics page (0.48.2).

Two things, both read from outside VOLTTRON so that looking never adds to
its load and still works when its message bus does not:

- **its processes**, from `/proc`: the platform, the agents it started and
  the protocol proxies the driver started, each with which process it is, so
  that Plenum can tell a restart from the same process still running;
- **the polls its driver skipped**, from its log. The platform driver
  (`volttron-platform-driver` 2.0.0rc9, `poll_scheduler.py`) writes one
  warning for each poll it lets go because it is running late. It is the
  only place that says so: the driver goes on publishing a device's last
  values on time for three poll intervals, so the readings look punctual.

Standard library only. Nothing here raises: what cannot be read is left out
with the reason.
"""

from __future__ import annotations

import os
import re
import time
from importlib import metadata
from pathlib import Path

DRIVER = "platform.driver"
SKIPPED = b"Skipping polls from "  # the driver's words, one line a poll
CHUNK = 1024 * 1024
LATE_START = 120.0
MOST_A_READ = 64 * CHUNK  # a log growing faster than this a minute is not read through
_PROXY = re.compile(r"protocol_proxy\.protocol\.([A-Za-z0-9_]+)")


def _read(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


def _same(a: str, b: str) -> bool:
    return os.path.realpath(a) == os.path.realpath(b)


class _Process:
    def __init__(self, pid: int, proc: str):
        self.pid = pid
        stat = _read(f"{proc}/{pid}/stat").decode("utf-8", "replace")
        # the name is in brackets and may hold spaces and brackets of its own
        rest = stat[stat.rindex(")") + 2 :].split()
        self.state = rest[0]
        self.parent = int(rest[1])
        self.ticks = int(rest[19])  # when it started, in clock ticks since boot
        raw = _read(f"{proc}/{pid}/cmdline").decode("utf-8", "replace")
        self.args = [a for a in raw.split("\0") if a]

    def environ(self, proc: str) -> dict[str, str]:
        """Only the names looked for: an agent's environment holds its keys."""
        try:
            raw = _read(f"{proc}/{self.pid}/environ").decode("utf-8", "replace")
        except OSError:  # another user's process
            return {}
        out = {}
        for item in raw.split("\0"):
            name, _, value = item.partition("=")
            if name in ("AGENT_VIP_IDENTITY", "VOLTTRON_HOME"):
                out[name] = value
        return out


def _processes(proc: str) -> list[_Process]:
    out = []
    for name in os.listdir(proc):
        if name.isdigit():
            try:
                p = _Process(int(name), proc)
            except (OSError, ValueError, IndexError):
                continue  # it ended while we looked
            if p.args and p.state != "Z":
                out.append(p)
    return out


def _is_platform(p: _Process) -> bool:
    return any(os.path.basename(a) == "volttron" for a in p.args[:2])


def _log_path(p: _Process, proc: str) -> str | None:
    """The file the platform was told to log to (`-l FILE`)."""
    for i, a in enumerate(p.args):
        path = None
        if a in ("-l", "--log") and i + 1 < len(p.args):
            path = p.args[i + 1]
        elif a.startswith("--log="):
            path = a[len("--log=") :]
        if path:
            if not os.path.isabs(path):
                try:
                    path = os.path.join(os.readlink(f"{proc}/{p.pid}/cwd"), path)
                except OSError:
                    return None
            return path
    return None


class LogTail:
    """Counts the skipped polls written to a log since the last read. It
    starts at the log's end, and follows it when it is rotated or emptied."""

    def __init__(self) -> None:
        self.path: str | None = None
        self._file = None
        self._part = b""

    def _open(self, path: str, at_end: bool) -> None:
        self.close()
        self._file = open(path, "rb")  # noqa: SIM115 - held open between reads
        if at_end:
            self._file.seek(0, os.SEEK_END)
        self.path = path

    def close(self) -> None:
        if self._file:
            self._file.close()
        self._file, self._part = None, b""

    def _count(self) -> int:
        n = read = 0
        while chunk := self._file.read(CHUNK):
            read += len(chunk)
            text = self._part + chunk
            n += text.count(SKIPPED)
            # what could be the start of the words, cut by the end of the chunk
            tail = text[-(len(SKIPPED) - 1) :]
            self._part = tail
            if read >= MOST_A_READ:
                self._file.seek(0, os.SEEK_END)
                self._part = b""
                break
        return n

    def read(self, path: str) -> int | None:
        """Skipped polls since the last read; None on the first read of a
        log, which only finds its end. Raises OSError when it cannot be read."""
        if self._file is None or self.path != path:
            self._open(path, at_end=True)
            return None
        now = os.stat(path)
        if now.st_size < self._file.tell() and now.st_ino == os.fstat(self._file.fileno()).st_ino:
            self._file.seek(0)  # emptied in place
            self._part = b""
        n = self._count()
        if now.st_ino != os.fstat(self._file.fileno()).st_ino:  # rotated: the rest, then the new
            self._open(path, at_end=False)
            n += self._count()
        return n


def _version(package: str) -> str | None:
    try:
        return metadata.version(package)
    except metadata.PackageNotFoundError:
        return None


class Watch:
    """One a service. `read()` is what goes to Plenum; `sent()` says it arrived."""

    def __init__(self, home: str, log: str | None = None, proc: str = "/proc"):
        self.home = home
        self.log = log
        self.proc = proc
        self._tail = LogTail()
        self._skipped: int | None = None  # since the last report Plenum took
        # when plenum-node-sync last stopped and started the driver, as it does
        # to store new settings: (before the stop, after the start)
        self.own_restart: tuple[float, float] | None = None

    def _services(self) -> tuple[list[dict], str | None]:
        """The processes, and the log file the platform writes."""
        found = _processes(self.proc)
        platform = None
        for p in sorted(found, key=lambda p: p.ticks):
            if _is_platform(p):
                home = p.environ(self.proc).get("VOLTTRON_HOME")
                if home is None or _same(home, self.home):
                    platform = p
                    break
        if platform is None:
            return [], None
        up = float(_read(f"{self.proc}/uptime").split()[0])
        tick = os.sysconf("SC_CLK_TCK")
        now = time.time()

        def one(name: str, p: _Process) -> dict:
            up_s = max(0.0, up - p.ticks / tick)
            out = {"name": name, "id": f"{p.pid}:{p.ticks}", "up_s": round(up_s, 1)}
            if name == DRIVER and self.own_restart:
                before, after = self.own_restart
                # vctl can give up waiting and the start still come, a little later
                if before - 2 <= now - up_s <= after + LATE_START:
                    out["by_plenum"] = True
            return out

        services = [one("platform", platform)]
        driver = None
        for p in found:
            if p.parent == platform.pid:
                name = p.environ(self.proc).get("AGENT_VIP_IDENTITY")
                if name:
                    services.append(one(name, p))
                    if name == DRIVER:
                        driver = p.pid
        seen = set()
        for p in sorted(found, key=lambda p: p.ticks):
            if driver is not None and p.parent == driver:
                kind = _PROXY.search(" ".join(p.args))
                if kind and kind.group(1) not in seen:
                    seen.add(kind.group(1))
                    services.append(one(f"proxy:{kind.group(1)}", p))
        return services, _log_path(platform, self.proc)

    def _installed(self) -> list[str]:
        try:
            return sorted(p.name for p in (Path(self.home) / "agents").iterdir() if p.is_dir())
        except OSError:
            return []

    def read(self) -> dict:
        out: dict = {
            "version": _version("volttron"),
            "driver_version": _version("volttron-platform-driver"),
        }
        path = None
        try:
            out["services"], path = self._services()
            out["installed"] = self._installed()
        except (OSError, ValueError) as exc:
            out["services_error"] = f"cannot read this machine's processes: {exc}"
        path = self.log or path
        # the platform is down: there is no telling its log, keep the one known
        path = path or self._tail.path
        if path is None:
            out["log_error"] = "VOLTTRON is not started with a log file (-l FILE)"
        else:
            try:
                got = self._tail.read(path)
                if got is not None:
                    self._skipped = (self._skipped or 0) + got
            except OSError as exc:
                self._tail.close()
                out["log_error"] = f"cannot read {path}: {exc.strerror or exc}"
        if self._skipped is not None:
            out["skipped"] = self._skipped
        return out

    def sent(self) -> None:
        self._skipped = None
