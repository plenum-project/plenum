"""0.19.1: sampling rules. Which of a point's samples are kept in the store.

The building is test_point_data's: VAV-201 with a zone temperature sensor
(a number) and its setpoint, published through its mechanical area."""

# ruff: noqa: F811 - the fixtures are imported, then named as arguments
import datetime as dt

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import sampling, stream
from plenum.publish import design
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in
from tests.test_point_data import (  # noqa: F401  (fixtures)
    NOW,
    T0,
    _run,
    _samples,
    _start,
    _state,
    _topic,
    bound,
)
from tests.test_points import ZAT, ZSP, world  # noqa: F401  (fixture)

SENSOR = "brick:Sensor"


def _rules(db):
    return {r.group: r for r in sampling.sampling_rules(db).rules}


DEFAULTS = ["kind:number", "kind:bool", "kind:enum", "all"]


def test_plenum_ships_with_defaults_by_kind_of_value(bound):
    db = bound["db"]
    got = sampling.sampling_rules(db)
    assert [(r.group, r.group_words, r.words, r.points, r.default) for r in got.rules] == [
        ("kind:number", "analog points (numbers)", "every sample", 2, True),
        ("kind:bool", "binary points", "on change, and at least every hour", 0, True),
        ("kind:enum", "multi-state points", "on change, and at least every hour", 0, True),
        ("all", "any other point", "every sample", 0, True),
    ]
    assert (got.points, got.read_every) == (2, "every minute")
    r = sampling.remove_sampling_rule(db, "all", commit=True)
    assert not r.ok and "cannot be removed" in r.problems[0]
    # a building of analog points is kept as it was before there were rules
    _start(bound)
    assert _state(db, bound["building"]).status == "current"
    row = bound["store"].tables["point"][0]
    assert row["sample_interval_s"] == 60 and "heartbeat_s" not in row


def test_a_binary_point_is_kept_on_change_by_default(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    r = ops.bind_points(
        db,
        bound["vav"],
        [
            {"point": bound["cp"]["OCC"], "brick_class": SENSOR, "qualifier": "Occupancy"},
            {"point": bound["cp"]["MODE"], "brick_class": SENSOR, "qualifier": "Mode"},
        ],
        commit=True,
    )
    assert r.ok, r.problems
    occ, mode = (p.id for p in r.points)
    got = {x.group: x.points for x in sampling.sampling_rules(db).rules}
    assert got == {"kind:number": 2, "kind:bool": 1, "kind:enum": 1, "all": 0}
    _start(bound)
    rows = {x["point_id"]: x for x in store.tables["point"]}
    assert rows[occ]["sample_interval_s"] is None and rows[occ]["heartbeat_s"] == 3600
    assert rows[mode]["heartbeat_s"] == 3600 and rows[bound["zat"]]["sample_interval_s"] == 60
    start = dt.datetime(2026, 12, 3, 8, 0)
    _samples(db, _topic(db, occ), [True] * 20 + [False] * 10 + [True] * 75, start=start)
    _samples(db, _topic(db, bound["zat"]), [70.0] * 75, start=start)
    assert _run(bound).rows == 75 + 4
    mine = sorted(
        (d for d in store.rows("point_data") if str(d["point_id"]) == occ), key=lambda d: d["ts"]
    )
    assert [(d["ts"].hour, d["ts"].minute, d["val_bool"]) for d in mine] == [
        (8, 0, True),  # its first
        (8, 20, False),  # it changed
        (8, 30, True),  # and changed back
        (9, 30, True),  # the heartbeat: an hour after the last one kept
    ]
    # an owner who wants every minute of them says so
    r = sampling.set_sampling_rule(db, "binary points", commit=True)
    assert (r.before, r.rule.words) == ("on change, and at least every hour", "every sample")
    assert r.points_changed == 1 and _state(db, b).status == "changed"


def test_the_defaults_reach_a_building_that_was_streaming_through_a_publish(bound):
    """What the upgrade does: nothing is kept differently until a person publishes."""
    db, store, b = bound["db"], bound["store"], bound["building"]
    with db.cursor() as cur:  # as 0.19.1 left it: one rule, every sample
        cur.execute("delete from sampling_rule where target = 'kind'")
    db.commit()
    occ = (
        ops.bind_points(
            db, bound["vav"], [{"point": bound["cp"]["OCC"], "brick_class": SENSOR}], commit=True
        )
        .points[0]
        .id
    )
    _start(bound)
    _samples(db, _topic(db, occ), [True] * 10)
    assert _run(bound).rows == 10
    with db.cursor() as cur:  # migration 0052
        cur.execute(
            "insert into sampling_rule (target, value_kind, keep, heartbeat_minutes, set_by) "
            "values ('kind', 'bool', 'change', 60, 'plenum')"
        )
    db.commit()
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 3, 0)
    _samples(db, _topic(db, occ), [True] * 10, start=T0 + dt.timedelta(minutes=10))
    assert _run(bound).rows == 10  # still as published
    assert pub.publish(db, "points", b, commit=True, store=store).committed
    _samples(db, _topic(db, occ), [True] * 10, start=T0 + dt.timedelta(minutes=20))
    assert _run(bound).rows == 1  # the first under the rule, then nothing: it did not change
    assert len(store.rows("point_data")) == 21  # and what was in the store stayed


def test_a_rule_is_set_by_group_with_a_dry_run_that_counts(bound):
    db = bound["db"]
    dry = sampling.set_sampling_rule(db, "setpoints", every_minutes=5, by="sam")
    assert dry.ok and not dry.committed
    assert (dry.rule.group, dry.rule.words, dry.before) == (
        "brick:Setpoint",
        "every 5 minutes, on the clock",
        None,
    )
    assert dry.points_changed == 1 and [(c.building, c.points) for c in dry.buildings] == [
        ("Building A", 1)
    ]
    assert "next publish" in dry.note and list(_rules(db)) == DEFAULTS  # nothing was written
    assert sampling.set_sampling_rule(db, "Setpoint", every_minutes=5, by="sam", commit=True).ok
    rule = _rules(db)["brick:Setpoint"]
    assert (rule.points, rule.set_by, rule.group_words, rule.default) == (
        1,
        "sam",
        "Setpoint",
        False,
    )
    assert _rules(db)["kind:number"].points == 1
    # the same group again replaces its rule; the count is of points kept differently
    again = sampling.set_sampling_rule(db, "brick:Setpoint", every_minutes=15, commit=True)
    assert again.before == "every 5 minutes, on the clock" and again.points_changed == 1
    same = sampling.set_sampling_rule(db, "brick:Setpoint", every_minutes=15)
    assert same.ok and same.points_changed == 0
    gone = sampling.remove_sampling_rule(db, "Setpoint", commit=True)
    assert gone.committed and gone.points_changed == 1 and list(_rules(db)) == DEFAULTS


def test_what_is_asked_for_is_checked(bound):
    db = bound["db"]
    for kwargs, said in (
        ({"group": "Fan"}, "unknown group"),
        ({"group": "brick:Equipment"}, "a class of point"),
        ({"group": "bool", "every_minutes": 5, "on_change": True}, "not both"),
        ({"group": "bool", "heartbeat_minutes": 30}, "goes with on_change"),
        ({"group": "bool", "every_minutes": 0}, "from 1 to 1440"),
    ):
        r = sampling.set_sampling_rule(db, commit=True, **kwargs)
        assert not r.ok and said in r.problems[0], kwargs
    assert not sampling.remove_sampling_rule(db, "string", commit=True).ok  # it has no rule
    assert not sampling.remove_sampling_rule(db, "Setpoint", commit=True).ok
    assert list(_rules(db)) == DEFAULTS
    # a kind is asked for the way a person says it
    for said in ("analog points", "numbers", "kind:number"):
        assert sampling.set_sampling_rule(db, said).rule.group == "kind:number", said
    for said in ("binary", "digital points", "bool"):
        assert sampling.set_sampling_rule(db, said).rule.group == "kind:bool", said
    assert sampling.set_sampling_rule(db, "multi-state points").rule.group == "kind:enum"


def test_the_most_specific_rule_decides(bound):
    db = bound["db"]

    def kept(point):
        with db.cursor() as cur:
            got = sampling.point_rule(cur, bound[point])
        db.rollback()
        return got

    numbers = "analog points (numbers)"
    assert kept("zat") == ("every sample", numbers, True)
    sampling.set_sampling_rule(db, "number", every_minutes=30, commit=True)
    assert kept("zat") == ("every 30 minutes, on the clock", numbers, True)
    # a class beats a kind, and the nearer class beats the one further up
    sampling.set_sampling_rule(db, SENSOR, every_minutes=10, commit=True)
    assert kept("zat") == ("every 10 minutes, on the clock", "Sensor", False)
    assert kept("zsp") == ("every 30 minutes, on the clock", numbers, True)
    assert sampling.set_sampling_rule(db, "temperature sensors", on_change=True, commit=True).ok
    assert kept("zat") == ("on change, and at least every hour", "Temperature Sensor", False)
    sampling.set_sampling_rule(db, ZAT, commit=True)  # every sample, for this class alone
    assert kept("zat") == ("every sample", "Zone Air Temperature Sensor", False)
    assert {r.group: r.points for r in sampling.sampling_rules(db).rules} == {
        "kind:number": 1,
        "kind:bool": 0,
        "kind:enum": 0,
        "all": 0,
        SENSOR: 0,
        "brick:Temperature_Sensor": 0,
        ZAT: 1,
    }
    # without a rule for its kind a point falls to the one for any other point
    assert sampling.remove_sampling_rule(db, "number", commit=True).committed
    assert kept("zsp") == ("every sample", "any other point", True)


def test_a_rule_waits_for_the_buildings_points_to_be_published(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    zsp = _topic(db, bound["zsp"])
    _samples(db, zsp, [72] * 10)
    _start(bound)
    assert _run(bound).rows == 10
    sampling.set_sampling_rule(db, "Setpoint", every_minutes=5, commit=True)
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 2, 0)  # changed, and not held
    _samples(db, zsp, [72] * 10, start=T0 + dt.timedelta(minutes=10))
    assert _run(bound).rows == 10  # as published: every sample still
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    row = next(r for r in store.tables["point"] if r["point_id"] == bound["zsp"])
    assert row["sample_interval_s"] == 300 and "heartbeat_s" not in row
    assert _state(db, b).status == "current"
    # from here one per five minutes, on the clock: 11:20, 11:25
    _samples(db, zsp, [72] * 10, start=T0 + dt.timedelta(minutes=20))
    r = _run(bound)
    assert r.rows == 2 and r.buildings[0].caught_up
    mine = [d for d in store.rows("point_data") if str(d["point_id"]) == bound["zsp"]]
    assert [d["ts"].minute for d in mine[20:]] == [20, 25]
    assert _run(bound).rows == 0  # the ones left out are done with, not waiting
    with db.cursor() as cur:
        cur.execute(
            "select sent_through, rows_sent from point_stream where point_id = %s", (bound["zsp"],)
        )
        assert cur.fetchone() == (T0 + dt.timedelta(minutes=29), 22)
    db.rollback()


def test_an_interval_holds_across_batches_and_gaps(bound, monkeypatch):
    db, store, b = bound["db"], bound["store"], bound["building"]
    sampling.set_sampling_rule(db, "Sensor", every_minutes=15, commit=True)
    _start(bound)
    zat = _topic(db, bound["zat"])
    start = dt.datetime(2026, 12, 3, 8, 7)  # not on a mark: the first one is kept
    _samples(db, zat, [70.0 + i for i in range(60)], start=start)
    monkeypatch.setattr(stream, "TARGET_ROWS", 40)  # twenty minutes a batch for two points
    r = _run(bound)
    assert r.buildings[0].batches >= 3  # 8:07 to 9:06, twenty minutes a batch
    mine = sorted(d["ts"] for d in store.rows("point_data") if str(d["point_id"]) == bound["zat"])
    assert [(t.hour, t.minute) for t in mine] == [(8, 7), (8, 15), (8, 30), (8, 45), (9, 0)]
    # a gap over a mark: the first sample after it stands for that interval
    _samples(db, zat, [99.0, 99.5], start=dt.datetime(2026, 12, 3, 9, 17))
    assert _run(bound).rows == 1
    last = max(store.rows("point_data"), key=lambda d: d["ts"])
    assert (last["ts"].minute, last["val_num"]) == (17, 99.0)
    assert _state(db, b).newest_sent == dt.datetime(2026, 12, 3, 9, 17, tzinfo=dt.UTC)


def test_on_change_keeps_a_change_and_a_heartbeat(bound):
    db, store = bound["db"], bound["store"]
    r = sampling.set_sampling_rule(db, "number", on_change=True, heartbeat_minutes=30, commit=True)
    assert r.rule.words == "on change, and at least every 30 minutes"
    _start(bound)
    row = next(r for r in store.tables["point"] if r["point_id"] == bound["zat"])
    assert row["sample_interval_s"] is None and row["heartbeat_s"] == 1800
    zat = _topic(db, bound["zat"])
    start = dt.datetime(2026, 12, 3, 8, 0)
    # flat for 45 minutes, a step, then flat
    _samples(db, zat, [70.0] * 45 + [71.0] * 15, start=start)
    # a status flag changing is a change too
    _samples(db, zat + ".statusFlags", ["[,,overridden,]"], start=start + dt.timedelta(minutes=50))
    assert _run(bound).rows == 5
    mine = sorted(
        (d for d in store.rows("point_data") if str(d["point_id"]) == bound["zat"]),
        key=lambda d: d["ts"],
    )
    assert [(d["ts"].hour, d["ts"].minute, d["val_num"], d["overridden"]) for d in mine] == [
        (8, 0, 70.0, None),  # its first
        (8, 30, 70.0, None),  # the heartbeat
        (8, 45, 71.0, None),  # the value changed
        (8, 50, 71.0, True),  # a flag changed
        (8, 51, 71.0, None),  # and changed back
    ]
    # the last kept is remembered: nothing more until a change or the heartbeat
    _samples(db, zat, [71.0] * 20, start=start + dt.timedelta(minutes=60))
    assert _run(bound).rows == 0
    _samples(db, zat, [71.0] * 5, start=start + dt.timedelta(minutes=80))
    assert _run(bound).rows == 1  # 9:21, thirty minutes after 8:51


def test_a_batch_the_store_took_is_not_sent_again_under_a_rule(bound):
    db, store = bound["db"], bound["store"]
    sampling.set_sampling_rule(db, "Sensor", every_minutes=5, commit=True)
    _start(bound)
    zat = _topic(db, bound["zat"])
    _samples(db, zat, [70.0] * 12)
    store.lose_ack = True
    assert not _run(bound).ok
    r = _run(bound, now=NOW + dt.timedelta(minutes=5))
    assert r.ok and r.rows == 3 and len(store.batches["point_data"]) == 1
    assert [d["ts"].minute for d in store.rows("point_data")] == [0, 5, 10]
    _samples(db, zat, [70.0] * 5, start=T0 + dt.timedelta(minutes=12))
    assert _run(bound, now=NOW + dt.timedelta(minutes=10)).rows == 1  # 11:15, and no repeat
    assert [d["ts"].minute for d in store.rows("point_data")] == [0, 5, 10, 15]


def test_a_rule_on_a_class_that_is_gone_decides_nothing(bound):
    db = bound["db"]
    sampling.set_sampling_rule(db, "Setpoint", every_minutes=5, commit=True)
    with db.cursor() as cur:  # as a newer Brick that renamed the class would leave it
        cur.execute(
            "update sampling_rule set class_curie = 'brick:Set_Point' where target = 'class'"
        )
    db.commit()
    rule = _rules(db)["brick:Set_Point"]
    assert rule.points == 0 and "decides nothing" in rule.problem
    assert _rules(db)["kind:number"].points == 2


def test_the_store_says_how_a_point_is_kept():
    cols = {c.name: c for c in design.POINT.columns}
    assert "kept" in cols["sample_interval_s"].description
    assert "carry the last one forward" in cols["heartbeat_s"].description
    assert cols["heartbeat_s"].nullable


def test_the_rules_are_read_by_anyone_and_shown_on_a_point(bound):
    if not TEST_URL:
        pytest.skip("PLENUM_TEST_DATABASE_URL not set")
    db = bound["db"]
    sampling.set_sampling_rule(db, "Setpoint", every_minutes=5, by="sam", commit=True)
    app = build_app(TEST_URL)
    viewer = signed_in(app, "viewer")
    got = viewer.get("/api/sampling").json()
    assert [(r["group_words"], r["words"], r["points"], r["default"]) for r in got["rules"]] == [
        ("analog points (numbers)", "every sample", 1, True),
        ("binary points", "on change, and at least every hour", 0, True),
        ("multi-state points", "on change, and at least every hour", 0, True),
        ("any other point", "every sample", 0, True),
        ("Setpoint", "every 5 minutes, on the clock", 1, False),
    ]
    assert got["read_every"] == "every minute"
    point = ops.tree(db, bound["zsp"], 0).roots[0].point
    assert (point["kept"], point["kept_by"], point["kept_default"]) == (
        "every 5 minutes, on the clock",
        "Setpoint",
        False,
    )
