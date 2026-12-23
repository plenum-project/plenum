"""The devices of a publish: `device` and `device_serves` (0.48.1).

A device is a connection Plenum reads itself (BACnet, Modbus, a controller's
web interface). A sync source's groups are connections too and are no
devices: Plenum does not know what stands behind them.

A device is published with its building's points. The model does not place a
device, so its building is worked out: where the things its points belong to
are, and, for a device none of whose points are used yet, the building that
every placed device under the same device path is in. Where neither says, the
device is in no building and is not published; it is never guessed.

Whether a device answers is not published. That changes by the minute and is
for whatever watches the network; a row here changes only when a person
changes the device, or learning it says who made it.

`device_serves` is worked out when the store is loaded, from what is
published: the points (each names its device and its owner), the equipment
(what is a part of what) and `serves`, whose chains are already walked.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import psycopg

from plenum.connectors import bacnet_address
from plenum.connectors.distech_learn import Target as RestTarget
from plenum.connectors.modbus import Target as ModbusTarget

NOT_DEVICES = ("sync",)  # kinds of connection that are not one device


def address_parts(kind: str, address: str) -> dict[str, Any]:
    """An address as the columns a reader filters on. An address that cannot
    be read gives none of them: the whole of it is still in `address`."""
    parts: dict[str, Any] = dict.fromkeys(
        (
            "host",
            "port",
            "behind_router",
            "bacnet_instance",
            "bacnet_network",
            "bacnet_mac",
            "modbus_unit",
        )
    )
    try:
        if kind == "bacnet":
            a = bacnet_address.parse(address)
            parts |= {
                "host": a.host if a.reachable else None,
                "port": a.port if a.port != 47808 else None,
                "behind_router": a.routed,
                "bacnet_instance": a.instance,
                "bacnet_network": a.dnet,
                "bacnet_mac": a.dadr,
            }
        elif kind == "modbus":
            m = ModbusTarget.parse(address)
            parts |= {
                "host": m.host,
                "port": m.port if m.port != 502 else None,
                "modbus_unit": m.unit,
            }
        else:
            host, _, port = RestTarget.parse(address).host.partition(":")
            parts |= {"host": host, "port": int(port) if port else None, "behind_router": False}
    except ValueError:
        pass
    return parts


def _folder(device_path: str) -> str:
    """campus/building of campus/building/device; empty when there is none."""
    return device_path.rpartition("/")[0]


def load(
    cur: psycopg.Cursor,
    held: dict[str, dict[str, int]],
    buildings: dict[str, tuple[str, str | None, str]],
) -> dict[str, list[dict[str, Any]]]:
    """The device rows of each building in `buildings` (id -> id, code, name).
    `held` is, for every device with points in the model, how many of them
    are in each building. A device with points in two of them is a row of
    both, the same row: the store keeps one."""
    cur.execute(
        """
        select id::text, label, kind, address, device_path, "group", vendor, model, enabled
        from connection where kind <> all(%s) order by label, id
        """,
        (list(NOT_DEVICES),),
    )
    devices = cur.fetchall()
    home = {d: min(n, key=lambda b: (-n[b], b)) for d, n in held.items() if n}
    under: dict[str, set[str]] = {}
    for d in devices:
        if d[0] in home and _folder(d[4]):
            under.setdefault(_folder(d[4]), set()).add(home[d[0]])

    # a home that was not asked for still names itself on the row
    homes = set(home.values()) - set(buildings)
    named = dict(buildings)
    if homes:
        from plenum.ops.publish import _details

        details = _details(cur, sorted(homes))
        cur.execute(
            "select id::text, name from entity where id = any(%s::uuid[])", (sorted(homes),)
        )
        named |= {b: (b, details[b].code, name) for b, name in cur.fetchall()}

    out: dict[str, list[dict[str, Any]]] = {b: [] for b in buildings}
    for did, name, kind, address, path, group, vendor, model, enabled in devices:
        at, said = home.get(did), "points"
        if at is None:
            beside = under.get(_folder(path), set())
            if len(beside) != 1:
                continue  # nothing says which building it is in
            at, said = next(iter(beside)), "path"
        row = {
            "device_id": did,
            "device_name": name,
            "building_id": at,
            "building_code": named[at][1],
            "building_name": named[at][2],
            "building_from": said,
            "device_group": group,
            "vendor": vendor or None,
            "model": model or None,
            "protocol": kind,
            "address": address,
            **address_parts(kind, address),
            "enabled": enabled,
            "point_count": sum(held.get(did, {}).values()),
        }
        for b in {at, *held.get(did, {})} & set(out):
            out[b].append(row)
    return out


def serves(
    points: Iterable[dict[str, Any]],
    equipment: Iterable[dict[str, Any]],
    entities: Iterable[dict[str, Any]],
    walked: Iterable[dict[str, Any]],
) -> list[dict[str, Any]]:
    """`device_serves`, from the published rows of `point`, `equipment`,
    `entity` and `serves`.

    A device serves what the equipment it holds points of serves, and what
    the whole that equipment is a part of serves: the drive on a supply fan
    serves the air handler's rooms, though only the air handler is linked to
    them. Spaces only: which equipment feeds which is in `serves`."""
    whole = {e["equipment_id"]: e.get("part_of_id") for e in equipment}
    things = {e["entity_id"]: e for e in entities}
    # equipment -> the spaces it feeds, and the ones it draws from
    reach: dict[str, list[tuple[str, dict[str, Any], str]]] = {}
    for s in walked:
        if s["upstream_kind"] == "equipment" and s["downstream_kind"] != "equipment":
            reach.setdefault(s["upstream_id"], []).append(("supply", s, "downstream"))
        elif s["upstream_kind"] != "equipment" and s["downstream_kind"] == "equipment":
            reach.setdefault(s["downstream_id"], []).append(("exhaust", s, "upstream"))

    names: dict[str, str] = {}
    no: dict[str, int] = {}
    held: dict[tuple[str, str], tuple[dict[str, Any], int]] = {}  # device, owner
    for p in points:
        did = p.get("device_id")
        if did is None or p.get("removed_at") is not None:
            continue
        names[did] = p["device_name"]
        no[did] = max(no.get(did, 0), p["publish_no"])
        _, n = held.get((did, p["owner_id"]), (p, 0))
        held[(did, p["owner_id"])] = (p, n + 1)

    rows: list[dict[str, Any]] = []
    best: dict[tuple[str, str, str], tuple[tuple, dict[str, Any]]] = {}
    for (did, owner), (p, n) in held.items():
        thing = things.get(owner, {})
        rows.append(
            {
                "device_id": did,
                "device_name": names[did],
                "item_id": owner,
                "item_name": thing.get("entity_name") or p["owner_name"],
                "item_kind": p["owner_kind"],
                "item_class_label": thing.get("class_label"),
                "item_building_code": p["building_code"],
                "role": "points",
                "point_count": n,
                "via_id": None,
                "via_name": None,
                "hops": 0,
                "path": None,
                "publish_no": no[did],
            }
        )
        if p["owner_kind"] != "equipment":
            continue
        at, seen, above = owner, set(), 0
        while at is not None and at not in seen:
            seen.add(at)
            for role, s, end in reach.get(at, ()):
                key = (did, s[f"{end}_id"], role)
                # the shortest chain; then the equipment itself before its whole
                rank = (s["hops"], above, p["owner_name"], owner)
                if key in best and best[key][0] <= rank:
                    continue
                best[key] = (
                    rank,
                    {
                        "device_id": did,
                        "device_name": names[did],
                        "item_id": s[f"{end}_id"],
                        "item_name": s[f"{end}_name"],
                        "item_kind": s[f"{end}_kind"],
                        "item_class_label": s[f"{end}_class_label"],
                        "item_building_code": s[f"{end}_building_code"],
                        "role": role,
                        "point_count": None,
                        "via_id": owner,
                        "via_name": p["owner_name"],
                        "hops": s["hops"],
                        "path": s["path"],
                        "publish_no": no[did],
                    },
                )
            at, above = whole.get(at), above + 1
    return rows + [row for _, row in best.values()]
