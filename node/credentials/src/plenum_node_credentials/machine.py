"""What a machine says about itself: processor, memory, disks.

Read from `/proc` and the standard library, so nothing has to be installed
for it. On an operating system without `/proc` the processor figure is the
load average, memory is not known, and the one disk is the root's.

The same file is installed on a node (`plenum_node_credentials/machine.py`)
so that a node reads itself exactly as the Plenum host does; a test keeps
the two the same. It imports nothing of Plenum's.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket

# File systems that are a disk somebody can fill. Everything else in
# /proc/mounts is the kernel's own (proc, sysfs, tmpfs, cgroup, ...).
DISK_TYPES = frozenset(
    {"ext2", "ext3", "ext4", "xfs", "btrfs", "zfs", "f2fs", "jfs", "reiserfs", "overlay", "apfs"}
)
# Mounted copies and boot partitions: a disk, but not one that fills with data.
SKIP_UNDER = ("/boot", "/snap", "/run", "/sys", "/proc", "/dev", "/var/lib/docker", "/etc")
MAX_DISKS = 12

_cpu_before: tuple[int, int] | None = None  # (idle, total) jiffies at the last read


def _cpu_times() -> tuple[int, int] | None:
    try:
        with open("/proc/stat") as f:
            parts = f.readline().split()
    except OSError:
        return None
    if not parts or parts[0] != "cpu":
        return None
    try:
        nums = [int(x) for x in parts[1:9]]
    except ValueError:
        return None
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)  # idle + iowait
    return idle, sum(nums)


def cpu_percent() -> float | None:
    """Processor in use since the last call, 0 to 100, over every core. The
    first call (nothing to compare with) and a machine without /proc give
    the one-minute load average against the number of cores instead."""
    global _cpu_before
    now = _cpu_times()
    before, _cpu_before = _cpu_before, now
    if now and before and now[1] > before[1]:
        busy = 1 - (now[0] - before[0]) / (now[1] - before[1])
        return round(max(0.0, min(1.0, busy)) * 100, 1)
    try:
        load = os.getloadavg()[0]
    except (OSError, AttributeError):
        return None
    return round(min(100.0, load / (os.cpu_count() or 1) * 100), 1)


def memory() -> tuple[int, int] | None:
    """(total, used) bytes; used is what programs cannot have back, so the
    page cache does not count. None where /proc/meminfo is not there."""
    got: dict[str, int] = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                name, _, rest = line.partition(":")
                if name in ("MemTotal", "MemAvailable"):
                    got[name] = int(rest.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    if "MemTotal" not in got or "MemAvailable" not in got or not got["MemTotal"]:
        return None
    return got["MemTotal"], got["MemTotal"] - got["MemAvailable"]


def _mounts() -> list[str]:
    seen: dict[str, str] = {}  # device -> its shortest mount point
    try:
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 4 or parts[2] not in DISK_TYPES:
                    continue
                if "ro" in parts[3].split(","):
                    continue  # read-only: it cannot fill
                device, mount = parts[0], parts[1].replace("\\040", " ")
                if mount != "/" and mount.startswith(SKIP_UNDER):
                    continue
                if device not in seen or len(mount) < len(seen[device]):
                    seen[device] = mount
    except OSError:
        pass
    return sorted(set(seen.values()))[:MAX_DISKS] or ["/"]


def disks() -> dict[str, dict[str, int]]:
    """Each disk by where it is mounted: {"total": bytes, "used": bytes}."""
    out: dict[str, dict[str, int]] = {}
    for mount in _mounts():
        try:
            u = shutil.disk_usage(mount)
        except OSError:
            continue
        if u.total:
            out[mount] = {"total": u.total, "used": u.total - u.free}
    return out


def read() -> dict:
    """Everything, as JSON-ready figures. A figure that cannot be read is
    left out, never guessed."""
    out: dict = {
        "host": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "cores": os.cpu_count(),
        "disks": disks(),
    }
    cpu = cpu_percent()
    if cpu is not None:
        out["cpu"] = cpu
    mem = memory()
    if mem:
        out["mem_total"], out["mem_used"] = mem
    return out
