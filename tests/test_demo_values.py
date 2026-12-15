"""0.40.0: `plenum demo values` (docs/demo.md). Made-up values for the sample
building's points, written where a node's historian writes: only for the
sample building, a dry run until told, the same for the same minute, going
on from where it stopped, with the planted faults in, and said to be made
up wherever a front reports it."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

import pytest

from plenum import cli, ops
from plenum.ops import demo as demo_ops
from plenum.ops import demo_values

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TEST_URL  # noqa: E402

pytest.importorskip("brickschema")

# a Tuesday evening by the building's clock, so the week behind it has working days
NOW = dt.datetime(2026, 12, 16, 2, 30)


def _stored(db, topic=None):
    with db.cursor() as cur:
        cur.execute(
            "select count(*), min(d.ts), max(d.ts) from volttron.data d "
            "join volttron.topics t on t.topic_id = d.topic_id "
            "where t.topic_name like %s",
            (topic or "demo/%",),
        )
        got = cur.fetchone()
    db.rollback()
    return got


def test_values_go_only_to_the_sample_building(db):
    r = demo_values.simulate(db, commit=True, now=NOW)
    assert not r.ok and "sample building is not here" in r.problems[0]
    assert _stored(db)[0] == 0
    assert ops.status(db).simulated_values is False


def test_a_dry_run_counts_and_writes_nothing(db):
    assert demo_ops.demo(db, commit=True).committed
    r = demo_values.simulate(db, now=NOW)
    assert r.ok and not r.committed and r.points == 30
    assert r.samples == 30 * (7 * 1440 + 1)
    assert _stored(db)[0] == 0
    assert ops.status(db).simulated_values is False


def test_a_week_is_written_then_only_what_is_new(db):
    assert demo_ops.demo(db, commit=True).committed
    r = demo_values.simulate(db, commit=True, now=NOW)
    assert r.ok and r.committed and r.started, r.problems
    n, first, last = _stored(db)
    assert n == r.samples and first == NOW - dt.timedelta(days=7) and last == NOW
    # the planted faults leave samples out, and only those
    assert 0 < 30 * (7 * 1440 + 1) - n < 1500
    # the same minute again: nothing
    again = demo_values.simulate(db, commit=True, now=NOW)
    assert again.ok and not again.committed and again.samples == 0
    # five minutes on: five minutes of every point
    more = demo_values.simulate(db, commit=True, now=NOW + dt.timedelta(minutes=5))
    assert more.committed and not more.started and more.samples == 150
    assert _stored(db)[2] == NOW + dt.timedelta(minutes=5)


def test_the_same_minute_always_has_the_same_values(db):
    start = NOW - dt.timedelta(days=7)
    at = NOW - dt.timedelta(days=2, hours=3)
    assert demo_values.values(at, start) == demo_values.values(at, start)
    day = demo_values.values(dt.datetime(2026, 12, 14, 20, 0), start)  # Monday noon there
    night = demo_values.values(dt.datetime(2026, 12, 14, 10, 0), start)  # 2 am there
    assert day["demo/AHU_1/SF-STS"] == 1 and night["demo/AHU_1/SF-STS"] == 0
    assert day["demo/VAV_101/SA-FLOW"] > 0 and night["demo/VAV_101/SA-FLOW"] == 0
    assert 50 < day["demo/AHU_1/SA-T"] < 60


def test_the_planted_faults_are_in_the_values():
    start = NOW - dt.timedelta(days=7)
    by_kind = {f[5]: f for f in demo_values._FAULTS if f[1]}
    for kind, (device, name, days, hour, hours, *_rest) in by_kind.items():
        topic = f"demo/{device}/{name}"
        begin = demo_values._begins(start, days, hour)
        assert begin.weekday() < 5 or (begin + demo_values._LOCAL).weekday() < 5
        assert start < begin < NOW, kind
        inside = demo_values.values(begin + dt.timedelta(minutes=1), start)
        before = demo_values.values(begin - dt.timedelta(minutes=1), start)
        if kind == "gap":
            assert topic not in inside and topic in before
        elif kind == "wild":
            assert inside[topic] == -196.6
        elif kind == "spike":
            assert inside[topic] - before[topic] > 20
        elif kind == "flat":
            end = begin + dt.timedelta(hours=hours) - dt.timedelta(minutes=1)
            assert inside[topic] == demo_values.values(end, start)[topic]
    # a whole device stops: none of its points is there
    device, _, days, hour, *_rest = next(f for f in demo_values._FAULTS if f[1] is None)
    inside = demo_values.values(demo_values._begins(start, days, hour), start)
    assert not [t for t in inside if t.startswith(f"demo/{device}/")]


def test_every_point_of_the_sample_is_said_to_be_what_it_is(db):
    assert demo_ops.demo(db, commit=True).committed
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from point p join entity e on e.id = p.id "
            "join brick_class b on b.iri = e.brick_class where b.curie = 'brick:Point'"
        )
        assert cur.fetchone()[0] == 0
        cur.execute(
            "select b.curie from point p join entity e on e.id = p.id "
            "join brick_class b on b.iri = e.brick_class where p.topic = 'demo/AHU_1/SA-T'"
        )
        assert cur.fetchone()[0] == "brick:Supply_Air_Temperature_Sensor"
    db.rollback()
    assert demo_ops.classify(db) == []  # nothing left to say


def test_every_front_says_the_values_are_made_up(db, capsys):
    assert demo_ops.demo(db, commit=True).committed
    assert demo_values.simulate(db, commit=True, now=NOW, days=1).committed
    assert ops.status(db).simulated_values is True
    assert "## The values are simulated" in ops.wiki(db, demo_ops.BUILDING).text
    assert "No values." not in ops.wiki(db, demo_ops.BUILDING).text
    assert cli.main(["--database-url", TEST_URL, "status"]) == 0
    assert "simulated" in capsys.readouterr().out


def test_the_command_is_a_dry_run_until_told(db, capsys):
    assert demo_ops.demo(db, commit=True).committed
    assert cli.main(["--database-url", TEST_URL, "demo", "values", "--days", "1"]) == 0
    out = capsys.readouterr().out
    assert "would write" in out and "dry run" in out and "planted" in out
    assert _stored(db)[0] == 0
    assert cli.main(["--database-url", TEST_URL, "demo", "values", "--days", "1", "--commit"]) == 0
    assert "wrote" in capsys.readouterr().out and _stored(db)[0] > 30 * 1400
    assert cli.main(["--database-url", TEST_URL, "demo", "values", "--days", "99"]) == 1
