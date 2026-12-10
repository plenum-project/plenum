# Connector interface (draft)

Status: proposal. Nothing implements this yet: live data today comes through
VOLTTRON's drivers on a node (`architecture.md`; `runbook.md` section 8), and
this is the contract for a connector that would run inside Plenum instead.
Comments and pull requests on this document are the way to change it before
the first one lands.

As built (0.30.0): a source that is not read at all. A **sync source** is a
system that already holds samples with their own times and sends them to
Plenum over HTTPS with a token (`data-integration.md`, Sync sources;
`ops/sync.py`). Its points are held in `connection_point` like a learned
device's and its samples go where the historian writes, so it is the same
contract seen from the other side: discovery is a list it sends, a read is
a batch it sends, and health is whether it still calls.

## What a connector is

A connector talks to one kind of live source — BACnet/IP, a vendor's REST API,
a Haystack server, Modbus — and produces three things in Plenum's canonical
shape: discovered devices and points, samples, and a health report. It is a
Python package that registers itself through the `plenum.connectors` entry
point group, so `pip install plenum-connector-foo` makes `foo` available
without any change to the core.

A connector **does not** know about Postgres, Brick classes, or ClickHouse. The
core maps what the connector discovered onto the model (with human review),
schedules reads, cleans samples, and publishes.

## The contract

See `src/plenum/connectors/base.py` for the dataclasses and the `Connector`
protocol. In prose:

- `discover_devices()` enumerates devices with the source's own ids and
  whatever descriptive attributes the protocol offers (vendor, model, address).
- `discover_points(device_external_id)` enumerates points on one device: id,
  name, kind (number / bool / enum / string), unit if known, writability.
- `read(point_external_ids)` returns current `Sample`s. Implementations batch
  where the protocol allows (BACnet ReadPropertyMultiple, REST bulk reads) and
  respect per-device rate limits set by the core.
- `health()` reports reachability.

Later, and gated behind an approval step in the core: `subscribe()` for
change-of-value push, and `write()` with priority.

## Acquisition platforms as connectors

A connector need not talk to controllers itself. The preferred live path is
Eclipse VOLTTRON as the acquisition layer: its platform driver polls devices
and its Postgres historian writes `topics(topic_name, metadata)` and
`data(ts, topic_id, value_string)` rows. Plenum's VOLTTRON connector
implements this same contract by reading those tables — `discover_*` from
`topics`, `read`/history from `data` by watermark — and maps topic paths to
entities. The contract is the stable thing; what sits behind it is not.

As built (migration 0011, 2026-11-06): the historian writes into Plenum's
own database, schema `volttron`, and the `sample` view is the read side —
no copy step, no watermark. `connection` / `connection_point` / `point`
hold what this contract calls devices and points; a `learn` fills
`connection_point` (for BACnet, `connectors/bacnet_learn.py`), and a bound
`point` carries the historian topic. `read` and `health` fall out of the
view (`connection_status`, `node_status`).

As built (0.6.1): `health` is what the screens call **Ping** — per device,
from the Plenum host, the lightest request that proves the device answers
on its protocol (`ping_bacnet`, `ping_distech`; `ops.ping_devices`). It
returns `Health` with `latency_ms`. Every connector kind provides one.

As built (0.7.0): a protocol with no discovery (Modbus) has no
`discover_points`. Its points are built in Plenum and stored where learned
points are, each checked by a live read (`connectors/modbus.py`,
`ops/modbus.py`).

## Samples and status

Every connector returns the same `Sample`: point id, timestamp, value, and
four standardized status booleans — `in_alarm`, `fault`, `overridden`,
`out_of_service` — plus a free-text `quality`. A BACnet connector fills the
booleans from the object's status-flags property; a protocol with no such
concept leaves them `None`. The core never has to know which protocol a value
came from.

## Conformance

A connector is accepted when it passes the conformance suite (to be written
alongside the first connector): discovery returns stable ids across runs,
reads of unknown ids fail cleanly, batching honors the rate limit, and
`health()` reflects an unreachable source within one poll interval.

## Open questions

- Granularity of rate limiting: per device, per network, or per connector?
- Where COV renewal lives: connector or core?
- How a connector declares which status flags it can populate, so the
  completeness report can distinguish "not provided" from "never possible".
