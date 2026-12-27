"""The points of a publish: what each building's `point` rows are (0.19.0).

A building's points are the points bound to a device, and the virtual
points (0.21.0: worked out from other points, `ops.virtual`), whose owner
is in the building: an equipment or a meter located in it, a room of it, or a loop or
system placed in it. A point whose owner is in no building belongs to no
publish, like the equipment it is on: it is counted and named.

Each point also carries a *setup hash*, kept in Postgres only
(`_point_setup`): what its numbers mean. It covers the binding (which
object or register of which device), the kind, the unit, for a Modbus
point how its registers are decoded, and how its number is adjusted or
converted if it is (0.21.0, `ops.adjust`). A point streams while its setup is the
one a person published. Changing its name, its class or what it belongs to
does not change the hash: the samples mean what they meant.

0.19.1: a point also carries the sampling rule that decides for it
(`ops.sampling`), as `keep` beside its setup, and its row says the result:
`sample_interval_s` is how often a sample is kept, and `heartbeat_s` is set
for a point kept on change. A point under no rule but the standard has
neither key added, so a building published before there were rules reads
as unchanged.

0.48.1: a point read from a device names it (`device_id`, `device_name`),
and the building's devices are published with its points
(`ops.publish_devices`). A point another system sends has neither key.

0.49.1: a point says whether it is a running total (`totalized`,
`ops.totalized`). It describes the point and changes no number, so it is not
in the setup hash.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

import psycopg

from plenum.ops import publish as core
from plenum.ops import publish_devices as devices
from plenum.ops import publish_mechanical as pm
from plenum.ops import sampling, service, totalized
from plenum.ops.mechanical import HISTORIAN
from plenum.publish import design

SETUP = "_point_setup"  # kept in Postgres; not a store table


def states(kind: str, labels: Any) -> str | None:
    """The `states` of a point's row (0.41.1): its state names as the device
    gave them when it was learned, keyed by the value a sample carries. A
    multi-state point counts its states from 1, so the first name is "1"; a
    binary point's two names are its inactive and its active text, so
    "false" and "true". A state the device gave no name is left out. None
    when there is nothing to say, and the row then has no such key, so a
    point with no names reads as it did before."""
    if not isinstance(labels, list):
        return None
    if kind == "bool":
        keys = ["false", "true"]
    elif kind == "enum":
        keys = [str(i + 1) for i in range(len(labels))]
    else:
        return None
    named = {
        k: str(v).strip()
        for k, v in zip(keys, labels, strict=False)
        if v is not None and str(v).strip()
    }
    return json.dumps(named, ensure_ascii=False) if named else None


@dataclass
class Model:
    scopes: dict[str, core._Scope]  # by building, for the buildings asked for
    counts: dict[str, int] = field(default_factory=dict)  # by building: bound points
    setups: dict[str, dict[str, str]] = field(default_factory=dict)  # building -> point -> hash
    unplaced: list[str] = field(default_factory=list)  # points whose owner is in no building
    virtual: set[str] = field(default_factory=set)  # the virtual points (0.21.0, ops.virtual)
    # by building: the areas its points' owners are published in (0.31.1). Point
    # data waits for those, and for no other: a building with meters and no
    # equipment has no mechanical area to publish
    needs: dict[str, set[str]] = field(default_factory=dict)

    def waits_for(self, building: str, published: set[str]) -> str | None:
        """The first area this building's point data still waits for."""
        for area in ("spatial", "mechanical", "utilities"):
            if area in self.needs.get(building, ()) and area not in published:
                return area
        return None


# where a point's owner is published
OWNER_AREA = {
    "equipment": "mechanical",
    "loop": "mechanical",
    "system": "mechanical",
    "meter": "utilities",
    "room": "spatial",
}


def setup_hash(
    topic: str | None,
    binding: str | None,
    external_id: str | None,
    prop: str | None,
    kind: str,
    unit: str | None,
    protocol: str | None,
    decoding: Any,
    adjustment: list[Any] | None = None,
) -> str:
    """What a point's numbers mean, as one short string. `adjustment` (0.21.0,
    `ops.adjust`) is in it only when the point has one, so a point published
    before there were adjustments reads as unchanged."""
    what = [topic, binding, external_id, prop, kind, unit, protocol, decoding]
    if adjustment is not None:
        what.append(adjustment)
    raw = json.dumps(what, sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest()[:32]


def load(cur: psycopg.Cursor, building_ids: list[str]) -> Model:
    """Every bound point, sorted into its building; rows for those asked."""
    places = pm._places(cur)
    cur.execute(
        """
        with recursive mt as (
            select iri from brick_class where curie = 'brick:Meter'
            union
            select s.class_iri from brick_subclass s join mt on s.parent_iri = mt.iri
        )
        select e.id::text, e.name, q.location_id::text,
               e.brick_class in (select iri from mt)
        from equipment q join entity e on e.id = q.id
        where e.origin <> 'operator-removed'
        """
    )
    equipment = {r[0]: r[1:] for r in cur.fetchall()}
    cur.execute(
        f"""
        select e.id::text, e.name, c.location_id::text, e.brick_class in ({pm._LOOPS})
        from entity e left join collection c on c.id = e.id
        where e.kind = 'collection' and e.origin <> 'operator-removed'
        """  # noqa: S608 - a constant
    )
    collections = {r[0]: r[1:] for r in cur.fetchall()}
    cur.execute(
        """
        select p.id::text, e.name, b.curie, coalesce(b.label, replace(b.local_name, '_', ' ')),
               e.brick_class, p.equipment_id::text, p.location_id::text, p.collection_id::text,
               p.kind, p.unit, p.topic, p.connection_point_id::text,
               cp.external_id, cp.property, k.kind,
               case when k.kind = 'modbus' then cp.attributes -> 'modbus' end,
               case when t.use_cov or k.kind = 'sync' then null else t.interval_s end,
               (select min(i.external_id) from identifier i
                 where i.entity_id = p.id and i.source_system = %s),
               v.formula, v.inputs::text[], v.step_s, v.missing,
               p.adjust_mul, p.adjust_div, p.adjust_add, p.convert_from,
               p.totalized, k.id::text, k.label, cp.enum_labels
        from point p
        left join virtual_point v on v.point_id = p.id
        join entity e on e.id = p.id
        join brick_class b on b.iri = e.brick_class
        left join connection_point cp on cp.id = p.connection_point_id
        left join connection k on k.id = cp.connection_id
        left join tuning_profile t on t.id = k.tuning_id
        where (p.topic is not null or v.point_id is not null)
          and e.origin <> 'operator-removed'
        order by e.name, p.id
        """,
        (HISTORIAN,),
    )
    points = cur.fetchall()
    from plenum.ops.setpoints import links as setpoint_links

    targets = setpoint_links(cur)  # setpoint id -> (sensor id, sensor name), 0.44.0
    statuses = service.status_of(cur)  # equipment in service or not, 0.45.0
    metered = totalized.metered_classes(cur)
    decide = sampling.resolver(cur, sampling.load_rules(cur))

    model = Model(scopes={})
    asked = [b for b in building_ids if b in places]
    details = core._details(cur, asked)
    used: dict[str, set[str]] = {b: set() for b in asked}
    # by device: how many of its points are in each building, for every building
    held: dict[str, dict[str, int]] = {}
    for b in asked:
        scope = model.scopes[b] = core._Scope(area=design.POINTS)
        scope.building = (b, details[b].code, places[b].name)
    for (
        pid,
        name,
        curie,
        label,
        iri,
        equipment_id,
        location_id,
        collection_id,
        kind,
        unit,
        topic,
        binding,
        external_id,
        prop,
        protocol,
        decoding,
        interval_s,
        historian_id,
        formula,
        inputs,
        step_s,
        missing,
        *adjustment,
        mark,
        device_id,
        device_name,
        labels,
    ) in points:
        if equipment_id:
            if equipment_id not in equipment:
                continue  # its equipment was removed: the point went with it
            owner_name, place, is_meter = equipment[equipment_id]
            owner_id, owner_kind = equipment_id, "meter" if is_meter else "equipment"
        elif collection_id:
            if collection_id not in collections:
                continue
            owner_name, place, is_loop = collections[collection_id]
            owner_id, owner_kind = collection_id, "loop" if is_loop else "system"
        else:
            if location_id not in places:
                continue
            owner_name, place = places[location_id].name, location_id
            owner_id, owner_kind = location_id, "room"
        building = places[place].building if place in places else None
        if building is None:
            model.unplaced.append(name)
            continue
        model.counts[building] = model.counts.get(building, 0) + 1
        model.needs.setdefault(building, set()).add(OWNER_AREA[owner_kind])
        if formula is not None or protocol in devices.NOT_DEVICES:
            device_id = None  # worked out, or sent by another system: no device of ours
        if device_id is not None:
            there = held.setdefault(device_id, {})
            there[building] = there.get(building, 0) + 1
        if formula is not None:
            # a virtual point: what its numbers mean is its formula (ops.virtual)
            from plenum.ops import virtual

            model.virtual.add(pid)
            protocol, decoding = "virtual", virtual.setup(formula, inputs, step_s, missing)
            interval_s = step_s
        model.setups.setdefault(building, {})[pid] = setup_hash(
            topic,
            binding,
            external_id,
            prop,
            kind,
            unit,
            protocol,
            decoding,
            adjustment if any(a is not None for a in adjustment) else None,
        )
        scope = model.scopes.get(building)
        if scope is None:
            continue
        used[building].add(iri)
        scope.items += 1
        keep = sampling.spec(decide(iri, kind))
        if formula is not None:
            keep = None  # worked out on its own step, not sampled
        if keep and "every_s" in keep:
            # never finer than the device is read
            interval_s = max(keep["every_s"], interval_s or 0)
        # a sync source's point (0.30.0): its samples carry the source's times,
        # at the source's own spacing, which Plenum does not know
        origin = totalized.origin(formula is not None, protocol)
        row = {
            "point_id": pid,
            "point_name": name,
            "class_id": curie,
            "class_label": label,
            "building_id": building,
            "building_code": scope.building[1],
            "building_name": scope.building[2],
            "owner_id": owner_id,
            "owner_name": owner_name,
            "owner_kind": owner_kind,
            "kind": kind,
            "unit": unit,
            "totalized": totalized.effective(mark, kind, origin, iri in metered),
            "origin": origin,
            "sample_interval_s": interval_s,
            "historian_id": historian_id,
            "removed_at": None,
        }
        if device_id is not None:
            row["device_id"], row["device_name"] = device_id, device_name
        names = states(kind, labels)
        if names:
            row["states"] = names
        if pid in targets:
            row["setpoint_for_id"], row["setpoint_for_name"] = targets[pid]
        if equipment_id and equipment_id in statuses and not statuses[equipment_id][0]:
            # its equipment is out of service (0.45.0): said on the point, with the day
            cols = service.store_columns(statuses, equipment_id)
            row["equipment_in_service"] = False
            row["equipment_service_changed_at"] = cols["service_changed_at"]
        if formula is not None:
            from plenum.ops import virtual

            row["formula"] = virtual.shown(formula, virtual._inputs(cur, inputs), owner_id, cur)
        setup = {"point_id": pid, "setup": model.setups[building][pid]}
        if keep:
            setup["keep"] = keep
            if keep.get("change"):
                row["sample_interval_s"] = None
                row["heartbeat_s"] = keep["heartbeat_s"]
        scope.add("point", row)
        scope.add(SETUP, setup)
    if asked:
        for b, rows in devices.load(
            cur, held, {b: model.scopes[b].building for b in asked}
        ).items():
            for row in rows:
                model.scopes[b].add("device", row)
    core._class_rows(cur, [model.scopes[b] for b in asked], [used[b] for b in asked])
    return model
