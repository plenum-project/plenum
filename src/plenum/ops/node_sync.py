"""A node keeps its own driver configs current (0.18.0).

The node asks (`config_for_node`), stores what changed with `vctl`, and says
what happened (`report_from_node`). Both are called with the node's token and
nothing else: a node can read and report on its own configs only, and there
is nothing here it can use to change the model.

Plenum never reaches into a node. That is what lets one Plenum serve nodes on
other hosts and other networks with the same code: the node needs HTTPS to
Plenum, which it already has for its logins, and Plenum needs nothing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import psycopg

from plenum.ops.credentials import Denied, _event, node_for_token

# what a node may send back is stored and shown, so it is bounded
MAX_ERROR = 2000
MAX_PATHS = 20000
REVISION = re.compile(r"^[0-9a-f]{32}$")


@dataclass
class NodeConfig:
    node: str
    revision: str
    unchanged: bool = False
    devices: list[dict] = field(default_factory=list)
    routes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        if self.unchanged:
            return {"node": self.node, "revision": self.revision, "unchanged": True}
        return {
            "node": self.node,
            "revision": self.revision,
            "unchanged": False,
            "devices": self.devices,
            "routes": self.routes,
        }


def _timezone(conn: psycopg.Connection) -> str:
    from plenum.ops.settings import get_setting

    return get_setting(conn, "timezone") or "UTC"


def wanted_revision(conn: psycopg.Connection, node: str) -> str:
    """The revision the node should be on now."""
    from plenum.connectors.volttron import node_config

    return node_config(conn, node, _timezone(conn))["revision"]


def _refused(conn: psycopg.Connection, peer: str | None) -> None:
    """A call with an unknown or revoked token goes on the same trail as a
    refused login fetch (`plenum secrets events`)."""
    conn.rollback()
    with conn.cursor() as cur:
        _event(cur, "denied", actor=peer, detail="device configs: unknown or revoked token")
    conn.commit()


def config_for_node(
    conn: psycopg.Connection, token: str, have: str | None = None, peer: str | None = None
) -> NodeConfig:
    """The configs of the node this token belongs to. `have` is the revision
    the node already applied: when it is still the wanted one the answer says
    so and carries no configs. Raises `Denied` for an unknown or revoked
    token."""
    from plenum.connectors.volttron import node_config

    with conn.cursor() as cur:
        try:
            _tid, nid, code = node_for_token(cur, token)
        except Denied:
            _refused(conn, peer)
            raise
        cur.execute("update acquisition_node set config_checked_at = now() where id = %s", (nid,))
    conn.commit()
    doc = node_config(conn, nid, _timezone(conn))
    if have and have == doc["revision"]:
        return NodeConfig(node=code, revision=doc["revision"], unchanged=True)
    return NodeConfig(
        node=code, revision=doc["revision"], devices=doc["devices"], routes=doc["routes"]
    )


def _paths(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [p for p in value[:MAX_PATHS] if isinstance(p, str) and p]


def report_from_node(
    conn: psycopg.Connection, token: str, report: dict, peer: str | None = None
) -> dict:
    """What a node says after an apply: the revision it is on, the device
    paths it stored and deleted, and an error if any step failed.

    A device is marked pushed only when the node says it stored it, and only
    if it is one of this node's devices. The node's revision is recorded only
    for a clean apply, so a node that failed part-way stays "behind" and is
    asked again."""
    revision = report.get("revision") if isinstance(report, dict) else None
    if not isinstance(revision, str) or not REVISION.match(revision):
        raise ValueError("a report names the revision it applied")
    stored = _paths(report.get("stored"))
    deleted = _paths(report.get("deleted"))
    error = report.get("error")
    error = str(error)[:MAX_ERROR] if error else None
    with conn.cursor() as cur:
        try:
            _tid, nid, code = node_for_token(cur, token)
        except Denied:
            _refused(conn, peer)
            raise
        if stored:
            cur.execute(
                "update connection set pushed_at = now() "
                "where node_id = %s and device_path = any(%s)",
                (nid, stored),
            )
        if deleted:
            cur.execute(
                "update connection set pushed_at = null "
                "where node_id = %s and device_path = any(%s)",
                (nid, deleted),
            )
        if error:
            cur.execute(
                "update acquisition_node set config_error = %s, config_checked_at = now() "
                "where id = %s",
                (error, nid),
            )
        else:
            cur.execute(
                "update acquisition_node set config_revision = %s, config_applied_at = now(), "
                "config_checked_at = now(), config_error = null where id = %s",
                (revision, nid),
            )
    conn.commit()
    return {"node": code, "recorded": True}
