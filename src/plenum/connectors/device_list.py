"""The device list: the one CSV Plenum imports devices from.

    name,address,group,vendor,model,notes
    AH_1,bacnet://10.0.0.203/102501,AHU,Alerton,VIP-363-HOA,
    AH_1_SF,bacnet://10.0.0.201/101003?dnet=1010&dadr=03,AHU,Siemens,,supply fan VFD

`name` and `address` are required; the address is the connector URI
(`bacnet://host/deviceID`, with `?dnet=&dadr=` behind a router). Anything
an operator exports from another system is *mapped* into this shape before
it is imported. Two export shapes are recognized and mapped automatically:
a BACnet *device table* (Name, Type, Device ID, Netwk, MAC Addr, Vendor,
Model — the device list a supervisor's BACnet network shows, with folder rows
grouping the devices under them) and a *Haystack connector* export (dis, uri,
bacnetConn, vendorName, modelName). Anything else is mapped by column names
the agent proposes and the operator confirms (`columns={"name": "Device", ...}`).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from plenum.connectors import bacnet_address

COLUMNS = ("name", "address", "group", "vendor", "model", "notes")
TEMPLATE = (
    "name,address,group,vendor,model,notes\n"
    "AH_1,bacnet://10.0.0.203/102501,AHU,Alerton,VIP-363-HOA,direct BACnet/IP\n"
    "AH_1_SF,bacnet://10.0.0.201/101003?dnet=1010&dadr=03,AHU,ABB,ACH580,"
    "behind router 10.0.0.201 on network 1010 at MS/TP address 3\n"
)

# column names other people use, lower-cased
SYNONYMS: dict[str, tuple[str, ...]] = {
    "name": ("name", "device", "device name", "label", "controller", "dis", "displayname"),
    "address": ("address", "uri", "ip", "ip address", "host", "url", "bacnet address"),
    "instance": ("device id", "device instance", "instance", "bacnetdevice", "device_id"),
    "group": ("group", "folder", "system", "area", "category"),
    "vendor": ("vendor", "vendorname", "manufacturer", "vendor name"),
    "model": ("model", "modelname", "model name", "product"),
    "notes": ("notes", "note", "description", "comment", "comments", "bacnetdevicename"),
}
_CHECK = {"✓", "true", "yes", "x", "1"}

# the device-table layout
TABLE_DEVICE_TYPE = "Bacnet Aws Device"
TABLE_FOLDER_TYPE = "Bacnet Aws Device Folder"
TABLE_REQUIRED = {"Name", "Type", "Device ID", "Netwk", "MAC Addr"}
_IP = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3})(?::(0x[0-9A-Fa-f]+|\d+))?$")
_HEX_BYTES = re.compile(r"^(?:[0-9A-Fa-f]{2}\s*){6}$")


@dataclass(frozen=True)
class DeviceRow:
    name: str
    address: str  # as given: a URI, an IP, or 'net:mac' (then instance is needed)
    device_instance: int | None = None
    group: str | None = None
    vendor: str | None = None
    model: str | None = None
    notes: str | None = None

    def bacnet(self) -> bacnet_address.BacnetAddress:
        return bacnet_address.parse(self.address, self.device_instance)


@dataclass
class DeviceList:
    layout: str  # plenum | device-table | haystack-conn | generic | unknown
    columns: list[str]
    mapping: dict[str, str] = field(default_factory=dict)  # our field -> their column
    rows: list[DeviceRow] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # rows left out, and why
    problems: list[str] = field(default_factory=list)  # why nothing could be read


def _clean(v: str | None) -> str | None:
    v = (v or "").strip()
    return v or None


def _lower(columns: list[str], rows: list[dict] | None = None) -> dict[str, str]:
    """lower-cased name -> the file's column. Some exports carry a tag twice
    with its case varying (`vendorName` and `vendorname`); the one with data wins."""
    out: dict[str, str] = {}
    for c in columns:
        key = c.lower().strip()
        if key in out and rows is not None:
            have = sum(1 for r in rows if (r.get(c) or "").strip())
            had = sum(1 for r in rows if (r.get(out[key]) or "").strip())
            if have <= had:
                continue
        out[key] = c
    return out


_TOPIC_SAFE = re.compile(r"[^A-Za-z0-9_.\-]+")


def path_segment(name: str) -> str:
    """How a device name appears in its device path (topic): slashes, spaces
    and other unsafe characters become '_'. The label keeps the original."""
    return _TOPIC_SAFE.sub("_", name.strip()).strip("_") or "device"


def _guess(
    columns: list[str], columns_given: dict[str, str] | None, rows: list[dict] | None = None
) -> dict[str, str]:
    """Our field -> their column, from an explicit map first, then synonyms."""
    lower = _lower(columns, rows)
    mapping: dict[str, str] = {}
    for ours, theirs in (columns_given or {}).items():
        if theirs and theirs.lower().strip() in lower:
            mapping[ours] = lower[theirs.lower().strip()]
    for ours, names in SYNONYMS.items():
        if ours in mapping:
            continue
        col = next((lower[n] for n in names if n in lower), None)
        if col and col not in mapping.values():
            mapping[ours] = col
    return mapping


def detect_layout(columns: list[str]) -> str:
    lower = set(_lower(columns))
    if {"name", "address"} <= lower:
        return "plenum"
    if TABLE_REQUIRED <= set(columns):
        return "device-table"
    if {"dis", "uri", "bacnetconn"} <= lower:
        return "haystack-conn"
    return "generic"


def _common_site_token(names: list[str]) -> str | None:
    """Connector names often carry the site first ("BLDG VAV/EAV-206"): the
    token every name starts with, if there is one and it is not the whole name."""
    firsts = {n.split(" ", 1)[0] for n in names if " " in n}
    if len(firsts) == 1 and all(" " in n for n in names):
        return firsts.pop()
    return None


def _port(text: str | None) -> int:
    if not text:
        return 47808
    return int(text, 16) if text.lower().startswith("0x") else int(text)


def _read_device_table(raw: list[dict]) -> list[DeviceRow]:
    """Rows of a BACnet device table: folder rows name the group of the device
    rows after them; the MAC is an IP(:port) on BACnet/IP, an MS/TP address on
    a routed network, or six hex bytes (an IP:port tunnelled on a virtual net)."""
    rows: list[DeviceRow] = []
    group: str | None = None
    for r in raw:
        kind = (r.get("Type") or "").strip()
        name = (r.get("Name") or "").strip()
        if kind == TABLE_FOLDER_TYPE:
            group = name or None
            continue
        if kind != TABLE_DEVICE_TYPE or not name:
            continue
        m = re.search(r"(\d+)$", (r.get("Device ID") or "").strip())
        if not m:
            continue
        instance = int(m.group(1))
        try:
            net = int((r.get("Netwk") or "0").strip() or 0)
        except ValueError:
            net = 0
        mac = (r.get("MAC Addr") or "").strip()
        if ipm := _IP.match(mac):
            port = _port(ipm.group(2))
            address = ipm.group(1) if port == 47808 else f"{ipm.group(1)}:{port}"
        elif _HEX_BYTES.match(mac):
            address = f"{net}:0x{mac.replace(' ', '').upper()}"
        else:
            address = f"{net}:{mac}"
        rows.append(
            DeviceRow(
                name,
                address,
                instance,
                group,
                _clean(r.get("Vendor")),
                _clean(r.get("Model")),
            )
        )
    return rows


def read_device_list(file: str | Path, columns: dict[str, str] | None = None) -> DeviceList:
    """Read any device-list CSV into DeviceRows, mapping its columns to ours.
    Never raises on content: problems and skipped rows are reported."""
    with open(file, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = list(reader.fieldnames or [])
        raw = list(reader)
    layout = detect_layout(header)
    out = DeviceList(layout=layout, columns=header)

    if layout == "device-table" and not columns:
        out.mapping = {
            "name": "Name",
            "address": "Netwk + MAC Addr",
            "instance": "Device ID",
            "group": "folder rows",
            "vendor": "Vendor",
            "model": "Model",
        }
        out.rows.extend(_read_device_table(raw))
        return out

    if layout == "haystack-conn" and not columns:
        lower = _lower(header, raw)
        out.mapping = {
            "name": "dis",
            "address": "uri",
            "vendor": lower.get("vendorname", "vendorName"),
            "model": lower.get("modelname", "modelName"),
            "notes": lower.get("bacnetdevicename", "bacnetDeviceName"),
        }
        live = [r for r in raw if (r.get("disabled") or "").strip().lower() not in _CHECK]
        for r in raw:
            if r not in live:
                out.skipped.append(f"{(r.get('dis') or '').strip()}: disabled at the source")
        names = [(r.get("dis") or "").strip() for r in live]
        site = _common_site_token(names)
        if site:
            out.mapping["name"] = f"dis (without the leading '{site} ')"
        for r in live:
            name = (r.get("dis") or "").strip()
            if site and name.startswith(site + " "):
                name = name[len(site) + 1 :].strip()
            addr = (r.get("uri") or "").strip()
            if not name or not addr:
                out.skipped.append(f"{name or '(no dis)'}: no uri")
                continue
            out.rows.append(
                DeviceRow(
                    name,
                    addr,
                    None,
                    None,
                    _clean(r.get(out.mapping["vendor"])),
                    _clean(r.get(out.mapping["model"])),
                    _clean(r.get(out.mapping["notes"])),
                )
            )
        return out

    # the Plenum format, or anything mapped by column name
    mapping = _guess(header, columns, raw)
    if "name" not in mapping or "address" not in mapping:
        out.layout = "unknown" if layout == "generic" else layout
        out.mapping = mapping
        missing = [f for f in ("name", "address") if f not in mapping]
        out.problems.append(
            f"no column for {' and '.join(missing)}; tell import_devices which columns to use "
            "(columns={'name': ..., 'address': ...}) or use the Plenum device list format"
        )
        return out
    out.mapping = mapping
    inst_col = mapping.get("instance")
    for i, r in enumerate(raw, start=2):
        name = _clean(r.get(mapping["name"]))
        addr = _clean(r.get(mapping["address"]))
        if not name and not addr:
            continue
        if not name or not addr:
            out.skipped.append(f"row {i}: missing {'name' if not name else 'address'}")
            continue
        inst = None
        if inst_col:
            m = re.search(r"(\d+)$", (r.get(inst_col) or "").strip())
            inst = int(m.group(1)) if m else None
        out.rows.append(
            DeviceRow(
                name,
                addr,
                inst,
                _clean(r.get(mapping["group"])) if "group" in mapping else None,
                _clean(r.get(mapping["vendor"])) if "vendor" in mapping else None,
                _clean(r.get(mapping["model"])) if "model" in mapping else None,
                _clean(r.get(mapping["notes"])) if "notes" in mapping else None,
            )
        )
    return out


def inspect_device_list(
    file: str | Path,
    limit: int = 50,
    columns: dict[str, str] | None = None,
    prefix: str | None = None,
) -> dict:
    """What a dropped device list contains, without writing anything: the
    layout, how its columns map to the Plenum device list, the devices read
    (first `limit`, with their bacnet:// address and the device path they would
    get under `prefix`), the networks they sit on and which routers serve them,
    the rows skipped. The agent shows this to the
    operator and takes corrections (a different column map) before importing."""
    dl = read_device_list(file, columns)
    devices = []
    nets: dict[int, dict] = {}
    bad: list[str] = []
    for row in dl.rows:
        try:
            a = row.bacnet()
        except ValueError as exc:
            bad.append(f"{row.name}: {exc}")
            continue
        if a.routed:
            n = nets.setdefault(a.dnet, {"network": a.dnet, "devices": 0, "router": None})
            n["devices"] += 1
            if a.reachable:
                n["router"] = a.host
        if len(devices) < limit:
            devices.append(
                {
                    "name": row.name,
                    "device_path": f"{prefix.strip('/ ')}/{path_segment(row.name)}"
                    if prefix
                    else path_segment(row.name),
                    "address": a.uri(),
                    "device_instance": a.instance,
                    "network": a.dnet,
                    "group": row.group,
                    "vendor": row.vendor,
                    "model": row.model,
                    "notes": row.notes,
                }
            )
    unknown = [n["network"] for n in nets.values() if not n["router"]]
    note = []
    if dl.layout == "plenum":
        note.append("the Plenum device list format: import_devices reads it as is")
    elif dl.rows:
        note.append(f"a {dl.layout} file, mapped into the Plenum device list as shown in mapping")
    if unknown:
        note.append(
            f"networks {', '.join(map(str, sorted(unknown)))} have no router host: pass "
            "routers={network: ip} to import_devices or their devices come in as bacnet://unknown/…"
        )
    if bad:
        note.append(f"{len(bad)} row(s) have addresses Plenum cannot read: see problems")
    note.append(
        "device_path is prefix/name with '/', spaces and other unsafe characters replaced by "
        "'_' (the label keeps the original name)"
        + ("" if prefix else "; pass prefix to see the full paths")
    )
    return {
        "layout": dl.layout,
        "columns": dl.columns,
        "mapping": dl.mapping,
        "count": len(dl.rows),
        "devices": devices,
        "networks": sorted(nets.values(), key=lambda n: n["network"]),
        "skipped": dl.skipped,
        "problems": dl.problems + bad,
        "template": COLUMNS,
        "note": "; ".join(note) or "; ".join(dl.problems),
    }
