# plenum-node-distech

An [Eclipse VOLTTRON](https://github.com/eclipse-volttron) platform-driver interface for
**Distech ECLYPSE** controllers over their REST API — **v1 or v2, detected per controller**. It reads
every point on a controller in batched requests per poll, reports BACnet status flags when one is
set, and keeps writes off unless an operator turns them on for a device.

Status: v1 built and checked against an ECY-VAV on firmware 1.19; v2 follows what a live v2
ECLYPSE answered to two existing integrations in production use at one owner (see
*REST API v1 and v2* below for what is still unverified). Modular VOLTTRON pre-releases
(`volttron-lib-base-driver` 2.0.0rc7). Part of [Plenum](../../README.md) and released with it under
the same version number; usable on its own. The Python import path stays
`volttron.driver.interfaces.distech`, because that is where VOLTTRON looks for a driver named
`distech`.

## REST API v1 and v2

Which API a controller serves is decided at its first request and kept: `GET /api/rest` answering
JSON that names version 2 → v2; otherwise `GET /api/rest/v1/info/device` answering 200 → v1;
neither → an error naming what each step saw. By API, never by model (a v1 unit reports
`hostType: "eclypse"` too).

| | v1 | v2 |
|---|---|---|
| objects | `/api/rest/v1/protocols/bacnet/local/objects` | `/api/rest/v2/services/bacnet/local/objects` |
| bulk-read body | `propertyReferences` | `property-references` |
| bulk-read reply | bare list | `{"results": [...]}` |
| learn a type | list instances, then bulk-read them | one GET of the plural collection (`analog-values`) |
| `instance: -1` | fans out | **not** a fan-out — never sent |
| units | display label (`" cfm"`), trimmed | BACnet enum (`DegreesFahrenheit`), mapped by a fixed table; an unknown enum gives no unit and a warning |
| writes | present-value at a priority | not implemented yet |

`"NaN"` is no value (published as `None`, a gap). An error — as text in the value
(`errorClass=…`), as an error object, or as error keys — is an error for that point, never a value.

**Unverified on v2** until a live v2 poll shows them: binary and multi-state values in a bulk-read
reply (assumed the same as v1: `Active`/`Inactive`, a number), and `statusFlags` read in a v2 bulk
read.

## Why REST and not BACnet

ECLYPSE controllers speak BACnet/IP too, and VOLTTRON's BACnet driver works with them. The REST API
gives the same objects over HTTPS with no broadcast, no BBMD, and with `read-property-multiple`
taking the whole device in one call — on a VAV with 167 points, 1.4 s for values and 2.3 s for values
plus status flags. Where an owner's network allows unicast UDP 47808 both work; where it doesn't, or
where the operator prefers one authenticated channel per controller, this driver is the path.

## Install

Each Plenum release carries this package's wheel beside Plenum's. Download
`plenum_node_distech-<version>-py3-none-any.whl` from the
[release page](https://github.com/plenum-project/plenum/releases) and, in the node's environment:

```bash
pip install --pre plenum_node_distech-<version>-py3-none-any.whl   # --pre: the platform driver it needs is a pre-release
```

The platform driver must be installed and running (`vctl install volttron-platform-driver
--vip-identity platform.driver --start`). `driver_type: distech` resolves to this package.

## Credentials

Logins never go in the config store. A device config names a *credential*:

- **`secret://plenum/<name>`** — fetched from Plenum's credential store with the node's own token
  by [`plenum-node-credentials`](../credentials/README.md) (its wheel is on the same release page;
  `PLENUM_URL`, `PLENUM_CA_FILE` and the token as that package describes), held in memory only. When
  a controller refuses the login (401) the driver fetches it once more, so a password replaced in
  Plenum reaches the node without touching it.
- **a bare name `N`** — without Plenum: the login comes from `DISTECH_N_USER` / `DISTECH_N_PASS`
  in the platform's environment.

## Configure one controller

Generate the registry and device config from the controller itself (read-only):

```bash
distech-registry 10.0.0.9 --credential lakeside --out ./ls01-vav-101
```

That writes `LS01-VAV-101.csv` (one row per point: name, units, object type, instance) and
`LS01-VAV-101.config`:

```json
{
  "driver_type": "distech",
  "driver_config": {
    "host": "10.0.0.9",
    "credential": "lakeside",
    "verify_tls": false,
    "read_status_flags": true,
    "write_enabled": false
  },
  "registry_config": "config://LS01-VAV-101.csv",
  "interval": 300,
  "timezone": "UTC"
}
```

Store both and the platform driver starts polling:

```bash
vctl config store platform.driver LS01-VAV-101.csv ls01-vav-101/LS01-VAV-101.csv --csv
vctl config store platform.driver devices/lakeside/LS01-VAV-101 ls01-vav-101/LS01-VAV-101.config
```

The platform driver publishes each poll to `devices/<path>/multi` as a `[values, metadata]` pair.
Agents don't start with the platform until they're enabled: `vctl enable <uuid>` on the platform
driver (and the historian) once, so a restart brings polling back on its own.

A property the controller cannot read comes back as the text `errorClass=..., errorCode=...` in place
of a value; the driver reports it in the poll's error map instead of publishing it.

### Device config keys

| key | default | meaning |
|---|---|---|
| `host` | — | controller address (IP or name) |
| `credential` | — | `secret://plenum/<name>`, or a name N: `DISTECH_N_USER` / `DISTECH_N_PASS` |
| `scheme`, `verify_tls` | `https`, `false` | controllers ship self-signed certificates |
| `timeout`, `retries` | 10 s, 2 | per request; retries on connection errors and 5xx |
| `max_per_request` | 100 | property references per request; 0 = all points in one |
| `read_status_flags` | `true` | read each value point's status flags; publish `<point>.statusFlags` only when one is set |
| `read_reliability` | `false` | add a `<point>.reliability` companion too |
| `write_enabled` | `false` | allow present-value writes on points marked `Writable` |
| `min_priority` | 8 | lowest (most forceful) BACnet priority a write may use |

### Registry columns

`Volttron Point Name`, `Units`, `Unit Details`, `Object Type` (`analogInput` or `analog-input`),
`Instance`, `Property` (default `presentValue`), `Writable`, `Write Priority` (default 16), `Notes`.

## What a poll publishes

`read-property-multiple` requests of up to `max_per_request` references each (100: a 167-point VAV
is two). Present-values come back typed — analog as float (a `NaN` is
published as a gap, not a number), binary as bool, multi-state as the state number or its text.
With `read_status_flags` on, each value point's flags are read in the same request, and a companion
`<name>.statusFlags` holding the BACnet four-slot string — e.g. `[,fault,,]` for `[in-alarm, fault,
overridden, out-of-service]` — is published **only when a flag is set**, and once more as `[,,,]`
when it clears. Flags are almost always clear, so the historian is not doubled; a consumer reads a
missing companion as "all clear". VOLTTRON has no per-sample status channel, so a companion point is
how the flags reach the bus; `volttron.driver.interfaces.distech.distech.parse_status_flags` turns the
string into four booleans.

## Writes

Off by default. With `write_enabled: true` on the device, `set_point` writes present-value at the
point's `Write Priority` (or the `priority` keyword), refused below `min_priority`; `revert_point`
writes the last polled clean value back. Reading never touches the controller's state. REST API v1
only for now; a write to a v2 controller is refused.

## Development

```bash
cd node/distech
python -m venv .venv && . .venv/bin/activate
pip install --pre -e ".[dev]"
ruff check . && ruff format --check . && pytest
```

Tests run against a fake controller whose responses are copied from a real ECY-VAV; no hardware
needed. CI runs the same on Python 3.10–3.12. Add a recorded response shape to the fake in
`tests/conftest.py` when a real controller does something the fake does not. The driver stays within
the VOLTTRON `BaseInterface` contract.

## License

Apache 2.0.
