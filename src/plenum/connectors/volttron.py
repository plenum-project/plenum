"""VOLTTRON as the acquisition layer: Plenum writes the platform driver's
configuration from its `connection` and `point` rows.

VOLTTRON holds device configs and registry files in its config store under
`platform.driver`; the historian writes what the drivers poll into this
database (schema `volttron`, see migration 0011). Plenum never hand-edits
anything on the node. The node fetches its configs itself (`node_config`,
served to its node token; `plenum-node-sync` on the node stores them, 0.18.0).
`export_config` is the same content as files plus a script of `vctl config
store` commands, for a node that cannot reach Plenum. Only bound points are
polled: a device with nothing bound gets no config, and a device disabled
after a push gets a delete.

Generic over driver type where it can be: each kind has a `_<kind>_registry`
function and its own driver_config — BACnet (VOLTTRON's driver), Distech
REST (`plenum-node-distech`, whose config carries only a
`secret://plenum/<name>` reference for the login) and Modbus
(`volttron-lib-modbus-driver`; a point's registry row is its built
parameters, and its scale stays in Plenum — see `_modbus_registry`).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path

import psycopg

from plenum.connectors import bacnet_address
from plenum.ops.results import Result

PLATFORM_DRIVER = "platform.driver"

BACNET_REGISTRY_COLUMNS = [
    "Point Name",
    "Volttron Point Name",
    "Units",
    "Unit Details",
    "BACnet Object Type",
    "Property",
    "Writable",
    "Index",
    "Write Priority",
    "Notes",
    "COV Flag",
]

BACNET_DEFAULTS = {
    "max_per_request": 24,
    "timeout": 30.0,
    "cov_lifetime": 180,
}
# Settings the node's driver accepts and does nothing with, so Plenum neither
# sends them nor lets a tuning profile carry them. `use_read_multiple`: the
# BACnet driver (volttron-lib-bacnet-driver 2.0.0rc4) declares it and every
# poll is a batch read through the proxy whatever it says (removed in 0.18.9).
INERT_DRIVER_SETTINGS = {"bacnet": ("use_read_multiple",)}
DISTECH_REGISTRY_COLUMNS = [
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
DISTECH_DEFAULTS = {
    "verify_tls": False,  # controllers ship self-signed certificates
    "read_status_flags": True,  # published only when a flag is set (driver 0.2)
    "write_enabled": False,
    "max_per_request": 100,
}

MODBUS_REGISTRY_COLUMNS = [
    "Volttron Point Name",
    "Units",
    "Table",
    "Address",
    "Data Type",
    "Word Order",
    "Writable",
    "Notes",
]
MODBUS_DEFAULTS = {
    "timeout": 3.0,
    "retries": 3,
    # registers the driver may read through to fetch neighbouring points in one request
    "max_gap": 0,
}

# where the proxy fork reads its static router table (runbook §8); push.sh copies it there
ROUTES_FILE = "bacnet-routes.json"


def local_interface(host: str | None) -> str:
    """The node's own address for the BACnet proxy, as ip/prefix. The node's
    host is used as given when it carries a prefix (10.0.0.5/24); a bare IP
    gets /32 (unicast only, which is all the drivers need); unknown host
    leaves the driver's default."""
    if not host:
        return "0.0.0.0/32"
    return host if "/" in host else f"{host}/32"


@dataclass
class DeviceConfig:
    device_path: str
    label: str
    config: dict
    registry_csv: str
    points: int


@dataclass
class ConfigExportResult(Result):
    node: str = ""
    out_dir: str = ""
    devices: list[DeviceConfig] = field(default_factory=list)
    deleted: list[str] = field(default_factory=list)  # device paths whose config is withdrawn
    skipped: list[str] = field(default_factory=list)  # enabled but nothing bound
    routers: dict[int, str] = field(default_factory=dict)  # network -> router IP, for the proxy
    script: str = ""


def _bacnet_registry(rows: list[tuple], use_cov: bool) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=BACNET_REGISTRY_COLUMNS, lineterminator="\n")
    w.writeheader()
    for name, vp_name, unit, external_id, prop, writable, description, _mb in rows:
        obj_type, _, index = external_id.partition(",")
        w.writerow(
            {
                "Point Name": name,
                "Volttron Point Name": vp_name,
                "Units": unit or "",
                "Unit Details": "",
                "BACnet Object Type": obj_type,
                "Property": prop,
                "Writable": "TRUE" if writable else "FALSE",
                "Index": index,
                "Write Priority": "",
                "Notes": description or "",
                "COV Flag": "TRUE" if use_cov else "FALSE",
            }
        )
    return buf.getvalue()


def _distech_registry(rows: list[tuple]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=DISTECH_REGISTRY_COLUMNS, lineterminator="\n")
    w.writeheader()
    for _name, vp_name, unit, external_id, prop, writable, description, _mb in rows:
        obj_type, _, instance = external_id.partition(",")
        w.writerow(
            {
                "Volttron Point Name": vp_name,
                "Units": unit or "",
                "Unit Details": "",
                "Object Type": obj_type,
                "Instance": instance,
                "Property": prop,
                "Writable": "TRUE" if writable else "FALSE",
                "Write Priority": "",
                "Notes": description or "",
            }
        )
    return buf.getvalue()


def _distech_config(address: str, credential: str, extra: dict | None) -> dict:
    """The driver_config of a Distech REST device. The login is a reference
    the node resolves with its own token — never a secret in the config store."""
    from plenum.connectors.distech_learn import Target
    from plenum.ops.credentials import REF_SCHEME

    t = Target.parse(address)
    return {
        "host": t.host,
        "scheme": t.scheme,
        "credential": REF_SCHEME + credential,
        **DISTECH_DEFAULTS,
        **(extra or {}),
    }


def _modbus_registry(rows: list[tuple]) -> tuple[str, list[str]]:
    """The registry of a Modbus device, and the points left out of it.

    A row is the point as it was built (`connection_point.attributes.modbus`),
    in the driver's words (`driver_point`). Addresses are the wire's, which is
    the driver's default `offset` addressing. Two things stay out:

    - scale: the driver publishes the value as decoded (its `transform` is
      not implemented), so the historian holds the device's own number and
      Plenum's `sample` view applies the point's scale;
    - writes: Plenum only reads Modbus, so every row is read-only.
    """
    from plenum.connectors.modbus import check_point, driver_point

    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=MODBUS_REGISTRY_COLUMNS, lineterminator="\n")
    w.writeheader()
    left_out = []
    for name, vp_name, unit, _external_id, _prop, _writable, description, mb in rows:
        mb = mb or {}
        try:
            table, address, data_type = mb["table"], int(mb["address"]), mb["data_type"]
            byte_order = mb.get("byte_order", "big")
            if check_point(table, address, data_type, byte_order):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            left_out.append(name)
            continue
        d = driver_point(table, data_type, byte_order, bool(mb.get("word_swap")))
        w.writerow(
            {
                "Volttron Point Name": vp_name,
                "Units": unit or "",
                "Table": d["table"],
                "Address": address,
                "Data Type": d["data_type"],
                "Word Order": d.get("word_order", ""),
                "Writable": "FALSE",
                "Notes": description or "",
            }
        )
    return buf.getvalue(), left_out


def _modbus_config(address: str, extra: dict | None) -> dict:
    """The driver_config of a Modbus device: the host (or gateway), its port
    and the unit id of the device on it."""
    from plenum.connectors.modbus import Target

    t = Target.parse(address)
    return {
        "device_address": t.host,
        "port": t.port,
        "unit_id": t.unit,
        "addressing": "offset",
        **MODBUS_DEFAULTS,
        **(extra or {}),
    }


def device_configs(
    conn: psycopg.Connection, node: str, timezone: str = "UTC"
) -> ConfigExportResult:
    """Build every device config and registry for one node, in memory."""
    from plenum.ops.acquisition import _node

    result = ConfigExportResult()
    with conn.cursor() as cur:
        node_id, code = _node(cur, node)
        result.node = code
        cur.execute("select host from acquisition_node where id = %s", (node_id,))
        iface = local_interface(cur.fetchone()[0])
        cur.execute(
            """
            select c.id::text, c.kind, c.label, c.address, c.device_instance, c.device_path,
                   t.interval_s, t.use_cov, t.config || c.driver_config, c.enabled,
                   c.pushed_at is not null, cr.name
            from connection c join tuning_profile t on t.id = c.tuning_id
            left join credential cr on cr.id = c.credential_id
            where c.node_id = %s order by c.device_path
            """,
            (node_id,),
        )
        for (
            cid,
            kind,
            label,
            address,
            instance,
            path,
            interval,
            use_cov,
            extra,
            enabled,
            pushed,
            credential,
        ) in cur.fetchall():
            cur.execute(
                """
                select cp.name, split_part(p.topic, '/', -1), p.unit, cp.external_id, cp.property,
                       p.writable, cp.description, cp.attributes -> 'modbus'
                from point p join connection_point cp on cp.id = p.connection_point_id
                where cp.connection_id = %s
                  -- a point of equipment out of service is not read (0.45.0); the
                  -- device stays, for the other equipment it serves
                  and not exists (select 1 from equipment q
                                  where q.id = p.equipment_id and not q.in_service)
                order by cp.name
                """,
                (cid,),
            )
            rows = cur.fetchall()
            if not enabled or not rows:
                if pushed:
                    result.deleted.append(path)
                elif enabled:
                    result.skipped.append(path)
                continue
            common = {
                "registry_config": f"config://registry/{path}.csv",
                "interval": interval,
                "timezone": timezone,
                # the historian captures devices/<path>/all, not the 2.0 driver's default
                # /multi; the all-publish is its own periodic and is off until given an interval
                "publish_depth_first_all": True,
                "publish_depth_first_multi": False,
                "all_publish_interval": interval,
            }
            if kind == "distech-rest":
                if not credential:
                    result.skipped.append(f"{path} (no credential)")
                    continue
                try:
                    dc = _distech_config(address, credential, extra)
                except ValueError as exc:
                    result.skipped.append(f"{path} ({exc})")
                    continue
                config = {"driver_config": dc, "driver_type": "distech", **common}
                result.devices.append(
                    DeviceConfig(path, label, config, _distech_registry(rows), len(rows))
                )
                continue
            if kind == "modbus":
                try:
                    dc = _modbus_config(address, extra)
                except ValueError as exc:
                    result.skipped.append(f"{path} ({exc})")
                    continue
                registry, left_out = _modbus_registry(rows)
                for name in left_out:
                    result.skipped.append(f"{path}/{name} (no Modbus parameters)")
                if len(left_out) == len(rows):
                    result.skipped.append(f"{path} (no point has Modbus parameters)")
                    continue
                config = {"driver_config": dc, "driver_type": "modbus", **common}
                result.devices.append(
                    DeviceConfig(path, label, config, registry, len(rows) - len(left_out))
                )
                continue
            if kind != "bacnet":
                result.skipped.append(f"{path} ({kind}: no config generator yet)")
                continue
            addr = bacnet_address.parse(address, instance)
            if not addr.reachable:
                result.skipped.append(f"{path} (router not set: {address})")
                continue
            driver_config = {
                "device_address": addr.volttron_device_address(),
                "device_id": addr.instance,
                "local_interface": iface,
                **BACNET_DEFAULTS,
                **{
                    k: v
                    for k, v in (extra or {}).items()
                    if k not in INERT_DRIVER_SETTINGS["bacnet"]
                },
            }
            if addr.routed:
                # the proxy learns routers by broadcast, which does not cross subnets;
                # the static table (ROUTES_FILE) is what the plenum-project proxy fork reads
                driver_config["router_address"] = addr.router()
                driver_config["dnet"] = addr.dnet
                result.routers[addr.dnet] = addr.router()
            config = {
                "driver_config": driver_config,
                "driver_type": "bacnet",
                "registry_config": f"config://registry/{path}.csv",
                "interval": interval,
                "timezone": timezone,
                # the historian captures devices/<path>/all, not the 2.0 driver's default
                # /multi; the all-publish is its own periodic and is off until given an interval
                "publish_depth_first_all": True,
                "publish_depth_first_multi": False,
                "all_publish_interval": interval,
            }
            result.devices.append(
                DeviceConfig(path, label, config, _bacnet_registry(rows, use_cov), len(rows))
            )
    conn.rollback()
    return result


def node_config(conn: psycopg.Connection, node: str, timezone: str = "UTC") -> dict:
    """Everything one node should have in its config store, as one document:
    each device's driver config and registry, and the routers of the networks
    behind them. `revision` is a hash of the rest, so the same configs always
    carry the same revision and a node that has it has nothing to do.

    This is the whole wanted state, not a change list: the node works out
    what to store and what to delete against what it stored before, so a
    missed fetch or a rebuilt node needs nothing special from Plenum."""
    r = device_configs(conn, node, timezone)
    devices = [
        {"path": d.device_path, "config": d.config, "registry_csv": d.registry_csv}
        for d in sorted(r.devices, key=lambda d: d.device_path)
    ]
    routes = {str(k): v for k, v in sorted(r.routers.items())}
    body = {"devices": devices, "routes": routes}
    digest = hashlib.sha256(
        json.dumps(body, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    return {"node": r.node, "revision": digest[:32], **body, "skipped": sorted(r.skipped)}


def export_config(
    conn: psycopg.Connection,
    node: str,
    out_dir: str | Path,
    timezone: str = "UTC",
    commit: bool = True,
) -> ConfigExportResult:
    """Write the node's configs under `out_dir` and a `push.sh` that stores
    them: devices/<path> (JSON) and registry/<path>.csv, with deletes for
    withdrawn devices. Marks each exported connection pushed."""
    result = device_configs(conn, node, timezone)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    lines = [
        "#!/bin/sh",
        "# generated by plenum: store this node's driver configs (run on the node, vctl on PATH)",
        "set -u",
        'here=$(cd "$(dirname "$0")" && pwd)',
        "",
    ]
    routes = out / ROUTES_FILE
    routes.write_text(
        json.dumps({str(k): v for k, v in sorted(result.routers.items())}, indent=2) + "\n",
        encoding="utf-8",
    )
    lines.append(
        "# routers for the networks behind them; the BACnet proxy reads this file at start"
    )
    lines.append(
        f'install -m 644 "$here/{ROUTES_FILE}" '
        '"${BACNET_PROXY_STATIC_ROUTES:-$VOLTTRON_HOME/' + ROUTES_FILE + '}"'
    )
    lines.append("")
    for d in result.devices:
        cfg = out / "devices" / d.device_path
        reg = out / "registry" / f"{d.device_path}.csv"
        cfg.parent.mkdir(parents=True, exist_ok=True)
        reg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(d.config, indent=2) + "\n", encoding="utf-8")
        reg.write_text(d.registry_csv, encoding="utf-8")
        rel_reg = reg.relative_to(out)
        rel_cfg = cfg.relative_to(out)
        lines.append(
            f"vctl config store {PLATFORM_DRIVER} registry/{d.device_path}.csv "
            f'"$here/{rel_reg}" --csv'
        )
        lines.append(
            f'vctl config store {PLATFORM_DRIVER} devices/{d.device_path} "$here/{rel_cfg}" --json'
        )
    for path in result.deleted:
        lines.append(f"vctl config delete {PLATFORM_DRIVER} devices/{path}")
        lines.append(f"vctl config delete {PLATFORM_DRIVER} registry/{path}.csv")
    lines.append("")
    lines.append("# the proxy only reads routes at start: restart the driver after a routes change")
    lines.append(f"# vctl restart --tag driver   (or: vctl restart <uuid of {PLATFORM_DRIVER}>)")
    script = out / "push.sh"
    script.write_text("\n".join(lines) + "\n", encoding="utf-8")
    script.chmod(0o755)
    result.out_dir = str(out)
    result.script = str(script)
    if commit:
        with conn.cursor() as cur:
            paths = [d.device_path for d in result.devices]
            cur.execute(
                "update connection set pushed_at = now() where device_path = any(%s)", (paths,)
            )
            cur.execute(
                "update connection set pushed_at = null where device_path = any(%s)",
                (result.deleted,),
            )
        conn.commit()
    return result
