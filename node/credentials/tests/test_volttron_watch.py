import os

import pytest

from plenum_node_credentials.sync import Vctl, report_status
from plenum_node_credentials.volttron_watch import SKIPPED, LogTail, Watch

LINE = (
    b"2026-12-24 22:47:44,126 (PID:769) platform_driver.poll_scheduler(395) WARNING: "
    + SKIPPED
    + b"2026-12-24 22:47:35+00:00 to 2026-12-24 22:47:44.126741+00:00 to catch up to the "
    b"current time.\n"
)
OTHER = b"2026-12-24 22:47:44,126 () platform_driver.agent(396) INFO: Skipping all publish of x.\n"
TICK = os.sysconf("SC_CLK_TCK")


@pytest.fixture
def machine(tmp_path):
    """A made-up /proc and VOLTTRON home."""

    class Machine:
        proc = tmp_path / "proc"
        home = tmp_path / "home"
        log = tmp_path / "volttron.log"

        def run(self, pid, parent, started_s, args, **env):
            d = self.proc / str(pid)
            d.mkdir(parents=True, exist_ok=True)
            rest = ["S", str(parent), *["0"] * 17, str(int(started_s * TICK)), "0"]
            (d / "stat").write_text(f"{pid} (a (b) c) {' '.join(rest)}")
            (d / "cmdline").write_bytes("\0".join(args).encode() + b"\0")
            (d / "environ").write_bytes(
                b"\0".join(f"{k}={v}".encode() for k, v in env.items()) + b"\0"
            )

        def stop(self, pid):
            for f in (self.proc / str(pid)).iterdir():
                f.unlink()
            (self.proc / str(pid)).rmdir()

        def watch(self, **kw):
            return Watch(str(self.home), proc=str(self.proc), **kw)

    m = Machine()
    m.proc.mkdir()
    (m.proc / "uptime").write_text("1000.0 0")
    for agent in ("platform.driver", "platform.historian"):
        (m.home / "agents" / agent).mkdir(parents=True)
    m.log.write_bytes(LINE)
    home = {"VOLTTRON_HOME": str(m.home)}
    m.run(5, 1, 50, ["/v/python", "/v/volttron", "-l", "/other.log"], VOLTTRON_HOME="/elsewhere")
    m.run(10, 1, 100, ["/v/python", "/v/volttron", "-vv", "-l", str(m.log)], **home)
    m.run(11, 10, 120, ["/v/python", "-c", "x"], AGENT_VIP_IDENTITY="platform.driver", **home)
    m.run(12, 10, 121, ["/v/python", "-c", "y"], AGENT_VIP_IDENTITY="platform.historian", **home)
    proxy = ["/v/python", "-m", "protocol_proxy.proxy", "protocol_proxy.protocol.bacnet.b:B"]
    # the proxy inherits the driver's identity: it is not a second driver
    m.run(13, 11, 130, proxy, AGENT_VIP_IDENTITY="platform.driver", **home)
    m.run(14, 1, 90, proxy, AGENT_VIP_IDENTITY="platform.driver", **home)  # left from before
    return m


def test_the_processes_of_this_volttron_and_no_other(machine):
    got = machine.watch().read()
    assert {s["name"]: (s["id"], s["up_s"]) for s in got["services"]} == {
        "platform": (f"10:{100 * TICK}", 900.0),
        "platform.driver": (f"11:{120 * TICK}", 880.0),
        "platform.historian": (f"12:{121 * TICK}", 879.0),
        "proxy:bacnet": (f"13:{130 * TICK}", 870.0),
    }
    assert got["installed"] == ["platform.driver", "platform.historian"]
    assert "log_error" not in got and "skipped" not in got  # the first read finds the log's end


def test_a_restart_done_here_says_so(machine):
    import time

    w = machine.watch()
    started = time.time() - 880
    w.own_restart = (started - 5, started + 3)
    by = {s["name"]: s.get("by_plenum", False) for s in w.read()["services"]}
    assert by["platform.driver"] and not by["platform"] and not by["platform.historian"]
    w.own_restart = (started - 300, started - 200)  # an earlier one: this start is not ours
    assert not any(s.get("by_plenum") for s in w.read()["services"])


def test_skipped_polls_are_counted_until_plenum_has_them(machine):
    w = machine.watch()
    w.read()
    with machine.log.open("ab") as f:
        f.write(LINE * 3 + OTHER)
    assert w.read()["skipped"] == 3
    with machine.log.open("ab") as f:
        f.write(LINE)
    assert w.read()["skipped"] == 4  # the last report did not arrive
    w.sent()
    assert w.read()["skipped"] == 0


def test_the_log_is_followed_when_it_is_rotated_or_emptied(tmp_path):
    log = tmp_path / "v.log"
    log.write_bytes(LINE * 5)
    t = LogTail()
    assert t.read(str(log)) is None
    with log.open("ab") as f:
        f.write(LINE)
    log.rename(tmp_path / "v.log.1")
    log.write_bytes(LINE * 2)
    assert t.read(str(log)) == 3
    log.write_bytes(LINE)  # emptied in place
    assert t.read(str(log)) == 1


def test_a_line_cut_between_two_reads_counts_once(tmp_path):
    log = tmp_path / "v.log"
    log.write_bytes(b"")
    t = LogTail()
    t.read(str(log))
    cut = LINE.index(SKIPPED) + 7
    with log.open("ab") as f:
        f.write(LINE[:cut])
        f.flush()
        assert t.read(str(log)) == 0
        f.write(LINE[cut:])
        f.flush()
        assert t.read(str(log)) == 1
    assert t.read(str(log)) == 0


def test_what_cannot_be_read_is_said(machine):
    machine.run(10, 1, 100, ["/v/python", "/v/volttron"], VOLTTRON_HOME=str(machine.home))
    assert machine.watch().read()["log_error"].startswith("VOLTTRON is not started with a log")
    got = machine.watch(log=str(machine.home / "none.log")).read()
    assert got["log_error"].endswith("No such file or directory")
    machine.stop(10)
    assert machine.watch().read()["services"] == []


def test_a_failed_report_keeps_the_count(machine):
    from plenum_node_credentials.sync import SyncError

    w = machine.watch()
    w.read()
    with machine.log.open("ab") as f:
        f.write(LINE * 2)

    class Plenum:
        down = True
        got: list = []

        def status(self, version, figures, volttron=None):
            if self.down:
                raise SyncError("could not reach Plenum")
            self.got.append(volttron)

    p = Plenum()
    assert report_status(p, w) == "could not reach Plenum"
    p.down = False
    assert report_status(p, w) is None
    assert p.got[0]["skipped"] == 2 and w.read()["skipped"] == 0


def test_an_apply_marks_the_driver_restart_as_its_own(tmp_path):
    exe = tmp_path / "vctl"
    flag = tmp_path / "stopped"
    exe.write_text(
        f'#!/bin/sh\ncase "$1" in stop) touch {flag};; start) rm -f {flag};; '
        f'status) [ -e {flag} ] || echo "a driver platform.driver running [1]";; esac\n'
    )
    exe.chmod(0o755)
    v = Vctl(str(exe))
    assert v.own_restart is None
    v.stop_driver()
    v.start_driver()
    before, after = v.own_restart
    assert before <= after
