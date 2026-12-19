"""0.45.2: Diagnostics and the sources that are not nodes. A building whose
points all come from a sync source is judged by when that source was last
in touch, as on Home, not by its newest sample in the store; and only the
nodes that read devices are listed as nodes."""

from __future__ import annotations

import datetime as dt

from plenum.ops import diagnostics as diag
from plenum.ops import stream
from tests.test_point_data import T0, _samples, _topic, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)

NOW = dt.datetime(2026, 12, 6, 12, 0, tzinfo=dt.UTC)  # three days after the samples
HOST = {"host": "plenum-1", "os": "Linux 6", "cores": 4, "cpu": 5.0}


def _streamed(w):
    """The bound building streaming, an hour of both points' samples sent."""
    db = w["db"]
    for p in ("zat", "zsp"):
        _samples(db, _topic(db, w[p]), [70.0] * 60)
    r = stream.start_streaming(db, w["building"], by="sam", commit=True, store=w["store"])
    assert r.ok, r.problems
    assert stream.stream(db, store=w["store"], now=NOW).ok


def _node(db, kind="sync"):
    """Make the node the building's points are read through another kind."""
    with db.cursor() as cur:
        cur.execute("update acquisition_node set kind = %s returning id::text", (kind,))
        nid = cur.fetchone()[0]
    db.commit()
    return nid


def _figures(db, now=NOW):
    diag.collect(db, now=now, host=HOST)
    with db.cursor() as cur:
        cur.execute(
            "select key, value from diag_sample where machine = 'plenum' and at = %s", (now,)
        )
        got = dict(cur.fetchall())
    db.rollback()
    return got


def _ids(db, now=NOW):
    return {w.id: w.text for w in diag.warnings(db, now=now).warnings}


def test_a_building_read_by_a_node_is_judged_by_its_newest_sample(bound):  # noqa: F811
    db = bound["db"]
    _streamed(bound)
    got = _figures(db)
    newest = T0 + dt.timedelta(minutes=59)
    behind = (NOW.replace(tzinfo=None) - newest).total_seconds()
    assert got["fresh_store_worst_s"] == behind and got["fresh_store_median_s"] == behind
    assert "sync_sources" not in got
    assert _ids(db)["plenum/fresh_store"] == (
        "the newest sample in the analytics store for Building A is 3 days old"
    )


def test_a_building_of_synced_points_is_judged_by_its_source_not_its_samples(bound):  # noqa: F811
    db = bound["db"]
    _streamed(bound)
    nid = _node(db, "sync")
    with db.cursor() as cur:  # the sender asked what to send an hour ago
        cur.execute(
            "insert into sync_contact (node_id, seen_at) values (%s, %s)",
            (nid, NOW - dt.timedelta(hours=1)),
        )
    db.commit()
    got = _figures(db)
    # its samples are three days old, as utility data can be: not a store behind
    assert "fresh_store_worst_s" not in got and "fresh_store_median_s" not in got
    assert got["sync_sources"] == 1 and got["fresh_sync_worst_s"] == 3600
    assert "plenum/fresh_store" not in _ids(db)
    page = diag.report(db, now=NOW)
    fresh = next(x for x in page.sections if x.id == "freshness")
    blocks = {b.title: b for g in fresh.groups for b in g.blocks}
    assert [r.text for r in blocks["Sync sources"].rows] == ["1", "60 minutes ago"]
    assert blocks["The analytics store"].rows[0].text == "no building streams points Plenum reads"


def test_an_mqtt_source_is_read_by_plenum_and_judged_by_its_samples(bound):  # noqa: F811
    db = bound["db"]
    _streamed(bound)
    nid = _node(db, "sync")
    with db.cursor() as cur:
        cur.execute(
            "insert into mqtt_source (node_id, host, port, client_id, topics, layout) "
            "values (%s, 'broker.example', 8883, 'plenum-test', array['site/#'], '{}')",
            (nid,),
        )
    db.commit()
    got = _figures(db)
    assert got["fresh_store_worst_s"] > 0 and "sync_sources" not in got


def test_only_nodes_that_read_devices_are_listed_and_counted_as_nodes(bound):  # noqa: F811
    db = bound["db"]
    with db.cursor() as cur:
        cur.execute("select code from acquisition_node")
        (code,) = (r[0] for r in cur.fetchall())
        # a sync source, as add_sync_source keeps one: a row of acquisition_node
        cur.execute(
            "insert into acquisition_node (code, label, kind) values ('utility-feed', "
            "'Utility feed', 'sync')"
        )
    db.commit()
    assert _figures(db)["nodes"] == 1
    page = diag.report(db, now=NOW)
    system = next(x for x in page.sections if x.id == "system")
    listed = [r.label for g in system.groups for b in g.blocks for r in b.rows]
    assert f"Node {code}" in listed and "Node utility-feed" not in listed
    machines = next(x for x in page.sections if x.id == "machines")
    assert [g.title.split(" (")[0] for g in machines.groups] == ["The Plenum host", f"Node {code}"]
