"""Keep this node's driver configs the ones Plenum wants (`plenum-node-sync`).

Run on the node, as the user VOLTTRON runs as. Every half minute it asks
Plenum for the node's device configs with the node token; when they differ
from what it stored last time it stores the changed ones in the platform
driver's config store with `vctl`, deletes the ones Plenum withdrew, and
tells Plenum what happened. Binding a point in Plenum is then all it takes
for the node to start polling it: nothing is copied or run by hand.

It only ever asks. Plenum never connects to the node, so a node behind a
firewall or on another network needs HTTPS to Plenum and nothing else.

The same token, URL and CA file as the credential client (PLENUM_URL,
PLENUM_CA_FILE, the token from `token_path()`), plus:

  VOLTTRON_HOME          where the state file and the routes file live
  PLENUM_SYNC_INTERVAL   seconds between asks (30)
  PLENUM_SYNC_RESTART    how the platform driver is handled around an apply:
                         `changes` (default: it is stopped while device
                         configs are stored and started after), `routes`
                         (stored into the running driver, restarted only
                         when the BACnet routes changed) or `never` (stored
                         into the running driver, never restarted). Only
                         `changes` is safe for more than a device or two:
                         see `apply`
  PLENUM_SYNC_STOP_AT    seconds past the minute at which the driver is stopped
                         for an apply (3), or `off` to stop it at once: see
                         `stop_delay`
  PLENUM_SYNC_VCTL       the vctl to run (`vctl`, found on PATH)
  PLENUM_SYNC_VOLTTRON_LOG  VOLTTRON's log, read for the polls its driver
                         skipped, if not the file VOLTTRON was started with
                         (`-l FILE`)
  BACNET_PROXY_STATIC_ROUTES  the routes file, if not $VOLTTRON_HOME/bacnet-routes.json

Standard library only. No config it handles holds a secret: a device that
needs a login carries a `secret://plenum/<name>` reference, which the driver
resolves itself.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from plenum_node_credentials import machine
from plenum_node_credentials.client import CredentialClient, CredentialError
from plenum_node_credentials.volttron_watch import Watch

log = logging.getLogger("plenum-node-sync")

PLATFORM_DRIVER = "platform.driver"
STATE_FILE = "plenum-sync-state.json"
ROUTES_FILE = "bacnet-routes.json"
RESTART_MODES = ("changes", "routes", "never")
# a device path becomes part of a config-store name and a file name, so only
# the characters Plenum itself writes are accepted, and no "." or ".." part
_PART = re.compile(r"^[A-Za-z0-9_\-][A-Za-z0-9_.\-]*$")
MAX_BODY = 256 * 1024 * 1024
VCTL_TIMEOUT = 120.0
# after a stop or a start, how often and how long the driver's status is read
DRIVER_WAIT_TRIES = 10
DRIVER_WAIT_STEP = 1.0
# How long the driver is down for an apply, to pick the moment it is stopped
# (`stop_delay`). Measured on a node storing 46 devices (0.18.9): about 40 s
# from the stop to the start, 0.85 s a device.
STORE_SECONDS = 0.85  # one device: its config, and its registry when it has one already
STOP_START_SECONDS = 4.0  # the stop, the start and the status reads around them
STATUS_INTERVAL = 60.0  # how often the node tells Plenum how its machine is
STOP_AT = 3.0  # seconds past the minute: the minute's publish is out by then


class SyncError(RuntimeError):
    pass


def safe_path(path: object) -> bool:
    return (
        isinstance(path, str)
        and 0 < len(path) <= 512
        and all(_PART.match(part) for part in path.split("/"))
    )


def _digest(*parts: str) -> str:
    h = hashlib.sha256()
    for p in parts:
        h.update(p.encode("utf-8"))
        h.update(b"\0")
    return h.hexdigest()


@dataclass
class State:
    """What this node stored at its last apply."""

    revision: str | None = None
    devices: dict[str, str] = field(default_factory=dict)  # path -> digest of config + registry
    routes: str | None = None  # digest of the routes file

    @classmethod
    def load(cls, path: Path) -> State:
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            return cls(raw.get("revision"), dict(raw.get("devices") or {}), raw.get("routes"))
        except (OSError, ValueError, AttributeError):
            return cls()  # first run, or an unreadable file: store everything again

    def save(self, path: Path) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(
            json.dumps({"revision": self.revision, "devices": self.devices, "routes": self.routes}),
            encoding="utf-8",
        )
        os.replace(tmp, path)


@dataclass
class Plan:
    store: list[dict] = field(default_factory=list)  # devices to store, as Plenum sent them
    delete: list[str] = field(default_factory=list)
    routes: dict[str, str] | None = None  # the routes to write, when they changed
    refused: list[str] = field(default_factory=list)  # paths this node will not use

    @property
    def empty(self) -> bool:
        return not (self.store or self.delete or self.routes is not None)


def plan(doc: dict, state: State) -> Plan:
    """What has to change on the node for it to hold `doc`."""
    p = Plan()
    wanted: dict[str, str] = {}
    for d in doc.get("devices") or []:
        path = d.get("path") if isinstance(d, dict) else None
        if not safe_path(path) or not isinstance(d.get("config"), dict):
            p.refused.append(str(path)[:200])
            continue
        registry = d.get("registry_csv")
        if not isinstance(registry, str):
            p.refused.append(path)
            continue
        wanted[path] = _digest(json.dumps(d["config"], sort_keys=True), registry)
        if state.devices.get(path) != wanted[path]:
            p.store.append(d)
    p.delete = sorted(path for path in state.devices if path not in wanted and safe_path(path))
    routes = doc.get("routes") or {}
    if not isinstance(routes, dict):
        routes = {}
    routes = {str(k): str(v) for k, v in sorted(routes.items())}
    if _digest(json.dumps(routes, sort_keys=True)) != state.routes:
        p.routes = routes
    return p


def _why(r: subprocess.CompletedProcess) -> str:
    """The line of a failed vctl's output that says what went wrong. Its last
    line is often a second error raised while Python shuts down; the first
    line that names an exception is the cause."""
    lines = [ln.strip() for ln in (r.stderr or r.stdout or "").splitlines() if ln.strip()]
    named = [ln for ln in lines if re.match(r"^[A-Za-z_.]*(Error|Exception)\b", ln)]
    return (named[0] if named else lines[-1] if lines else "no output")[:300]


class Vctl:
    """The few `vctl` commands a sync needs. Arguments are passed as a list:
    nothing Plenum sends is ever read by a shell."""

    def __init__(self, exe: str = "vctl", timeout: float = VCTL_TIMEOUT, cwd: str | None = None):
        self.exe = exe
        self.timeout = timeout
        # vctl opens a log file in the directory it is started from. A service
        # starts in "/", where it cannot write, and then every vctl call
        # fails before doing anything. VOLTTRON_HOME is always writable.
        self.cwd = cwd
        # the last stop and start of the driver done here, for Plenum to tell
        # them from a restart it did not ask for (0.48.2)
        self.own_restart: tuple[float, float] | None = None
        self._stopped_at: float | None = None

    def _run(self, *args: str) -> subprocess.CompletedProcess:
        try:
            return subprocess.run(  # noqa: S603 - a fixed program, list arguments, no shell
                [self.exe, *args],
                capture_output=True,
                text=True,
                timeout=self.timeout,
                cwd=self.cwd,
            )
        except FileNotFoundError as exc:
            raise SyncError(f"{self.exe} not found: is VOLTTRON's venv on PATH?") from exc
        except subprocess.TimeoutExpired as exc:
            raise SyncError(f"vctl {' '.join(args[:3])} timed out") from exc

    def _check(self, *args: str) -> None:
        r = self._run(*args)
        if r.returncode != 0:
            raise SyncError(f"vctl {' '.join(args[:4])}: {_why(r)}")

    def store(self, name: str, file: Path, kind: str) -> None:
        self._check("config", "store", PLATFORM_DRIVER, name, str(file), f"--{kind}")

    def names(self) -> list[str] | None:
        """Every name in the platform driver's config store, or None when
        the list could not be read."""
        r = self._run("config", "list", PLATFORM_DRIVER)
        if r.returncode != 0:
            return None
        return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]

    def device_paths(self) -> list[str]:
        """The device paths the store holds a config for. Raises when the
        store cannot be listed: "could not look" is not "nothing there"."""
        r = self._run("config", "list", PLATFORM_DRIVER)
        if r.returncode != 0:
            raise SyncError(f"vctl config list {PLATFORM_DRIVER}: {_why(r)}")
        names = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
        return sorted(n[len("devices/") :] for n in names if n.startswith("devices/"))

    def delete(self, name: str) -> None:
        r = self._run("config", "delete", PLATFORM_DRIVER, name)
        if r.returncode == 0:
            return
        # deleting what is already gone is the wanted end state: go by the
        # store's own list, not by the wording of an error
        names = self.names()
        if names is not None and name not in names:
            return
        raise SyncError(f"vctl config delete {name}: {_why(r)}")

    def _driver_running(self) -> bool:
        r = self._run("status")
        line = next((ln for ln in r.stdout.splitlines() if PLATFORM_DRIVER in ln), "")
        return "running" in line

    def _wait_driver(self, running: bool) -> bool:
        for _ in range(DRIVER_WAIT_TRIES):
            if self._driver_running() == running:
                return True
            time.sleep(DRIVER_WAIT_STEP)
        return False

    def stop_driver(self) -> None:
        """Stop the platform driver and see that it stopped. Raises when it
        is still running: storing into a running driver is what this is for
        avoiding."""
        self._stopped_at = time.time()
        try:
            self._run("stop", "--tag", "driver")
        except SyncError as exc:
            log.warning("%s (checking status)", exc)
        if not self._wait_driver(running=False):
            raise SyncError("the platform driver did not stop")

    def start_driver(self) -> None:
        begun = self._stopped_at or time.time()
        try:
            self._run("start", "--tag", "driver")
        except SyncError as exc:
            log.warning("%s (checking status)", exc)
        running = self._wait_driver(running=True)
        self.own_restart = (begun, time.time())
        if not running:
            raise SyncError("the platform driver is not running after its start")


def stop_delay(second: float, down_for: float, at: float = STOP_AT) -> float:
    """How long to wait before stopping the driver, so the stop costs as few
    samples as it can. `second` is the time now, in seconds past the minute;
    `down_for` is how long the driver will be down.

    The platform driver publishes a device's values on the minute and, after
    a start, publishes nothing until the second minute boundary: it polls
    from the next boundary and publishes one interval later
    (`start_all_datetime` in its poll scheduler). So a driver stopped in one
    minute and started in the same minute misses one publish, and each
    boundary it is down across is one more. Stopping just after a boundary
    gives the store the whole minute; stopping late in a minute spends a
    boundary on a store that would have fitted (46 devices stopped at :4x
    cost two samples in 0.18.9, not one).

    Returns 0 when waiting would not save a boundary. This holds for poll
    intervals of whole minutes, which is how Plenum's tuning profiles are
    made; for a shorter interval the wait neither helps nor costs a sample."""
    second %= 60.0
    if second < at:
        return at - second  # the boundary's own publish may still be going out
    crossed_now = int((second + down_for) // 60)
    crossed_at_best = int((at + down_for) // 60)
    return 0.0 if crossed_now <= crossed_at_best else 60.0 - second + at


def _second() -> float:
    """Seconds past the minute, now."""
    return time.time() % 60.0


def _pause(seconds: float) -> None:
    time.sleep(seconds)


PROXY = "protocol_proxy[.]proxy"  # the brackets keep pkill from matching itself
PROXY_WAIT_TRIES = 10
PROXY_WAIT_STEP = 0.5


def _proxy_running() -> bool:
    r = subprocess.run(["pgrep", "-f", PROXY], capture_output=True, timeout=15)  # noqa: S603, S607
    return r.returncode == 0


def _stop_bacnet_proxy() -> None:
    """Stop the BACnet proxy, and see that it is gone. Only while the driver
    is stopped (0.47.0).

    The proxy is a process the driver starts when it loads its first BACnet
    device. It outlives a driver restart, and one left from before splits
    the replies with the new one, so it has to go. But the driver
    (protocol-proxy 2.0.0rc3) starts a proxy once and never looks at it
    again: stopped after the driver has started, the new proxy can be the
    one that is hit, and then no BACnet device is read until the driver's
    next restart, with nothing said anywhere."""
    try:
        subprocess.run(["pkill", "-f", PROXY], capture_output=True, timeout=15)  # noqa: S603, S607
        for _ in range(PROXY_WAIT_TRIES):
            if not _proxy_running():
                return
            time.sleep(PROXY_WAIT_STEP)
        subprocess.run(  # noqa: S603, S607
            ["pkill", "-KILL", "-f", PROXY], capture_output=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


def _write_routes(p: Plan, state: State, routes_file: Path) -> bool:
    if p.routes is None:
        return False
    text = json.dumps(p.routes, indent=2) + "\n"
    tmp = routes_file.with_suffix(".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, routes_file)
    state.routes = _digest(json.dumps(p.routes, sort_keys=True))
    return True


def apply(
    p: Plan,
    state: State,
    vctl: Vctl,
    routes_file: Path,
    restart: str = "changes",
    stop_at: float | None = None,
) -> tuple[list[str], list[str], str | None]:
    """Carry out `p`, updating `state` as each device lands so a failure
    part-way is picked up where it stopped. Returns the paths stored, the
    paths deleted and the first error (None when all of it went through).

    With `restart="changes"` no device config is stored into a running
    driver. The platform driver (volttron-platform-driver 2.0.0rc9) builds a
    whole new poll schedule for each device it is given while running and
    keeps the old ones, so the k-th device of a batch leaves every device
    polled k times over; forty devices stopped a node's sampling for three
    minutes (0.18.9). So:

      1. the registry of a device the node does not hold yet is stored while
         the driver runs: no device config names it, so the driver is not told;
      2. the driver is stopped and then its BACnet proxy, the device configs,
         the registries of devices it already polls and the deletes go in,
         and the driver is started again.

    Sampling pauses for step 2 only, and the driver is started again whatever
    happened in it. With `stop_at` (seconds past the minute) and a node that
    is already polling, step 2 waits, under a minute, for the moment that
    costs the fewest samples (`stop_delay`). The other modes store into the
    running driver."""
    stored: list[str] = []
    deleted: list[str] = []
    error: str | None = None
    routes_changed = False
    stopped = False
    held = restart == "changes"
    work = Path(tempfile.mkdtemp(prefix="plenum-sync-"))
    files: dict[str, tuple[Path, Path]] = {}
    try:
        routes_changed = _write_routes(p, state, routes_file)
        for i, d in enumerate(p.store):
            reg = work / f"{i}.csv"
            cfg = work / f"{i}.json"
            reg.write_text(d["registry_csv"], encoding="utf-8")
            cfg.write_text(json.dumps(d["config"], indent=2) + "\n", encoding="utf-8")
            files[d["path"]] = (reg, cfg)
        early: set[str] = set()
        if held:
            for d in p.store:
                path = d["path"]
                if path not in state.devices:
                    vctl.store(f"registry/{path}.csv", files[path][0], "csv")
                    early.add(path)
            if p.store or p.delete or routes_changed:
                if stop_at is not None and state.devices:
                    down_for = STOP_START_SECONDS + STORE_SECONDS * (len(p.store) + len(p.delete))
                    wait = stop_delay(_second(), down_for, stop_at)
                    if wait > 0:
                        log.info(
                            "stopping the driver in %.0f s, just after the minute "
                            "(about %.0f s of storing)",
                            wait,
                            down_for,
                        )
                        _pause(wait)
                stopped = True  # from here the driver is started again, whatever happens
                vctl.stop_driver()
                _stop_bacnet_proxy()  # now, never after the start: see there
        for d in p.store:
            path = d["path"]
            reg, cfg = files[path]
            # the registry first: the device config names it
            if path not in early:
                vctl.store(f"registry/{path}.csv", reg, "csv")
            vctl.store(f"devices/{path}", cfg, "json")
            state.devices[path] = _digest(
                json.dumps(d["config"], sort_keys=True), d["registry_csv"]
            )
            stored.append(path)
        for path in p.delete:
            vctl.delete(f"devices/{path}")
            vctl.delete(f"registry/{path}.csv")
            state.devices.pop(path, None)
            deleted.append(path)
    except (SyncError, OSError) as exc:
        error = str(exc)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    changed = bool(stored or deleted or routes_changed)
    try:
        if held and stopped:
            # also when the stop itself failed: a driver left stopped samples
            # nothing
            vctl.start_driver()
        elif restart == "routes" and routes_changed:
            try:
                vctl.stop_driver()
                _stop_bacnet_proxy()
            finally:
                vctl.start_driver()
    except SyncError as exc:
        error = error or str(exc)
    if not held and changed and len(stored) > 2:
        log.warning(
            "%d device configs stored into a running driver (PLENUM_SYNC_RESTART=%s): "
            "restart it, or it polls each device more than once",
            len(stored),
            restart,
        )
    if p.refused and error is None:
        error = f"{len(p.refused)} device path(s) refused as unsafe: {', '.join(p.refused[:3])}"
    return stored, deleted, error


class Plenum:
    """The two calls a node makes, with the credential client's URL, token
    and trust settings."""

    def __init__(self, client: CredentialClient):
        self._c = client

    def _call(
        self, method: str, query: str = "", body: dict | None = None, path: str = "config"
    ) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            f"{self._c.base}/api/node/{path}{query}",
            data=data,
            method=method,
            headers={
                "Authorization": f"Bearer {self._c._token}",
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if data else {}),
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=60, context=self._c._ctx) as resp:
                return json.loads(resp.read(MAX_BODY).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise SyncError(
                    "Plenum refused this node's token (revoked, or not this node's)"
                ) from None
            raise SyncError(f"Plenum answered {exc.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise SyncError(f"could not reach Plenum: {exc}") from None

    def config(self, have: str | None) -> dict:
        q = f"?have={urllib.parse.quote(have)}" if have else ""
        return self._call("GET", q)

    def report(self, revision: str, stored: list[str], deleted: list[str], error: str | None):
        return self._call(
            "POST",
            body={"revision": revision, "stored": stored, "deleted": deleted, "error": error},
        )

    def status(self, version: str, figures: dict, volttron: dict | None = None) -> dict:
        """This node's own machine and the version of Plenum's packages on it,
        for Plenum's Diagnostics page (0.24.0), and how its VOLTTRON is doing
        (0.48.2; an older Plenum passes over it)."""
        body: dict = {"version": version, "machine": figures}
        if volttron is not None:
            body["volttron"] = volttron
        return self._call("POST", body=body, path="status")


def report_status(plenum: Plenum, watch: Watch | None = None) -> str | None:
    """Tell Plenum how this machine is. Returns why it could not, or None.
    Never raises: the node's work does not depend on it, and a Plenum older
    than 0.24.0 has nowhere to put it."""
    from plenum_node_credentials import __version__

    try:
        plenum.status(__version__, machine.read(), watch.read() if watch else None)
    except SyncError as exc:
        return str(exc)
    if watch:
        watch.sent()
    return None


def sync_once(
    plenum: Plenum,
    vctl: Vctl,
    state_file: Path,
    routes_file: Path,
    restart: str = "changes",
    dry_run: bool = False,
    stop_at: float | None = None,
) -> str:
    """One ask and, if needed, one apply. Returns a line saying what happened."""
    state = State.load(state_file)
    if not state_file.exists():
        # first run: whatever the store already holds counts as this node's,
        # so a device Plenum no longer wants is deleted and the rest is
        # stored again. Plenum owns the platform driver's devices.
        state.devices = {path: "" for path in vctl.device_paths() if safe_path(path)}
        if state.devices:
            log.info("first run: %d device config(s) already in the store", len(state.devices))
    doc = plenum.config(state.revision)
    if doc.get("unchanged"):
        return "current"
    revision = doc.get("revision")
    if not isinstance(revision, str):
        raise SyncError("Plenum's answer has no revision")
    p = plan(doc, state)
    if dry_run:
        for d in p.store:
            log.info("would store %s", d["path"])
        for path in p.delete:
            log.info("would delete %s", path)
        return (
            f"would store {len(p.store)}, delete {len(p.delete)}"
            f"{', write routes' if p.routes is not None else ''} (revision {revision[:8]})"
        )
    stored, deleted, error = apply(p, state, vctl, routes_file, restart, stop_at)
    if error is None:
        state.revision = revision
    state.save(state_file)
    try:
        plenum.report(revision, stored, deleted, error)
    except SyncError as exc:  # the apply stands; Plenum hears at the next change
        log.warning("applied, but could not report: %s", exc)
    if error:
        raise SyncError(error)
    return f"stored {len(stored)}, deleted {len(deleted)} (revision {revision[:8]})"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="plenum-node-sync",
        description="Keep this node's VOLTTRON driver configs the ones Plenum wants.",
    )
    ap.add_argument("--once", action="store_true", help="ask once, apply, and exit")
    ap.add_argument("--dry-run", action="store_true", help="say what would change; change nothing")
    ap.add_argument("--verbose", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    home = os.environ.get("VOLTTRON_HOME")
    if not home:
        log.error("set VOLTTRON_HOME")
        return 2
    restart = os.environ.get("PLENUM_SYNC_RESTART", "changes")
    if restart not in RESTART_MODES:
        log.error("PLENUM_SYNC_RESTART is one of %s", ", ".join(RESTART_MODES))
        return 2
    stop_at: float | None = STOP_AT
    raw = os.environ.get("PLENUM_SYNC_STOP_AT", "").strip().lower()
    if raw == "off":
        stop_at = None
    elif raw:
        try:
            stop_at = float(raw)
        except ValueError:
            stop_at = -1.0
        if not 0 <= stop_at < 60:
            log.error("PLENUM_SYNC_STOP_AT is seconds past the minute (0 to 59), or off")
            return 2
    try:
        interval = max(5.0, float(os.environ.get("PLENUM_SYNC_INTERVAL", "30")))
        plenum = Plenum(CredentialClient.from_environment())
    except (CredentialError, ValueError) as exc:
        log.error("%s", exc)
        return 2
    vctl = Vctl(os.environ.get("PLENUM_SYNC_VCTL", "vctl"), cwd=home)
    watch = Watch(home, os.environ.get("PLENUM_SYNC_VOLTTRON_LOG") or None)
    state_file = Path(home) / STATE_FILE
    routes_file = Path(os.environ.get("BACNET_PROXY_STATIC_ROUTES") or Path(home) / ROUTES_FILE)
    last = None
    status_at = 0.0  # when this node last told Plenum how its machine is
    status_said: str | None = None
    while True:
        if not args.dry_run and time.monotonic() - status_at >= STATUS_INTERVAL:
            status_at = time.monotonic()
            watch.own_restart = vctl.own_restart
            why = report_status(plenum, watch)
            if why != status_said and why:
                log.info("could not report this machine to Plenum: %s", why)
            status_said = why
        try:
            what = sync_once(plenum, vctl, state_file, routes_file, restart, args.dry_run, stop_at)
            if what != last or what != "current":
                log.info("%s", what)
            last = what
            failed = False
        except SyncError as exc:
            if str(exc) != last:
                log.error("%s", exc)
            last = str(exc)
            failed = True
        if args.once or args.dry_run:
            return 1 if failed else 0
        time.sleep(interval)


if __name__ == "__main__":
    sys.exit(main())
