# plenum-node-credentials

What an acquisition node (a VOLTTRON instance) needs from [Plenum](../../README.md): the stored
logins its drivers use, and its device configs kept current (`plenum-node-sync`, below).
Standard library only. It is its own small package, apart from Plenum
itself, because it is installed on the node, where Plenum is not.

## Install

Each Plenum release carries this package's wheel beside Plenum's, with the same version number.
Download `plenum_node_credentials-<version>-py3-none-any.whl` from the
[release page](https://github.com/plenum-project/plenum/releases) and, in the node's environment:

```bash
pip install plenum_node_credentials-<version>-py3-none-any.whl
```

A driver's config names a credential — `secret://plenum/lakeside` — never the secret. At start the
driver asks Plenum for it over HTTPS with the node's own token. Plenum answers only if one of that
node's connections uses the credential, and records every fetch. The login is held in memory: not
written to disk, the config store or a log. When a device refuses it, the driver calls `refresh`
and gets whatever the operator has since set in Plenum — nothing is re-pushed to the node.

## Use in a driver

```python
from plenum_node_credentials import CredentialClient, CredentialDenied, CredentialUnavailable

client = CredentialClient.from_environment()  # once per process
cred = client.get(driver_config["credential"])  # "secret://plenum/lakeside"
session.auth = (cred.username, cred.secret)
...
if response.status_code == 401:  # the password was changed in Plenum
    cred = client.refresh(driver_config["credential"])
```

`CredentialDenied` means Plenum refused (token revoked, or this node's connections don't use that
credential) — retrying won't help. `CredentialUnavailable` means Plenum couldn't be reached; a
driver that is starting should retry. A driver already polling keeps the login it holds.

## Configuration on the node

| | |
|---|---|
| `PLENUM_URL` | Plenum's address, e.g. `https://plenum.example.org`. Plain `http` is refused except to loopback. |
| `PLENUM_CA_FILE` | Plenum's CA certificate (PEM). When set it is the only trust anchor — Plenum's CA is pinned, verification is never turned off. |
| token | The node's token, issued on the Plenum host with `plenum node token CODE --out FILE`. Looked for in systemd's credential directory (`LoadCredential=plenum-node-token:…` or `LoadCredentialEncrypted=`), then `PLENUM_NODE_TOKEN_FILE`, then `$VOLTTRON_HOME/plenum-node-token`. A plain file must be mode 600. |

The token is the node's one local secret. It lets the node fetch only the credentials its own
connections use; revoke or reissue it from Plenum (Settings › Nodes, or `plenum node token`).

## Development

```bash
cd node/credentials
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"
ruff check . && ruff format --check . && pytest
```

## License

Apache 2.0.

## Keeping the node's device configs current: `plenum-node-sync`

Installed with this package. Run as the user VOLTTRON runs as, it asks Plenum for this node's
device configs every half minute, stores what changed in the platform driver's config store with
`vctl`, deletes what Plenum withdrew, and reports back. Binding a point in Plenum is then all it
takes for the node to poll it. It uses the same token, `PLENUM_URL` and `PLENUM_CA_FILE` as
above, and only ever calls Plenum: Plenum never connects to the node.

```bash
plenum-node-sync --dry-run    # what a run would store and delete; changes nothing
plenum-node-sync --once       # one ask and apply
plenum-node-sync              # the service: ask every PLENUM_SYNC_INTERVAL seconds (30)
```

| | |
|---|---|
| `VOLTTRON_HOME` | Required. The state file (`plenum-sync-state.json`) and the BACnet routes file live here. |
| `PLENUM_SYNC_INTERVAL` | Seconds between asks. Default 30, at least 5. |
| `PLENUM_SYNC_RESTART` | How the platform driver is handled around an apply: `changes` (default: stopped while device configs are stored, started after), `routes` (stored into the running driver; restarted only when the BACnet routes changed) or `never`. Only `changes` is safe for more than a device or two: the driver reschedules every poll for each device it is given while running. |
| `PLENUM_SYNC_STOP_AT` | Seconds past the minute at which the driver is stopped for an apply. Default 3: just after the minute's publish, so a short store costs one sample, not two (the driver publishes nothing until the second minute boundary after a start). `off` stops it at once. |
| `PLENUM_SYNC_VCTL` | The `vctl` to run. Default `vctl`, found on `PATH`. |
| `PLENUM_SYNC_VOLTTRON_LOG` | VOLTTRON's log, read for the polls its driver skipped. Default: the file VOLTTRON was started with (`-l`). |

Once a minute it also tells Plenum, for the Diagnostics page, how the node's machine is and how its
VOLTTRON is doing: which processes run and how many polls the driver skipped. It reads `/proc` and
the log for that and sends nothing over VOLTTRON's message bus.

On its first run it treats every device config already in the store as Plenum's, so one Plenum
no longer wants is deleted: run `--dry-run` first. Nothing is deleted because Plenum could not be
reached or refused the token. The systemd unit is in the
[runbook](../../docs/runbook.md), section 8.9.
