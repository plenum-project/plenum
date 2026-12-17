"""0.19.0: point data. A person starts a building; its samples then flow.

The building here is test_points' world: one room, two VAVs, one controller
with learned points (ZN-T, ZN-T-SP, DMPR-POS, OCC, MODE)."""

import datetime as dt
import json
import uuid
from urllib.parse import urlparse

import pytest

from plenum import ops
from plenum.db import connect
from plenum.ops import publish as pub
from plenum.ops import stream
from plenum.publish import clickhouse, design
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in
from tests.test_points import BRICK_POINTS, ZAT, ZSP, world  # noqa: F401  (fixture)
from tests.test_publish import CLICKHOUSE_URL, FakeStore

assert BRICK_POINTS  # the fixture loads it

NOW = dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.UTC)
T0 = dt.datetime(2026, 12, 3, 11, 0)  # an hour of samples, a minute apart, UTC


def _samples(db, topic, values, start=T0, step=60):
    """Rows as the historian writes them: (time, raw value as JSON text)."""
    with db.cursor() as cur:
        cur.execute(
            "insert into volttron.topics (topic_name) values (%s) "
            "on conflict (topic_name) do update set topic_name = excluded.topic_name "
            "returning topic_id",
            (topic,),
        )
        tid = cur.fetchone()[0]
        for i, v in enumerate(values):
            cur.execute(
                "insert into volttron.data (ts, topic_id, value_string) values (%s, %s, %s)",
                (start + dt.timedelta(seconds=i * step), tid, json.dumps(v)),
            )
    db.commit()


def _topic(db, point_id):
    with db.cursor() as cur:
        cur.execute("select topic from point where id = %s", (point_id,))
        topic = cur.fetchone()[0]
    db.rollback()
    return topic


def _clear(db):
    """The historian's tables outlive a test's schema: leave them as found."""
    with db.cursor() as cur:
        cur.execute("delete from volttron.data; delete from volttron.topics")
        cur.execute("drop table if exists volttron.data_20260901, volttron.data_20260902")
    db.commit()


@pytest.fixture
def bound(world):  # noqa: F811
    """The world with two points on VAV-201, and the building published
    through its mechanical area."""
    db, cp = world["db"], world["cp"]
    _clear(db)
    r = ops.bind_points(
        db,
        world["vav"],
        [{"point": cp["ZN-T"], "brick_class": ZAT}, {"point": cp["ZN-T-SP"], "brick_class": ZSP}],
        by="sam",
        commit=True,
    )
    assert r.committed
    world["zat"], world["zsp"] = (p.id for p in r.points)
    world["store"] = store = FakeStore()
    for area in ("spatial", "mechanical"):
        assert pub.publish(db, area, world["building"], by="sam", commit=True, store=store).ok
    yield world
    db.rollback()
    _clear(db)


def _state(db, building):
    return next(b for b in pub.publish_status(db).buildings if b.id == building).points


def _start(w):
    r = stream.start_streaming(w["db"], w["building"], by="sam", commit=True, store=w["store"])
    assert r.ok and r.committed, r.problems
    return r


def _run(w, now=NOW, **kw):
    return stream.stream(w["db"], store=w["store"], now=now, **kw)


def test_point_data_waits_for_the_mechanical_area(world):  # noqa: F811
    db, store = world["db"], FakeStore()
    ops.bind_points(
        db, world["vav"], [{"point": world["cp"]["ZN-T"], "brick_class": ZAT}], commit=True
    )
    assert pub.publish(db, "spatial", world["building"], commit=True, store=store).ok
    assert _state(db, world["building"]).blocked == "publish this building's mechanical area first"
    r = stream.start_streaming(db, world["building"], commit=True, store=store)
    assert not r.ok and "mechanical area first" in r.problems[0]


def test_a_meters_points_wait_for_utilities_and_not_for_equipment_there_is_none_of(world):  # noqa: F811
    """0.31.1: a building with a meter and no equipment has no mechanical area
    to publish. Its point data waits for the area its points are on."""
    from plenum.ops import publish_points

    assert publish_points.OWNER_AREA["meter"] == "utilities"
    m = publish_points.Model(scopes={}, needs={"b": {"utilities"}})
    assert m.waits_for("b", {"spatial"}) == "utilities"
    assert m.waits_for("b", {"spatial", "utilities"}) is None  # mechanical is not asked for
    m.needs["b"] = {"mechanical", "utilities", "spatial"}
    assert m.waits_for("b", {"utilities"}) == "spatial"
    assert m.waits_for("b", {"utilities", "spatial"}) == "mechanical"
    assert m.waits_for("nothing bound", set()) is None


def test_a_building_whose_points_are_on_a_meter_can_be_started(world, tmp_path):  # noqa: F811
    db, store, building = world["db"], FakeStore(), world["building"]
    ttl = tmp_path / "Brick-meters.ttl"
    ttl.write_text(
        BRICK_POINTS
        + 'brick:Meter a owl:Class ; rdfs:label "Meter" ; rdfs:subClassOf brick:Equipment .\n'
        + 'brick:Water_Meter a owl:Class ; rdfs:label "Water Meter" ; '
        + "rdfs:subClassOf brick:Meter .\n"
    )
    ops.brick_load(db, ttl)
    r = ops.add_equipment(db, "WM-1", "brick:Water_Meter", located_in=building, commit=True)
    assert r.ok, r.problems
    r = ops.bind_points(
        db, r.target.id, [{"point": world["cp"]["ZN-T"], "brick_class": ZAT}], commit=True
    )
    assert r.committed, r.problems
    assert pub.publish(db, "spatial", building, commit=True, store=store).ok
    assert _state(db, building).blocked == "publish this building's utilities area first"
    r = stream.start_streaming(db, building, commit=True, store=store)
    assert not r.ok and "utilities area first" in r.problems[0]
    assert pub.publish(db, "utilities", building, commit=True, store=store).ok
    state = next(b for b in pub.publish_status(db).buildings if b.id == building)
    assert state.mechanical.status == "never"  # not asked for: no point is on equipment
    assert state.points.blocked is None and state.points.count == 1
    r = stream.start_streaming(db, building, by="sam", commit=True, store=store)
    assert r.ok and r.committed, r.problems
    assert _state(db, building).streaming


def test_a_person_starts_a_building_and_its_points_are_published(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    s = _state(db, b)
    assert (s.status, s.count, s.streaming, s.blocked) == ("never", 2, False, None)
    # publishing the area is not how it starts: the switch is
    r = pub.publish(db, "points", b, commit=True, store=store)
    assert not r.ok and "has not been started" in r.problems[0]
    dry = stream.start_streaming(db, b, by="sam", store=store)
    assert dry.ok and not dry.committed and dry.rows["point"] == 2
    assert "point" not in store.tables or not store.tables["point"]
    _start(bound)
    rows = {r["point_name"]: r for r in store.tables["point"]}
    zat = rows["Zone Air Temperature Sensor"]
    assert zat["point_id"] == bound["zat"]
    assert (zat["owner_name"], zat["owner_kind"], zat["owner_id"]) == (
        "VAV-201",
        "equipment",
        bound["vav"],
    )
    assert (zat["kind"], zat["unit"], zat["origin"]) == ("number", "°F", "device")
    assert zat["sample_interval_s"] == 60 and zat["removed_at"] is None
    assert zat["building_id"] == b and zat["class_id"] == ZAT
    assert {r["class_id"] for r in store.tables["class"]} >= {ZAT, ZSP}
    cover = [r for r in store.tables["coverage"] if r["area"] == "points"]
    assert [r["status"] for r in cover] == ["published"]
    s = _state(db, b)
    assert (s.status, s.streaming, s.flowing, s.waiting, s.started_by) == (
        "current",
        True,
        2,
        0,
        "sam",
    )


def test_what_is_stored_is_sent_first_then_the_flow_continues(bound):
    db, store = bound["db"], bound["store"]
    zat, zsp = _topic(db, bound["zat"]), _topic(db, bound["zsp"])
    _samples(db, zat, [70.0 + i / 10 for i in range(30)])
    _samples(db, zsp, [72] * 30)
    _samples(db, zat + ".statusFlags", ["[,,overridden,]"], start=T0 + dt.timedelta(minutes=5))
    _start(bound)
    r = _run(bound)
    assert r.ok and r.rows == 60
    one = r.buildings[0]
    assert (one.flowing, one.waiting, one.caught_up) == (2, 0, True)
    data = store.rows("point_data")
    mine = sorted((d for d in data if str(d["point_id"]) == bound["zat"]), key=lambda d: d["ts"])
    assert len(mine) == 30 and mine[0]["ts"] == T0.replace(tzinfo=dt.UTC)
    assert mine[3]["val_num"] == pytest.approx(70.3) and mine[3]["val_bool"] is None
    assert mine[5]["overridden"] is True and mine[5]["in_alarm"] is False
    assert mine[4]["overridden"] is None  # BACnet with no flags row: not reported
    assert {d["source"] for d in data} == {"device"} and {d["quality"] for d in data} == {None}
    assert _run(bound).rows == 0  # nothing new: nothing sent
    # a minute later the device has one more sample of each
    _samples(db, zat, [75.5], start=T0 + dt.timedelta(minutes=30))
    _samples(db, zsp, [73], start=T0 + dt.timedelta(minutes=30))
    assert _run(bound).rows == 2
    s = _state(db, bound["building"])
    assert s.newest_sent == (T0 + dt.timedelta(minutes=30)).replace(tzinfo=dt.UTC)
    assert s.last_error is None and s.last_run_at is not None
    # a sample younger than the settle time waits for the next run
    _samples(db, zat, [76.0], start=NOW.replace(tzinfo=None) - dt.timedelta(seconds=20))
    assert _run(bound).rows == 0
    assert _run(bound, now=NOW + dt.timedelta(minutes=2)).rows == 1


def test_a_point_bound_afterwards_waits_for_a_person(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    _samples(db, _topic(db, bound["zat"]), [70.0] * 5)
    _start(bound)
    assert _run(bound).rows == 5
    r = ops.bind_points(
        db,
        bound["vav"],
        [{"point": bound["cp"]["DMPR-POS"], "brick_class": "brick:Sensor"}],
        commit=True,
    )
    damper = r.points[0].id
    _samples(db, _topic(db, damper), [40, 41, 42])
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 2, 1)
    assert _run(bound).rows == 0  # nobody signed it off: none of it reaches the store
    assert damper not in {r["point_id"] for r in store.tables["point"]}
    # the person publishes the change: the point is in `point`, and what waited is sent
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    assert damper in {r["point_id"] for r in store.tables["point"]}
    assert _run(bound).rows == 3
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("current", 3, 0)


def test_a_change_to_what_the_number_means_holds_the_point(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    zat = _topic(db, bound["zat"])
    _samples(db, zat, [70.0] * 5)
    _start(bound)
    assert _run(bound).rows == 5
    # a name or a class is how it is described: it reads changed and keeps flowing
    assert ops.set_point(db, bound["zat"], qualifier="North", commit=True).ok
    _samples(db, zat, [71.0], start=T0 + dt.timedelta(minutes=10))
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 2, 0)
    assert _run(bound).rows == 1
    assert "North" not in json.dumps(store.tables["point"])  # as published, until published
    # its unit is what the number means: it is held from here
    assert ops.set_point(db, bound["zat"], unit="°C", commit=True).ok
    _samples(db, zat, [21.5, 21.6], start=T0 + dt.timedelta(minutes=20))
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 1, 1)
    assert _run(bound).rows == 0
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    row = next(r for r in store.tables["point"] if r["point_id"] == bound["zat"])
    assert row["unit"] == "°C" and "North" in row["point_name"]
    assert _run(bound).rows == 2  # from now on: what was sent before is not sent again
    assert len(store.rows("point_data")) == 8


def test_a_removed_point_keeps_its_row_while_it_has_samples(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    _samples(db, _topic(db, bound["zat"]), [70.0] * 5)  # the setpoint has none
    _start(bound)
    assert _run(bound).rows == 5
    assert ops.unbind(db, bound["zat"], commit=True).ok
    assert ops.unbind(db, bound["zsp"], commit=True).ok
    s = _state(db, b)
    assert (s.status, s.count, s.flowing) == ("changed", 0, 0)
    assert len(store.tables["point"]) == 2  # readers see the last publish until the next
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    rows = store.tables["point"]
    assert [r["point_id"] for r in rows] == [bound["zat"]]  # the one with samples in the store
    gone = rows[0]
    assert gone["removed_at"] is not None and gone["point_name"] == "Zone Air Temperature Sensor"
    assert gone["publish_no"] == pub.publish_status(db).log[0].publish_no
    s = _state(db, b)
    assert (s.status, s.removed) == ("current", 1)
    assert _run(bound).rows == 0
    # publishing again changes nothing about it
    assert pub.publish(db, "points", b, commit=True, store=store).committed
    assert store.tables["point"][0]["removed_at"] == gone["removed_at"]


def test_a_batch_sent_twice_is_kept_once(bound):
    db, store = bound["db"], bound["store"]
    _samples(db, _topic(db, bound["zat"]), [70.0, 70.5, 71.0])
    _start(bound)
    store.lose_ack = True  # the store takes the batch; Plenum never hears
    r = _run(bound)
    assert not r.ok and "never arrived" in r.buildings[0].error
    assert _state(db, bound["building"]).last_error == r.buildings[0].error
    with db.cursor() as cur:
        cur.execute("select count(*), max(sent_through) from point_stream")
        assert cur.fetchone() == (2, None)  # nothing recorded as sent
        cur.execute("select count(*) from point_stream_batch")
        assert cur.fetchone()[0] == 1  # the batch is kept, to be sent again as it was
    db.rollback()
    # a sample that reached Postgres in between is not part of that batch
    _samples(db, _topic(db, bound["zat"]), [72.0], start=T0 + dt.timedelta(minutes=30))
    r = _run(bound, now=NOW + dt.timedelta(minutes=5))
    # the store was asked what it holds of the batch: all three, so none is sent again
    assert r.ok and r.rows == 3 and len(store.batches["point_data"]) == 1
    assert _state(db, bound["building"]).last_error is None
    with db.cursor() as cur:
        cur.execute("select count(*) from point_stream_batch")
        assert cur.fetchone()[0] == 0
        cur.execute(
            "select sent_through, rows_sent from point_stream where point_id = %s", (bound["zat"],)
        )
        assert cur.fetchone() == (T0 + dt.timedelta(minutes=2), 3)
    db.rollback()
    assert _run(bound, now=NOW + dt.timedelta(minutes=10)).rows == 1  # and the new one follows
    ts = [d["ts"] for d in store.rows("point_data")]
    assert len(ts) == 4 == len(set(ts))


def test_a_batch_that_never_arrived_is_sent_as_it_was(bound):
    db, store = bound["db"], bound["store"]
    _samples(db, _topic(db, bound["zat"]), [70.0, 70.5, 71.0])
    _start(bound)
    store.fail_on = "point_data"
    assert not _run(bound).ok
    with db.cursor() as cur:
        cur.execute("select sent_at from point_stream_batch")
        first = cur.fetchone()[0]
    db.rollback()
    store.fail_on = None
    assert _run(bound, now=NOW + dt.timedelta(minutes=5)).rows == 3
    assert {d["sent_at"] for d in store.rows("point_data")} == {first}
    # the store itself drops a batch it is handed twice
    again = store.batches["point_data"][0]
    store.append_rows(design.POINT_DATA, list(again))
    assert store.refused == 1 and len(store.rows("point_data")) == 3


def test_a_store_that_is_down_loses_nothing(bound):
    db = bound["db"]
    _samples(db, _topic(db, bound["zat"]), [70.0] * 3)
    _start(bound)
    bound["store"].fail_on = "point_data"
    assert _run(bound).buildings[0].error == "the store went away"
    bound["store"].fail_on = None
    assert _run(bound).rows == 3


def test_a_sample_that_arrives_late_is_still_sent(bound):
    db = bound["db"]
    zat, zsp = _topic(db, bound["zat"]), _topic(db, bound["zsp"])
    _samples(db, zat, [70.0] * 10)
    _start(bound)
    assert _run(bound).rows == 10
    # the setpoint's device was unreachable; its samples reach Postgres after
    # the building's other points were sent past them
    _samples(db, zsp, [72] * 10)
    assert _run(bound).rows == 10


def test_stopping_keeps_what_was_sent_and_starting_goes_on(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    zat = _topic(db, bound["zat"])
    _samples(db, zat, [70.0] * 5)
    _start(bound)
    assert _run(bound).rows == 5
    dry = stream.stop_streaming(db, b, by="lee")
    assert dry.ok and not dry.committed and _state(db, b).streaming
    assert stream.stop_streaming(db, b, by="lee", commit=True).committed
    s = _state(db, b)
    assert (s.streaming, s.stopped_by, s.status) == (False, "lee", "current")
    assert not stream.stop_streaming(db, b, commit=True).ok  # it is not streaming
    _samples(db, zat, [71.0] * 3, start=T0 + dt.timedelta(minutes=10))
    r = _run(bound)
    assert r.rows == 0 and r.buildings == []
    assert len(store.tables["point"]) == 2  # what is in the store stays
    _start(bound)
    assert _run(bound).rows == 3 and len(store.rows("point_data")) == 8


def test_publish_all_never_starts_point_data(bound):
    db, store, b = bound["db"], bound["store"], bound["building"]
    r = pub.publish_changed(db, by="sam", commit=True, store=store, first=True)
    assert all(a["area"] != "points" for a in r.areas)
    assert _state(db, b).status == "never"
    # once started, a change to its points goes with everything else that changed
    _start(bound)
    ops.set_point(db, bound["zat"], qualifier="North", commit=True)
    r = pub.publish_changed(db, by="sam", commit=True, store=store)
    assert [(a["area"], a["first"]) for a in r.areas] == [("points", False)]
    assert _state(db, b).status == "current"


def _day(db, day):
    with db.cursor() as cur:
        cur.execute(
            f"create table volttron.data_{day:%Y%m%d} partition of volttron.data "
            f"for values from ('{day}') to ('{day + dt.timedelta(days=1)}')"
        )
    db.commit()


def _days(db):
    with db.cursor() as cur:
        cur.execute(
            "select c.relname, (select count(*) from volttron.data d "
            "where d.tableoid = c.oid) from pg_inherits i "
            "join pg_class c on c.oid = i.inhrelid join pg_class p on p.oid = i.inhparent "
            "where p.relname = 'data' and c.relname ~ '^data_2026090' order by 1"
        )
        out = dict(cur.fetchall())
    db.rollback()
    return out


def test_postgres_deletes_only_what_is_in_the_store(bound, tmp_path, monkeypatch):
    db, store, b = bound["db"], bound["store"], bound["building"]
    monkeypatch.setenv("PLENUM_MASTER_KEY_FILE", str(tmp_path / "master.key"))
    from plenum.ops import credentials

    assert credentials.init_key(db).ok
    made_up = "not-" + "real"  # the store is never reached; it only has to be set up
    assert pub.set_store_settings(db, "ch.example", "plenum", password=made_up).configured
    zat, zsp = _topic(db, bound["zat"]), _topic(db, bound["zsp"])
    d1, d2 = dt.datetime(2026, 9, 1), dt.datetime(2026, 9, 2)
    _day(db, d1.date())
    _day(db, d2.date())
    _samples(db, zat, [70.0] * 4, start=d1)
    _samples(db, zat + ".statusFlags", ["[,,,]"] * 4, start=d1)
    _samples(db, zat, [70.0] * 4, start=d2)
    _samples(db, zsp, [72] * 4, start=d2)
    _samples(db, "campus/bldg/VAV_201/was-unbound", [1, 2], start=d2)  # no point has this topic
    assert _days(db) == {"data_20260901": 8, "data_20260902": 10}
    # nothing is started: nothing was sent, so nothing goes, however old
    m = ops.maintain(db, days_ahead=1)
    assert (m.keep_days, m.partitions_dropped, m.rows_deleted) == (90, 0, 2)
    assert _days(db) == {"data_20260901": 8, "data_20260902": 8}  # only the orphan topic's
    _start(bound)
    assert _run(bound).rows == 12
    # the setpoint's unit is changed: it waits for a person, with two samples not sent
    ops.set_point(db, bound["zsp"], unit="°C", commit=True)
    _samples(db, zsp, [22, 22], start=d2 + dt.timedelta(hours=1))
    assert _run(bound).rows == 0
    m = ops.maintain(db, days_ahead=1)
    assert (m.partitions_dropped, m.partitions_trimmed, m.rows_deleted) == (1, 1, 8)
    assert _days(db) == {"data_20260902": 2}  # the day whose samples were all sent is gone
    # published and sent, the last of that day goes too
    assert pub.publish(db, "points", b, commit=True, store=store).committed
    assert _run(bound).rows == 2
    assert ops.maintain(db, days_ahead=1).partitions_dropped == 1
    assert _days(db) == {}
    assert len(store.rows("point_data")) == 14


def test_with_no_store_days_are_dropped_by_age(bound):
    db = bound["db"]
    _day(db, dt.date(2026, 9, 1))
    _samples(db, _topic(db, bound["zat"]), [70.0] * 4, start=dt.datetime(2026, 9, 1))
    m = ops.maintain(db, days_ahead=1)
    assert m.by_age and m.partitions_dropped == 1 and _days(db) == {}


def test_the_retention_window_is_an_admins_setting(db, tmp_path, monkeypatch):
    assert pub.store_settings(db).sample_days == 90 and stream.sample_days(db) == 90
    s = pub.set_store_settings(db, "ch.example", "plenum", sample_days=30)
    assert s.ok and s.sample_days == 30 and stream.sample_days(db) == 30
    assert pub.set_store_settings(db, "ch.example", "plenum", sample_days=0).problems
    assert pub.set_store_settings(db, "ch.example", "plenum").sample_days == 30  # left as it was


def test_two_runs_never_send_at_once(bound):
    db = bound["db"]
    _samples(db, _topic(db, bound["zat"]), [70.0] * 3)
    _start(bound)
    other = connect(TEST_URL)
    try:
        with other.cursor() as cur:
            cur.execute("select pg_advisory_lock(%s)", (stream._LOCK,))
        r = _run(bound)
        assert r.busy and r.rows == 0
    finally:
        other.close()
    assert _run(bound).rows == 3


def test_a_long_backlog_goes_in_batches_and_a_run_stops_at_its_budget(bound, monkeypatch):
    db, store = bound["db"], bound["store"]
    zat = _topic(db, bound["zat"])
    _samples(db, zat, [70.0] * 240, start=NOW.replace(tzinfo=None) - dt.timedelta(hours=5))
    _start(bound)
    monkeypatch.setattr(stream, "TARGET_ROWS", 120)  # two points: an hour a batch
    r = _run(bound, budget_s=0)  # one batch, then the budget is spent
    one = r.buildings[0]
    assert (one.batches, one.rows, one.caught_up) == (1, 60, False)
    r = _run(bound)
    assert r.buildings[0].caught_up and r.rows == 180
    assert len(store.batches["point_data"]) == 4
    ts = [d["ts"] for d in store.rows("point_data")]
    assert ts == sorted(ts) and len(set(ts)) == 240


def test_the_tables_say_what_they_are():
    for t in (design.POINT, design.POINT_DATA):
        assert all(c.description for c in t.columns) and t.description
    made = clickhouse.create_sql("plenum", design.POINT_DATA)
    assert "ReplacingMergeTree(`sent_at`)" in made and "PARTITION BY toYYYYMM(`ts`)" in made
    assert "ORDER BY (`point_id`, `ts`)" in made and "IF NOT EXISTS" in made
    assert "non_replicated_deduplication_window" in made
    assert design.POINT_DATA not in design.TABLES  # never swapped, never reloaded by a publish
    assert "points" in design.BY_NAME["coverage"].description


@pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
def test_against_clickhouse_a_repeat_is_never_seen(bound):
    """The real store: point_data is made, rows land in the month they belong
    to, the same batch again is dropped on arrival, and a repeat with a later
    sent_at ends as one row."""
    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/")
    store = clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username, u.password or "", database
    )
    store.client.command(f"DROP TABLE IF EXISTS `{database}`.point_data")
    bound["store"] = store
    db = bound["db"]
    for area in ("spatial", "mechanical"):
        assert pub.publish(db, area, bound["building"], commit=True, store=store).ok
    _samples(db, _topic(db, bound["zat"]), [70.0, 70.5], start=dt.datetime(2026, 11, 30, 23, 59))
    _start(bound)
    q = store.client.query
    assert q(f"SELECT count() FROM `{database}`.point WHERE removed_at IS NULL").result_rows == [
        (2,)
    ]
    store_lose = store.append_rows

    def lose_ack(table, rows):
        n = store_lose(table, rows)
        if rows:
            store.append_rows = store_lose
            raise clickhouse.StoreError("the store's answer never arrived")
        return n

    store.append_rows = lose_ack
    assert not _run(bound).ok
    assert _run(bound).rows == 2
    count = f"SELECT count() FROM `{database}`.point_data"
    assert q(count).result_rows == [(2,)]  # a plain select, no FINAL
    assert q(
        f"SELECT val_num, source, quality FROM `{database}`.point_data ORDER BY ts"
    ).result_rows == [(70.0, "device", None), (70.5, "device", None)]
    assert q(
        "SELECT uniqExact(partition) FROM system.parts WHERE database = {d:String} "
        "AND table = 'point_data' AND active",
        parameters={"d": database},
    ).result_rows == [(2,)]
    # the same sample under a later sent_at: two rows until the store merges, then the later one
    row = (uuid.UUID(bound["zat"]), dt.datetime(2026, 11, 30, 23, 59, tzinfo=dt.UTC), 99.0)
    later = dt.datetime.now(dt.UTC).replace(microsecond=0) + dt.timedelta(hours=1)
    store.append_rows(
        design.POINT_DATA, [(*row, None, None, None, None, None, None, None, "device", later)]
    )
    assert q(count + " FINAL").result_rows == [(2,)]
    store.client.command(f"OPTIMIZE TABLE `{database}`.point_data FINAL")
    assert q(f"SELECT count(), max(val_num) FROM `{database}`.point_data").result_rows == [
        (2, 99.0)
    ]
    store.close()


def test_the_switch_is_an_operators(bound, tmp_path, monkeypatch):
    if not TEST_URL:
        pytest.skip("PLENUM_TEST_DATABASE_URL not set")
    store = bound["store"]
    monkeypatch.setattr(pub, "open_store", lambda conn, actor=None: store)
    app = build_app(TEST_URL)
    viewer = signed_in(app, "viewer")
    body = {"building": bound["building"], "on": True, "commit": True}
    assert viewer.post("/api/publish/stream", json=body).status_code == 403
    operator = signed_in(app, "operator")
    dry = operator.post("/api/publish/stream", json=body | {"commit": False}).json()
    assert dry["rows"]["point"] == 2 and not dry["committed"]
    r = operator.post("/api/publish/stream", json=body).json()
    assert r["committed"] and r["action"] == "start_streaming"
    state = next(b for b in viewer.get("/api/publish").json()["buildings"] if b["points"]["count"])
    assert state["points"]["streaming"] and state["points"]["started_by"] == "test-operator"
    off = operator.post("/api/publish/stream", json=body | {"on": False}).json()
    assert off["committed"] and off["action"] == "stop_streaming"


def test_start_streaming_all_starts_every_building_that_can(bound):
    """0.42.1: one confirm for every building with bound points that is not
    streaming; a building whose points wait on an area is left out, named."""
    db, store, b = bound["db"], bound["store"], bound["building"]
    dry = stream.start_streaming_all(db, by="sam", store=store)
    assert dry.ok and not dry.committed
    assert [x["points"] for x in dry.buildings] == [2] and not dry.buildings[0]["again"]
    assert not _state(db, b).streaming  # a dry run started nothing

    r = stream.start_streaming_all(db, by="sam", commit=True, store=store)
    assert r.committed and r.ok, r.problems
    assert len(r.started) == 1
    assert _state(db, b).streaming
    # nothing is left to start
    assert stream.start_streaming_all(db, store=store).buildings == []

    assert stream.stop_streaming(db, b, commit=True).committed
    again = stream.start_streaming_all(db, store=store)
    assert again.buildings[0]["again"]


def test_start_streaming_all_leaves_out_a_building_that_waits(world):  # noqa: F811
    db, cp = world["db"], world["cp"]
    _clear(db)
    assert ops.bind_points(
        db, world["vav"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True
    ).committed
    r = stream.start_streaming_all(db, store=FakeStore())
    assert r.buildings == []
    assert len(r.skipped) == 1 and "first" in r.skipped[0]["why"]
    db.rollback()
    _clear(db)


def test_a_point_with_no_samples_holds_no_one_back(bound):
    """0.43.1: a point that has never had a sample (a meter that reports
    nothing) left the building's mark at the oldest sample in Postgres, and a
    run that walked the empty days a window at a time ran out of time before
    reaching what was waiting. A run now goes straight to the earliest sample
    that waits, so one batch is enough."""
    db = bound["db"]
    zat = _topic(db, bound["zat"])  # zsp never has a sample
    base = NOW.replace(tzinfo=None)
    _samples(db, "somewhere/else/point", [1.0], start=base - dt.timedelta(days=6))
    _samples(db, zat, [70.0] * 10, start=base - dt.timedelta(hours=1))
    _start(bound)
    r = _run(bound, budget_s=0)  # one batch a run
    assert r.rows == 10
    # days later, the next run still needs only one batch
    later = NOW + dt.timedelta(days=3)
    _samples(db, zat, [71.0] * 5, start=later.replace(tzinfo=None) - dt.timedelta(hours=1))
    r = _run(bound, now=later, budget_s=0)
    assert r.rows == 5
    assert _state(db, bound["building"]).newest_sent == (
        later - dt.timedelta(hours=1) + dt.timedelta(minutes=4)
    )
