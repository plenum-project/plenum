"""0.48.2: Diagnostics says whether the VOLTTRON on each node keeps up (the
share of its polls on time) and stays up (restarts, stalls, what is down)."""

from __future__ import annotations

import datetime as dt

import pytest

from plenum.ops import diagnostics as diag
from plenum.ops import node_watch as watch
from tests.test_point_data import _samples, _topic, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)

NOW = dt.datetime(2026, 12, 6, 12, 0, 10, tzinfo=dt.UTC)
HOST = {"host": "plenum-1", "os": "Linux 6", "cores": 4, "cpu": 5.0}
MIN = dt.timedelta(minutes=1)


@pytest.fixture
def node(bound):  # noqa: F811
    """The bound world with its device polled each minute by a node."""
    db = bound["db"]
    with db.cursor() as cur:
        cur.execute("update connection set pushed_at = %s", (NOW - dt.timedelta(days=9),))
        cur.execute("select id::text, code from acquisition_node")
        bound["node"], bound["code"] = cur.fetchone()
        cur.execute("select interval_s from tuning_profile t join connection c on c.tuning_id=t.id")
        assert cur.fetchone()[0] == 60
    db.commit()
    return bound


def _rounds(w, minutes, end=NOW, but=()):
    """Both points of the device read on the minute, for `minutes` up to
    `end`, except the minutes ago in `but`: as the driver publishes them."""
    db = w["db"]
    last = end.replace(second=0, microsecond=0, tzinfo=None)
    for ago in range(minutes):
        if ago not in but:
            for p in ("zat", "zsp"):
                _samples(db, _topic(db, w[p]), [70.0], start=last - ago * MIN)


def _count(w, minutes, end=NOW):
    """The collector's minutes up to `end`."""
    db = w["db"]
    for ago in reversed(range(minutes)):
        r = diag.collect(db, now=end - ago * MIN, host=HOST)
        assert r.ok and not r.busy


def _figure(w, key):
    with w["db"].cursor() as cur:
        cur.execute(
            "select value from diag_sample where machine = %s and key = %s "
            "order by at desc limit 1",
            (f"node:{w['code']}", key),
        )
        row = cur.fetchone()
    w["db"].rollback()
    return row and row[0]


def _say(w, now, services=(), installed=("platform.driver", "platform.historian"), **more):
    """What plenum-node-sync posts: (name, process, minutes up[, by Plenum])."""
    db = w["db"]
    doc = {
        "version": "11.0.0rc3",
        "driver_version": "2.0.0rc9",
        "installed": list(installed),
        "services": [
            {"name": s[0], "id": s[1], "up_s": s[2] * 60, "by_plenum": len(s) > 3} for s in services
        ],
        **more,
    }
    with db.cursor() as cur:
        said = watch.record(cur, w["node"], doc, now)
        cur.execute(
            "insert into node_report (node_id, reported_at, version, figures) "
            "values (%s, %s, '0.48.2', %s) on conflict (node_id) do update set "
            "reported_at = excluded.reported_at, figures = excluded.figures",
            (w["node"], now, diag.psycopg.types.json.Jsonb({"volttron": said})),
        )
        if "skipped" in said:
            diag._write(cur, now, [(f"node:{w['code']}", "polls_skipped", said["skipped"])])
    db.commit()


def _events(w):
    with w["db"].cursor() as cur:
        cur.execute("select service, kind, by_plenum from node_event order by id")
        rows = cur.fetchall()
    w["db"].rollback()
    return rows


def _warned(w, now=NOW):
    return {x.id: x.text for x in diag.warnings(w["db"], now=now).warnings if "node" in x.id}


def _blocks(w, now=NOW):
    page = diag.report(w["db"], now=now)
    s = next(x for x in page.sections if x.id == "nodes")
    return s.groups[0], {b.title: {r.label: r.text for r in b.rows} for b in s.groups[0].blocks}


UP = (("platform", "1:1", 900), ("platform.driver", "2:2", 890), ("proxy:bacnet", "3:3", 889))


def test_every_poll_on_time(node):
    _rounds(node, 40)
    _count(node, 30)
    assert _figure(node, "polls_due") == 1 and _figure(node, "polls_got") == 1
    assert _figure(node, "on_time") == 100
    assert not _warned(node)


def test_a_reading_that_did_not_come_is_a_missed_poll(node):
    _rounds(node, 40, but=range(5, 11))
    _count(node, 30)
    assert _figure(node, "on_time") == pytest.approx(80, abs=0.1)
    [text] = [t for i, t in _warned(node).items() if i.endswith("/late")]
    assert text == f"20% of the polls on node {node['code']} were late or missed in the last hour"
    assert diag.set_line(node["db"], "late", 25).ok
    assert not _warned(node)


def test_a_poll_the_driver_skipped_counts_though_its_reading_came(node):
    """The driver publishes the last value on time when it skipped the poll."""
    _rounds(node, 40)
    _say(node, NOW - 5 * MIN, UP, skipped=6)
    _count(node, 30)
    assert _figure(node, "on_time") == pytest.approx(80, abs=0.1)
    _, blocks = _blocks(node)
    assert blocks["Polls"]["Polls the driver skipped, the last hour"] == "6"
    assert blocks["Polls"]["Rounds of readings, the last hour"] == "30 came of 30 due"


def test_no_share_before_ten_minutes_are_known(node):
    _rounds(node, 40)
    _count(node, 9)
    assert _figure(node, "on_time") is None
    _count(node, 1, NOW + MIN)
    assert _figure(node, "on_time") is not None


def test_a_device_silent_for_an_hour_is_not_late(node):
    _rounds(node, 3, end=NOW - 70 * MIN)
    _count(node, 2, NOW - 68 * MIN)
    assert _figure(node, "polls_got") == 1
    before = _figure(node, "polls_due")
    assert before == 1
    _count(node, 1)
    with node["db"].cursor() as cur:
        cur.execute("select count(*) from diag_sample where key = 'polls_due' and at = %s", (NOW,))
        assert cur.fetchone()[0] == 0
    node["db"].rollback()


def test_a_device_read_every_five_minutes_is_due_every_five(node):
    with node["db"].cursor() as cur:
        cur.execute("update tuning_profile set interval_s = 300")
    node["db"].commit()
    _rounds(node, 60, but=[m for m in range(60) if m % 5])
    _count(node, 50)
    assert _figure(node, "on_time") == pytest.approx(100, abs=0.1)


def test_a_restart_is_told_from_one_plenum_made(node):
    _say(node, NOW - 9 * MIN, UP)
    assert _events(node) == []
    _say(node, NOW - 8 * MIN, UP)
    assert _events(node) == []  # the same processes
    mine = [UP[0], ("platform.driver", "4:4", 0.5, True), ("proxy:bacnet", "5:5", 0.4)]
    _say(node, NOW - 7 * MIN, mine)
    assert _events(node) == [("platform.driver", "restart", True)]  # and its proxy with it
    # by itself; the proxy is seen a report later, and is still the same restart
    _say(node, NOW - 6 * MIN, [UP[0], ("platform.driver", "6:6", 0.5)])
    _say(node, NOW - 5 * MIN, [UP[0], ("platform.driver", "6:6", 1.5), ("proxy:bacnet", "7:7", 1)])
    assert _events(node)[1:] == [("platform.driver", "restart", False)]
    _count(node, 1)
    assert _figure(node, "restarts") == 1
    _, blocks = _blocks(node)
    p = blocks["Processes"]
    assert p["Restarts in 24 hours"] == "1"
    assert p["Restarts by Plenum, for new settings"] == "1"
    assert p["Version"] == "11.0.0rc3, driver 2.0.0rc9"
    assert list(blocks["Latest restarts and stalls"].values()) == [
        "Platform driver restarted",
        "Platform driver restarted by Plenum, for new settings",
    ]


def test_the_platform_restarting_is_one_restart(node):
    _say(node, NOW - 9 * MIN, UP)
    _say(node, NOW - 8 * MIN, [("platform", "11:1", 0.8)])  # its agents are not up yet
    _say(node, NOW - 7 * MIN, [("platform", "11:1", 1.8), ("platform.driver", "12:2", 1)])
    assert _events(node) == [("platform", "restart", False)]


def test_more_restarts_than_the_line_is_a_warning(node):
    for i in range(4):
        _say(node, NOW - (9 - i) * MIN, [UP[0], ("platform.driver", f"9:{i}", 0.5)])
    _count(node, 1)
    assert _warned(node)[f"node:{node['code']}/restarts"] == (
        f"VOLTTRON on node {node['code']} restarted or stalled 3 times in 24 hours, "
        "besides the restarts Plenum made for new settings"
    )
    assert not diag.set_line(node["db"], "restarts", -1).ok
    assert diag.set_line(node["db"], "restarts", 3).ok
    assert not _warned(node)


def test_a_process_that_stays_down_is_a_warning(node):
    _say(node, NOW - 7 * MIN, UP)
    _say(node, NOW - 6 * MIN, UP[:2])  # the proxy died; its driver never starts it again
    _say(node, NOW, UP[:2])
    assert _warned(node) == {
        f"node:{node['code']}/down:proxy:bacnet": f"the BACnet proxy on node {node['code']} "
        "has not been running for 6 minutes"
    }
    g, blocks = _blocks(node)
    assert g.warn and blocks["Processes"]["BACnet proxy"] == "not running for 6 minutes"
    # the whole platform down is one thing to say
    _say(node, NOW + MIN, ())
    late = NOW + 8 * MIN
    _say(node, late, ())
    assert list(_warned(node, late)) == [f"node:{node['code']}/down:platform"]


def test_an_agent_that_was_removed_is_not_down(node):
    agents = (*UP, ("weather", "8:8", 5))
    _say(node, NOW - 9 * MIN, agents, installed=("platform.driver", "weather"))
    _say(node, NOW - 8 * MIN, UP, installed=("platform.driver",))
    assert "weather" not in _blocks(node)[1]["Processes"]
    assert not _warned(node)


def test_a_driver_that_runs_and_reads_nothing_is_stalled(node):
    _rounds(node, 5, end=NOW - 10 * MIN)
    _say(node, NOW - 10 * MIN, UP)
    _count(node, 1, NOW - 9 * MIN)
    assert _events(node) == []
    _say(node, NOW, UP)
    _count(node, 1)
    assert _events(node) == [("platform.driver", "stall", False)]
    assert _warned(node)[f"node:{node['code']}/stalled"] == (
        f"node {node['code']} is stalled: its driver is running, and no reading has come from "
        "any of its devices for 10 minutes"
    )
    _say(node, NOW + MIN, UP)
    _count(node, 1, NOW + MIN)
    assert len(_events(node)) == 1  # the same stall
    _rounds(node, 3, end=NOW + 3 * MIN)
    _count(node, 1, NOW + 4 * MIN)
    assert not [w for w in _warned(node, NOW + 4 * MIN) if w.endswith("stalled")]


def test_a_driver_that_is_down_is_not_stalled(node):
    _rounds(node, 5, end=NOW - 10 * MIN)
    _say(node, NOW - 11 * MIN, UP)
    _count(node, 1, NOW - 9 * MIN)
    _say(node, NOW - 8 * MIN, UP[:1])
    _say(node, NOW, UP[:1])
    _count(node, 1)
    assert _events(node) == []
    assert list(_warned(node)) == [f"node:{node['code']}/down:platform.driver"]


def test_a_node_on_an_older_package_still_has_its_readings_counted(node):
    _rounds(node, 40)
    _count(node, 30)
    g, blocks = _blocks(node)
    assert "0.48.2 or later" in g.note and list(blocks) == ["Polls"]
    assert blocks["Polls"]["On time, the last hour"] == "100.0%"
    assert blocks["Polls"]["Polls the driver skipped, the last hour"] == "not known"


def test_the_page_says_when_the_log_cannot_be_read_or_the_driver_is_new(node):
    _say(node, NOW, UP, log_error="cannot read /x/volttron.log: Permission denied")
    _, blocks = _blocks(node)
    assert blocks["Polls"]["Polls the driver skipped, the last hour"] == (
        "not known: cannot read /x/volttron.log: Permission denied"
    )
    _say(node, NOW + MIN, UP, skipped=0, driver_version="3.0.0")
    g, _ = _blocks(node, NOW + MIN)
    assert "not been checked against platform driver 3.0.0" in g.blocks[0].note


def test_what_a_node_says_is_kept_only_in_the_form_it_should_have(node):
    db = node["db"]
    with db.cursor() as cur:
        assert watch.record(cur, node["node"], "nonsense", NOW) == {}
        odd = {
            "services": [1, {"name": "x"}, {"name": 5, "id": "1", "up_s": 1}],
            "skipped": -3,
            "version": ["11"],
            "log_error": "e" * 900,
            "more": "x",
        }
        said = watch.record(cur, node["node"], odd, NOW)
        assert said == {"log_error": "e" * 300}
        cur.execute("select count(*) from node_service")
        assert cur.fetchone()[0] == 0
    db.rollback()
