"""The node's sync against a stand-in Plenum and a stand-in vctl."""

from __future__ import annotations

import json
import os
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from plenum_node_credentials import CredentialClient
from plenum_node_credentials.sync import (
    Plan,
    Plenum,
    State,
    SyncError,
    Vctl,
    plan,
    safe_path,
    sync_once,
)

TOKEN = "pln_test-token"

# a vctl that keeps the config store as files under $FAKE_STORE and logs every call
FAKE_VCTL = r"""#!%(python)s
import json, os, shutil, sys
from pathlib import Path
store = Path(os.environ["FAKE_STORE"]); store.mkdir(exist_ok=True)
log = store.parent / "vctl.log"
with log.open("a") as f: f.write(json.dumps(sys.argv[1:]) + "\n")
a = sys.argv[1:]
if os.environ.get("FAKE_VCTL_FAIL") and os.environ["FAKE_VCTL_FAIL"] in " ".join(a):
    print("boom", file=sys.stderr); sys.exit(1)
if os.environ.get("FAKE_VCTL_NEEDS_CWD"):
    # the real vctl opens a log file where it is started, and dies if it cannot
    try:
        open("myapp.log", "a").close()
    except OSError as exc:
        print("Traceback (most recent call last):", file=sys.stderr)
        print(f"PermissionError: {exc}", file=sys.stderr)
        print("RuntimeError: greenlet is being finalized", file=sys.stderr)
        sys.exit(1)
key = lambda n: store / n.replace("/", "__")
if a[:2] == ["config", "store"]:
    shutil.copy(a[4], key(a[3]))
elif a[:2] == ["config", "delete"]:
    if not key(a[3]).exists(): sys.exit(1)
    key(a[3]).unlink()
elif a[:2] == ["config", "list"]:
    print("\n".join(sorted(p.name.replace("__", "/") for p in store.iterdir())))
elif a[:1] == ["stop"]:
    if not os.environ.get("FAKE_VCTL_WONT_STOP"):
        (store.parent / "driver-stopped").touch()
elif a[:1] == ["start"]:
    (store.parent / "driver-stopped").unlink(missing_ok=True)
elif a[:1] == ["status"]:
    state = "0" if (store.parent / "driver-stopped").exists() else "running [1]"
    print("a volttron-platform-driver-2.0.0 platform.driver driver 50 " + state)
"""


def device(path, value=1, registry="Volttron Point Name\nZN-T\n"):
    return {
        "path": path,
        "config": {"driver_type": "bacnet", "interval": value},
        "registry_csv": registry,
    }


class FakePlenum:
    def __init__(self):
        self.devices = [device("campus/bldg/VAV_1")]
        self.routes: dict[str, str] = {}
        self.reports: list[dict] = []
        self.statuses: list[dict] = []
        self.knows_status = True  # False: a Plenum older than 0.24.0
        self.asked: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body):
                raw = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                outer.asked.append(self.path)
                if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                    return self._send(403, {"detail": "not allowed"})
                rev = outer.revision()
                if self.path.endswith(f"have={rev}"):
                    return self._send(200, {"node": "n1", "revision": rev, "unchanged": True})
                self._send(
                    200,
                    {
                        "node": "n1",
                        "revision": rev,
                        "unchanged": False,
                        "devices": outer.devices,
                        "routes": outer.routes,
                    },
                )

            def do_POST(self):
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n))
                if self.path.endswith("/api/node/status"):
                    if not outer.knows_status:
                        return self._send(404, {"detail": "Not Found"})
                    if self.headers.get("Authorization") != f"Bearer {TOKEN}":
                        return self._send(403, {"detail": "not allowed"})
                    outer.statuses.append(body)
                    return self._send(200, {"ok": True})
                outer.reports.append(body)
                self._send(200, {"recorded": True})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def revision(self) -> str:
        import hashlib

        return hashlib.sha256(
            json.dumps([self.devices, self.routes], sort_keys=True).encode()
        ).hexdigest()[:32]

    def close(self):
        self.server.shutdown()


@pytest.fixture
def node(tmp_path, monkeypatch):
    exe = tmp_path / "vctl"
    exe.write_text(FAKE_VCTL % {"python": sys.executable})
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("FAKE_STORE", str(tmp_path / "store"))
    fake = FakePlenum()

    class Node:
        plenum = Plenum(CredentialClient(fake.url, TOKEN))
        vctl = Vctl(str(exe))
        state = tmp_path / "state.json"
        routes = tmp_path / "bacnet-routes.json"
        store = tmp_path / "store"
        server = fake

        def sync(self, **kw):
            return sync_once(self.plenum, self.vctl, self.state, self.routes, **kw)

        def stored(self):
            return sorted(p.name.replace("__", "/") for p in self.store.iterdir())

        def calls(self):
            return [json.loads(ln) for ln in (tmp_path / "vctl.log").read_text().splitlines()]

    yield Node()
    fake.close()


def test_a_bound_device_reaches_the_config_store_and_plenum_hears(node):
    assert node.sync().startswith("stored 1, deleted 0")
    assert node.stored() == ["devices/campus/bldg/VAV_1", "registry/campus/bldg/VAV_1.csv"]
    stores = [c[3] for c in node.calls() if c[:2] == ["config", "store"]]
    # the registry first: the device config names it
    assert stores == ["registry/campus/bldg/VAV_1.csv", "devices/campus/bldg/VAV_1"]
    (report,) = node.server.reports
    assert report["stored"] == ["campus/bldg/VAV_1"] and report["error"] is None
    assert report["revision"] == node.server.revision()
    assert any(c[:1] == ["start"] for c in node.calls())


def test_nothing_is_touched_when_the_node_is_current(node):
    node.sync()
    before = len(node.calls())
    assert node.sync() == "current"
    assert len(node.calls()) == before and len(node.server.reports) == 1


def test_only_what_changed_is_stored_and_a_withdrawn_device_is_deleted(node):
    node.server.devices = [device("a/VAV_1"), device("a/VAV_2")]
    node.sync()
    before = len(node.calls())
    node.server.devices = [device("a/VAV_1"), device("a/VAV_3")]
    assert node.sync().startswith("stored 1, deleted 1")
    new = node.calls()[before:]
    assert [c[3] for c in new if c[:2] == ["config", "store"]] == [
        "registry/a/VAV_3.csv",
        "devices/a/VAV_3",
    ]
    assert node.stored() == [
        "devices/a/VAV_1",
        "devices/a/VAV_3",
        "registry/a/VAV_1.csv",
        "registry/a/VAV_3.csv",
    ]
    assert node.server.reports[-1]["deleted"] == ["a/VAV_2"]


def test_a_first_run_takes_over_what_the_store_already_holds(node):
    node.store.mkdir()
    (node.store / "devices__old__GONE").write_text("{}")
    (node.store / "registry__old__GONE.csv").write_text("x")
    assert node.sync().startswith("stored 1, deleted 1")
    assert node.stored() == ["devices/campus/bldg/VAV_1", "registry/campus/bldg/VAV_1.csv"]


def test_a_dry_run_changes_nothing(node):
    assert node.sync(dry_run=True).startswith("would store 1, delete 0")
    assert not node.store.exists() or node.stored() == []
    assert not node.state.exists() and node.server.reports == []


def test_a_failed_store_is_reported_and_tried_again(node, monkeypatch):
    node.server.devices = [device("a/VAV_1"), device("a/VAV_2")]
    monkeypatch.setenv("FAKE_VCTL_FAIL", "devices/a/VAV_2")
    with pytest.raises(SyncError, match="VAV_2"):
        node.sync()
    report = node.server.reports[-1]
    assert report["stored"] == ["a/VAV_1"] and "VAV_2" in report["error"]
    assert State.load(node.state).revision is None  # not current: it asks for everything again
    monkeypatch.delenv("FAKE_VCTL_FAIL")
    assert node.sync().startswith("stored 1, deleted 0")  # only the one that failed
    assert node.server.reports[-1]["error"] is None


def test_routes_are_written_and_restart_can_be_limited_to_them(node):
    node.server.routes = {"1010": "10.0.0.41"}
    node.sync(restart="routes")
    assert json.loads(node.routes.read_text()) == {"1010": "10.0.0.41"}
    assert stat.S_IMODE(node.routes.stat().st_mode) == 0o644
    restarts = sum(1 for c in node.calls() if c[:1] == ["stop"])
    assert restarts == 1
    node.server.devices.append(device("a/VAV_9"))
    node.sync(restart="routes")
    assert sum(1 for c in node.calls() if c[:1] == ["stop"]) == restarts  # routes unchanged


def test_a_revoked_token_is_an_error_not_a_wipe(node):
    node.sync()
    node.plenum = Plenum(CredentialClient(node.server.url, "pln_wrong"))
    with pytest.raises(SyncError, match="refused this node's token"):
        node.sync()
    assert node.stored()  # what was stored stays


@pytest.mark.parametrize(
    "path", ["../etc/passwd", "a/../b", "/abs", "a//b", "a/.hidden", "a b", "a;rm", "", "a/$(x)", 7]
)
def test_an_unsafe_device_path_is_refused(path):
    assert not safe_path(path)
    p = plan({"devices": [{"path": path, "config": {}, "registry_csv": ""}]}, State())
    assert isinstance(p, Plan) and p.store == [] and len(p.refused) == 1


def test_plenum_paths_are_safe():
    for path in ["campus/bldg/VAV_201", "Site/01-SVV-107", "a/b.c/D_e-1"]:
        assert safe_path(path)


def test_vctl_is_started_where_it_can_write_its_log(node, tmp_path, monkeypatch):
    """A service starts in a directory vctl cannot write its log file in; every
    call then fails before doing anything. The sync starts vctl in VOLTTRON_HOME."""
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    monkeypatch.chdir(locked)
    monkeypatch.setenv("FAKE_VCTL_NEEDS_CWD", "1")
    if os.access(locked, os.W_OK):
        pytest.skip("running as a user that can write anywhere")
    with pytest.raises(SyncError, match="PermissionError"):  # the cause, not the last line
        node.sync()
    assert not node.state.exists()  # a first run that could not look records nothing
    home = tmp_path / "home"
    home.mkdir()
    node.vctl = Vctl(node.vctl.exe, cwd=str(home))
    assert node.sync().startswith("stored 1, deleted 0")
    assert (home / "myapp.log").exists()


def test_a_first_run_that_cannot_list_the_store_does_not_skip_the_takeover(node, monkeypatch):
    node.store.mkdir()
    (node.store / "devices__old__GONE").write_text("{}")
    monkeypatch.setenv("FAKE_VCTL_FAIL", "config list")
    with pytest.raises(SyncError, match="config list"):
        node.sync()
    assert not node.state.exists()
    monkeypatch.delenv("FAKE_VCTL_FAIL")
    assert node.sync().startswith("stored 1, deleted 1")  # the takeover still happens


@pytest.mark.parametrize("mode", ["changes", "routes"])
def test_the_bacnet_proxy_is_stopped_only_while_the_driver_is(node, monkeypatch, mode):
    # the driver starts a proxy once and never again: one stopped after the
    # driver's start can be the new one, and BACnet is silent from then on
    import plenum_node_credentials.sync as sync

    down = node.store.parent / "driver-stopped"
    seen = []
    monkeypatch.setattr(sync, "_stop_bacnet_proxy", lambda: seen.append(down.exists()))
    node.server.routes = {"1010": "10.0.0.41"}
    node.sync(restart=mode)
    node.server.devices.append(device("a/VAV_9"))
    node.server.routes = {"1010": "10.0.0.42"}
    node.sync(restart=mode)
    assert seen == [True, True] and not down.exists()


def test_a_driver_that_will_not_stop_keeps_its_proxy(node, monkeypatch):
    import plenum_node_credentials.sync as sync

    seen = []
    monkeypatch.setattr(sync, "_stop_bacnet_proxy", lambda: seen.append(1))
    monkeypatch.setattr(sync, "DRIVER_WAIT_STEP", 0)
    monkeypatch.setenv("FAKE_VCTL_WONT_STOP", "1")
    with pytest.raises(SyncError, match="did not stop"):
        node.sync()
    assert seen == []


def test_stopping_the_proxy_waits_until_it_is_gone(monkeypatch):
    import subprocess

    import plenum_node_credentials.sync as sync

    ran, alive = [], [0, 0, 1]  # pgrep: found, found, gone

    def run(cmd, **_kw):
        ran.append(cmd[:2])
        code = alive.pop(0) if cmd[0] == "pgrep" else 0
        return subprocess.CompletedProcess(cmd, code)

    monkeypatch.setattr(sync.subprocess, "run", run)
    monkeypatch.setattr(sync, "PROXY_WAIT_STEP", 0)
    sync._stop_bacnet_proxy()
    assert [c[0] for c in ran] == ["pkill", "pgrep", "pgrep", "pgrep"]
    ran.clear()
    alive[:] = [0] * sync.PROXY_WAIT_TRIES
    sync._stop_bacnet_proxy()
    assert ran[-1] == ["pkill", "-KILL"]


def _steps(calls):
    """The vctl calls that matter for the order of an apply."""
    out = []
    for c in calls:
        if c[:2] == ["config", "store"]:
            out.append(c[3])
        elif c[:2] == ["config", "delete"]:
            out.append("delete " + c[3])
        elif c[:1] in (["stop"], ["start"]):
            out.append(c[0])
    return out


def test_no_device_config_is_stored_into_a_running_driver(node):
    # the platform driver builds a whole new poll schedule for each device it
    # is given while running and keeps the old ones (the 12/3 stall)
    node.server.devices = [device("a/VAV_1"), device("a/VAV_2"), device("a/VAV_3")]
    node.sync()
    assert _steps(node.calls()) == [
        "registry/a/VAV_1.csv",  # new registries: nothing names them yet
        "registry/a/VAV_2.csv",
        "registry/a/VAV_3.csv",
        "stop",
        "devices/a/VAV_1",
        "devices/a/VAV_2",
        "devices/a/VAV_3",
        "start",
    ]


def test_a_device_the_driver_already_polls_is_changed_only_while_it_is_stopped(node):
    node.server.devices = [device("a/VAV_1"), device("a/VAV_2")]
    node.sync()
    before = len(node.calls())
    node.server.devices = [device("a/VAV_1", registry="Volttron Point Name\nZN-T\nZN-SP\n")]
    node.sync()
    assert _steps(node.calls()[before:]) == [
        "stop",
        "registry/a/VAV_1.csv",  # its device config names it: the driver would be told
        "devices/a/VAV_1",
        "delete devices/a/VAV_2",
        "delete registry/a/VAV_2.csv",
        "start",
    ]


def test_the_driver_is_started_again_when_a_store_fails(node, monkeypatch):
    node.server.devices = [device("a/VAV_1"), device("a/VAV_2")]
    monkeypatch.setenv("FAKE_VCTL_FAIL", "devices/a/VAV_2")
    with pytest.raises(SyncError, match="VAV_2"):
        node.sync()
    assert _steps(node.calls())[-1] == "start"
    assert node.vctl._driver_running()


def test_nothing_is_stored_when_the_driver_will_not_stop(node, monkeypatch):
    import plenum_node_credentials.sync as sync

    monkeypatch.setattr(sync, "DRIVER_WAIT_STEP", 0)
    monkeypatch.setenv("FAKE_VCTL_WONT_STOP", "1")
    with pytest.raises(SyncError, match="did not stop"):
        node.sync()
    assert not any(n.startswith("devices/") for n in node.stored())
    assert node.server.reports[-1]["stored"] == []
    assert State.load(node.state).revision is None  # asked again at the next turn


def test_a_change_to_the_routes_alone_restarts_the_driver(node):
    node.sync()
    before = len(node.calls())
    node.server.routes = {"1010": "10.0.0.41"}
    node.sync()
    assert _steps(node.calls()[before:]) == ["stop", "start"]


# --- 0.18.10: the driver is stopped just after the minute ---------------------


def test_the_stop_waits_for_the_moment_that_costs_the_fewest_samples():
    from plenum_node_credentials.sync import stop_delay

    # 46 devices are about 43 s of storing: stopped at :45 the driver is down
    # across the minute (two samples); stopped at :03 it is not (one)
    assert stop_delay(45.0, 43.0) == pytest.approx(18.0)
    assert stop_delay(3.0, 43.0) == 0
    assert stop_delay(10.0, 43.0) == 0  # it still fits in this minute
    assert stop_delay(20.0, 43.0) == pytest.approx(43.0)  # it no longer does
    # on the boundary itself: let the minute's publish go out first
    assert stop_delay(0.5, 5.0) == pytest.approx(2.5)
    # a store longer than a minute crosses a boundary whenever it starts: the
    # wait is only taken when it saves one
    assert stop_delay(10.0, 70.0) == 0  # :10 + 70 s and :03 + 70 s both cross one
    assert stop_delay(55.0, 70.0) == pytest.approx(8.0)  # :55 + 70 s would cross two
    assert stop_delay(63.0, 43.0) == 0  # seconds past the minute, however it is given


def test_a_node_that_is_polling_is_stopped_just_after_the_minute(node, monkeypatch):
    import plenum_node_credentials.sync as sync

    slept = []
    monkeypatch.setattr(sync, "_pause", slept.append)
    monkeypatch.setattr(sync, "_second", lambda: 58.0)  # :58: a 5 s store would cross the minute
    # a node with nothing to poll yet has no sample to lose: no wait
    node.server.devices = [device("a/VAV_1")]
    node.sync(stop_at=3.0)
    assert slept == []
    # it polls now: a change waits for :03 of the next minute
    node.server.devices = [device("a/VAV_1"), device("a/VAV_2")]
    before = len(node.calls())
    node.sync(stop_at=3.0)
    assert slept == [pytest.approx(5.0)]
    assert _steps(node.calls()[before:]) == [
        "registry/a/VAV_2.csv",
        "stop",
        "devices/a/VAV_2",
        "start",
    ]
    # and not at all when it is switched off
    slept.clear()
    node.server.devices = [device("a/VAV_1")]
    node.sync()
    assert slept == []


def test_the_node_tells_plenum_how_its_machine_is(node):
    """0.24.0: its own processor, memory and disks, and the version of
    Plenum's packages on it, for the Diagnostics page."""
    from plenum_node_credentials import __version__
    from plenum_node_credentials.sync import report_status

    assert report_status(node.plenum) is None
    [said] = node.server.statuses
    assert said["version"] == __version__
    got = said["machine"]
    assert got["host"] and got["disks"]
    assert all(d["total"] >= d["used"] >= 0 for d in got["disks"].values())
    assert node.server.reports == []  # it is not a config report


def test_an_older_plenum_or_a_bad_token_never_stops_the_node(node):
    from plenum_node_credentials.sync import report_status

    node.server.knows_status = False
    assert report_status(node.plenum) == "Plenum answered 404"
    assert node.sync().startswith("stored 1")  # the node's own work goes on
    refused = Plenum(CredentialClient(node.server.url, "pln_wrong"))
    node.server.knows_status = True
    assert "refused this node's token" in report_status(refused)
