"""Discover one controller and write its VOLTTRON registry CSV and device config.

    distech-registry HOST --credential NAME [--out DIR] [--types analogInput,binaryValue,...]

Detects the controller's REST API (v1 or v2), reads object-name, units and description for every
point object (v1: bulk reads per type; v2: one collection GET per type), and writes
``<hostname>.csv`` (one row per point, present-value, not writable) and ``<hostname>.config``
(the device config, with the credential name — never the login). Both go straight into the config store:

    vctl config store platform.driver <hostname>.csv  <hostname>.csv --csv
    vctl config store platform.driver devices/<site>/<hostname> <hostname>.config

Read-only against the controller.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
from pathlib import Path

from .client import EclypseClient

REGISTRY_COLUMNS = [
    "Volttron Point Name",
    "Units",
    "Unit Details",
    "Object Type",
    "Instance",
    "Property",
    "Writable",
    "Write Priority",
    "Notes",
]

_name_clean = re.compile(r"[^A-Za-z0-9_.\-]+")


def point_name(object_name: str, object_type: str, instance: int) -> str:
    name = _name_clean.sub("_", object_name.strip()).strip("_")
    return name or f"{object_type}_{instance}"


def discover(client: EclypseClient, types: list[str] | None = None) -> list[dict]:
    """One registry row per point object on the controller (v1 or v2, detected)."""
    rows: list[dict] = []
    seen_names: set[str] = set()
    for o in client.learn(types):
        name = point_name(o.name, o.object_type, o.instance)
        base, n = name, 2
        while name in seen_names:  # object names are unique per type on the controller, not across types
            name = f"{base}_{n}"
            n += 1
        seen_names.add(name)
        rows.append(
            {
                "Volttron Point Name": name,
                "Units": o.units,
                "Unit Details": "",
                "Object Type": o.object_type,
                "Instance": o.instance,
                "Property": "presentValue",
                "Writable": "FALSE",
                "Write Priority": "",
                "Notes": o.description,
            }
        )
    return rows


def device_config(host: str, credential: str, interval: int, verify_tls: bool, registry_file: str) -> dict:
    return {
        "driver_type": "distech",
        "driver_config": {
            "host": host,
            "credential": credential,
            "verify_tls": verify_tls,
            "read_status_flags": True,
            "write_enabled": False,
        },
        "registry_config": f"config://{registry_file}",
        "interval": interval,
        "timezone": "UTC",
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="distech-registry", description=__doc__.split("\n\n")[0])
    p.add_argument("host")
    p.add_argument(
        "--credential", required=True, help="name N; login read from DISTECH_N_USER / DISTECH_N_PASS"
    )
    p.add_argument("--out", default=".", help="directory for the CSV and config (default: current)")
    p.add_argument("--types", help="comma-separated object types (default: all point types)")
    p.add_argument("--interval", type=int, default=300, help="poll interval seconds for the device config")
    p.add_argument("--verify-tls", action="store_true")
    a = p.parse_args(argv)

    key = a.credential.upper().replace("-", "_")
    user, pw = os.environ.get(f"DISTECH_{key}_USER"), os.environ.get(f"DISTECH_{key}_PASS")
    if not user or not pw:
        print(f"set DISTECH_{key}_USER and DISTECH_{key}_PASS", file=sys.stderr)
        return 2
    client = EclypseClient(a.host, user, pw, verify_tls=a.verify_tls)
    info = client.device_info()
    hostname = str(info.get("hostName") or info.get("controllerName") or a.host).strip()
    stem = _name_clean.sub("_", hostname)
    types = [t.strip() for t in a.types.split(",")] if a.types else None
    rows = discover(client, types)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    csv_path = out / f"{stem}.csv"
    with csv_path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=REGISTRY_COLUMNS)
        w.writeheader()
        w.writerows(rows)
    cfg_path = out / f"{stem}.config"
    cfg_path.write_text(
        json.dumps(device_config(a.host, a.credential, a.interval, a.verify_tls, csv_path.name), indent=2)
        + "\n"
    )
    by_type: dict[str, int] = {}
    for r in rows:
        by_type[r["Object Type"]] = by_type.get(r["Object Type"], 0) + 1
    model = f"{info.get('modelName', '')} {info.get('softwareVersion', '')}".strip()
    print(f"{hostname}: REST API v{client.detect()} {model}")
    print(f"{len(rows)} points {by_type}")
    print(f"wrote {csv_path} and {cfg_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
