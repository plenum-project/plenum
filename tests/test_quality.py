"""0.20.0: data quality, find and show (docs/data-quality.md).

The checks are queries the store runs, so most of this needs a real
ClickHouse (PLENUM_TEST_CLICKHOUSE_URL) and is skipped without one. The
building is test_point_data's: VAV-201 with a zone temperature sensor (°F)
and its setpoint, read every minute from one controller."""

import datetime as dt
from urllib.parse import urlparse

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import quality, stream
from plenum.publish import clickhouse, design
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in
from tests.test_point_data import _samples, _topic, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_publish import CLICKHOUSE_URL

needs_store = pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")

NOW = dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.UTC)
MIN = dt.timedelta(minutes=1)
_HOUR = dt.timedelta(hours=1)
START = dt.datetime(2026, 12, 2, 5, 58)  # 1,800 samples, a minute apart (UTC)
END = START + 1799 * MIN  # the newest of them


def _at(minutes):
    return START + minutes * MIN


@pytest.fixture
def real(bound):  # noqa: F811
    """The bound building on a real store, with an empty point_data."""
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
    yield bound
    store.close()


def _series(db, point_id, values, skip=()):
    """A value a minute from START; `skip` are minutes with no sample."""
    topic = _topic(db, point_id)
    run, start = [], 0
    for i, v in enumerate(values):
        if i in skip:
            if run:
                _samples(db, topic, run, start=_at(start))
            run, start = [], i + 1
        else:
            run.append(v)
    if run:
        _samples(db, topic, run, start=_at(start))


def _go(w, minutes=1800):
    """Send what Postgres holds and run the checks."""
    r = stream.start_streaming(w["db"], w["building"], by="sam", commit=True, store=w["store"])
    assert r.ok, r.problems
    for _ in range(20):
        s = stream.stream(w["db"], store=w["store"], now=NOW)
        assert s.ok
        if s.buildings[0].caught_up:
            break
    r = quality.run(w["db"], store=w["store"])
    assert r.ok, r.problems
    return r


def _found(w, **kw):
    r = quality.findings(w["db"], w["building"], now=NOW.replace(tzinfo=None), **kw)
    assert r.ok, r.problems
    return r, [f for d in r.devices for g in d.groups for f in g.findings]


def _wiggle(n):
    return [70 + (i % 7) * 0.1 for i in range(n)]


@needs_store
def test_the_five_checks_find_what_is_not_a_faithful_record(real):
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    values = _wiggle(1800)
    values[300] = 120.0  # one sample jumps and comes back
    values[400:403] = [900.0, 900.0, 900.0]  # no room is 900 °F
    # the setpoint is steady: a setpoint that does not change is not a finding
    _series(db, zat, values, skip=range(180, 190))
    _series(db, zsp, [72.0] * 1800, skip=range(180, 190))
    r = _go(real)
    one = r.buildings[0]
    assert (one.points, one.caught_up, one.found) == (2, True, 4)
    assert one.checked_through == END
    got, fs = _found(real, since=START)
    by = {(f.kind, f.point): f for f in fs}
    assert set(by) == {
        ("missing", "Zone Air Temperature Sensor"),
        ("missing", "Zone Air Temperature Setpoint"),
        ("spike", "Zone Air Temperature Sensor"),
        ("range", "Zone Air Temperature Sensor"),
    }
    gap = by[("missing", "Zone Air Temperature Sensor")]
    assert (gap.started_at, gap.ended_at, gap.samples) == (_at(179), _at(190), 10)
    assert gap.words == "10 samples did not arrive"
    spike = by[("spike", "Zone Air Temperature Sensor")]
    assert spike.started_at == spike.ended_at == _at(300)
    assert spike.words == "jumped from 70.5 to 120 °F and back"
    hot = by[("range", "Zone Air Temperature Sensor")]
    assert (hot.started_at, hot.ended_at, hot.samples) == (_at(400), _at(402), 3)
    assert hot.words == "read 900 °F, above 500"
    # one device, and the two points that dropped together are one line
    assert [d.label for d in got.devices] == ["VAV_201"]
    lines = {g.kind: g for g in got.devices[0].groups}
    assert lines["missing"].points == 2 and lines["missing"].words == "no samples for 11 min"
    assert (got.total, got.now) == (4, 0)
    # a second run finds the same things, not more of them
    again = quality.run(db, store=real["store"])
    assert again.ok and again.buildings[0].found == 0
    assert _found(real, since=START)[0].total == 4
    assert [f.kind for f in _found(real, since=START, kind="spike")[1]] == ["spike"]
    assert not quality.findings(db, real["building"], kind="nope").ok


@needs_store
def test_a_flatline_and_a_device_that_stopped_are_still_going_on(real):
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    # the sensor freezes 26 hours before the end; the setpoint's samples stop 20 minutes before
    _series(db, zat, _wiggle(240) + [71.3] * 1560)
    _series(db, zsp, [72.0] * 1780)
    _series(db, zat, [])
    r = _go(real)
    assert r.buildings[0].found == 2
    got, fs = _found(real)
    flat = next(f for f in fs if f.kind == "flatline")
    assert (flat.started_at, flat.ended_at) == (_at(240), None)
    assert flat.words == "read exactly 71.3 °F for 26 h"
    gone = next(f for f in fs if f.kind == "missing")
    assert (gone.point, gone.started_at, gone.ended_at) == (
        "Zone Air Temperature Setpoint",
        _at(1779),
        None,
    )
    assert (got.total, got.now) == (2, 2)
    assert [f.kind for f in _found(real, state="over")[1]] == []
    # the sensor moves again and the setpoint comes back: both end, as one finding each
    late = END + MIN
    _samples(db, _topic(db, zat), [70.0, 70.2, 70.1], start=late)
    _samples(db, _topic(db, zsp), [72.0, 72.0, 72.0], start=late)
    assert stream.stream(db, store=real["store"], now=NOW + 10 * MIN).ok
    assert quality.run(db, store=real["store"]).ok
    got, fs = _found(real)
    assert (got.total, got.now) == (2, 0)
    flat = next(f for f in fs if f.kind == "flatline")
    assert (flat.started_at, flat.ended_at) == (_at(240), END)
    gone = next(f for f in fs if f.kind == "missing")
    assert (gone.started_at, gone.ended_at, gone.samples) == (_at(1779), late, 20)


@needs_store
def test_a_missing_finding_goes_when_its_samples_arrive_late(real):
    db, zat, store = real["db"], real["zat"], real["store"]
    _series(db, zat, _wiggle(1800), skip=range(1700, 1720))
    _series(db, real["zsp"], [72.0] * 1800)
    assert _go(real).buildings[0].found == 1
    # a node catching up: the samples reach the store after the run that missed them
    sent = dt.datetime(2026, 12, 3, 12, 5, tzinfo=dt.UTC)
    rows = [
        (
            zat,
            _at(m).replace(tzinfo=dt.UTC),
            70.0 + m % 5,
            None,
            None,
            None,
            None,
            None,
            None,
            None,
            "device",
            sent,
        )
        for m in range(1700, 1720)
    ]
    store.append_rows(design.POINT_DATA, rows)
    _samples(db, _topic(db, zat), [70.4], start=END + MIN)
    _samples(db, _topic(db, real["zsp"]), [72.0], start=END + MIN)
    assert stream.stream(db, store=store, now=NOW + 10 * MIN).ok
    r = quality.run(db, store=store)
    assert r.ok and r.buildings[0].cleared == 1
    assert _found(real, since=START)[0].total == 0


@needs_store
def test_plenum_looks_back_thirty_days_and_no_further_unless_asked(real):
    db, zat, store, b = real["db"], real["zat"], real["store"], real["building"]
    _series(db, zat, _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    # history from before Plenum's look-back, with a gap in it
    old = dt.datetime(2026, 9, 1, 0, 0, tzinfo=dt.UTC)
    sent = dt.datetime(2026, 9, 2, tzinfo=dt.UTC)
    rows = [
        (zat, old + m * MIN, 70.0 + m % 5, None, None, None, None, None, None, None, "device", sent)
        for m in range(600)
        if not 100 <= m < 130
    ]
    store.append_rows(design.POINT_DATA, rows)
    assert _go(real).buildings[0].found == 0
    with db.cursor() as cur:
        cur.execute("select look_back_from from quality_building where building_id = %s", (b,))
        assert cur.fetchone()[0] == END - dt.timedelta(days=30)
    db.rollback()
    assert _found(real, since="2026-08-01")[0].total == 0
    # a person asks for that range
    span = (b, "2026-09-01", "2026-09-01T10:00")
    dry = quality.check_range(db, *span, store=store)
    assert dry.ok and not dry.committed and (dry.points, dry.found) == (2, 0)
    assert _found(real, since="2026-08-01")[0].total == 0
    r = quality.check_range(db, *span, store=store, commit=True)
    assert r.ok and (r.found, r.more, r.points) == (1, False, 2)
    got, fs = _found(real, since="2026-08-01")
    assert [(f.kind, f.samples, f.ended_at is None) for f in fs] == [("missing", 30, False)]
    # asked again: the same finding
    assert quality.check_range(db, b, "2026-09-01", "2026-09-01T10:00", store=store).found == 0
    assert not quality.check_range(db, b, "2026-09-02", "2026-09-01", store=store).ok
    one = quality.check_range(
        db, b, "2026-09-01", "2026-09-01T10:00", point=real["zsp"], store=store
    )
    assert one.ok and one.points == 1 and one.found == 0


@needs_store
def test_device_health_is_two_measured_numbers(real):
    db, zat = real["db"], real["zat"]
    values = _wiggle(1800)
    values[400:500] = [900.0] * 100
    _series(db, zat, values, skip=range(600, 780))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    h = quality.device_health(db, real["building"], now=NOW.replace(tzinfo=None))
    assert [d.label for d in h.devices] == ["VAV_201"]
    d = h.devices[0]
    # 1,799 minutes a point from its first sample to its newest; the sensor's 180 did not arrive
    assert (d.points, d.health.expected, d.health.received) == (2, 3598, 3418)
    assert d.health.delivery == 95.0
    # 100 of the 3,418 that arrived read 900 °F
    assert d.health.flagged == 100 and d.health.data == 97.1
    assert d.health.colour == "yellow"
    got, _ = _found(real, since=START)
    assert got.devices[0].health.delivery == 95.0


@needs_store
def test_a_graph_reads_the_store(real):
    db, zat = real["db"], real["zat"]
    values = _wiggle(1800)
    values[300] = 120.0
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    s = quality.series(db, zat, _at(290), _at(310), store=real["store"])
    assert s.ok and s.bucket_s == 0 and s.samples == 20 and len(s.values) == 20
    assert s.values[9][:2] == [_at(300).isoformat(), 120.0]
    assert [f.kind for f in s.findings] == ["spike"] and s.unit == "°F"
    # a long range comes as an interval's mean, lowest and highest: the spike still shows
    s = quality.series(db, zat, START, END, store=real["store"])
    assert s.bucket_s > 0 and s.samples == 1799 or s.samples <= 2000
    whole = quality.series(db, zat, START - 3 * dt.timedelta(days=1), END, store=real["store"])
    assert max(v[1] for v in whole.values if v[1] is not None) == 120.0
    assert not quality.series(db, real["vav"], START, END, store=real["store"]).ok


def test_defaults_are_by_class_and_unit():
    above = {
        "brick:Zone_Air_Temperature_Sensor": 0,
        "brick:Temperature_Sensor": 1,
        "brick:Sensor": 2,
    }
    p = quality._Point("x", kind="number", unit="°F", expect_s=60)
    quality._apply_defaults(p, above)
    assert (p.low, p.high, p.spike, p.flat_s, p.counter) == (-60, 500, 20, 86400, False)
    c = quality._Point("x", kind="number", unit="°C", expect_s=60)
    quality._apply_defaults(c, above)
    assert (c.low, c.high, c.spike) == (-50, 260, 11)
    # a unit Plenum has no limits for: no range and no spike, still a flatline
    k = quality._Point("x", kind="number", unit="°R", expect_s=60)
    quality._apply_defaults(k, above)
    assert (k.low, k.high, k.spike, k.flat_s) == (None, None, None, 86400)
    # a setpoint, a point kept on change and a counter never flatline
    s = quality._Point("x", kind="number", unit="°F", expect_s=60)
    quality._apply_defaults(s, {"brick:Setpoint": 0})
    assert (s.low, s.flat_s) == (None, 0)
    cov = quality._Point("x", kind="number", unit="°F", expect_s=3600, slot_s=7200)
    quality._apply_defaults(cov, above)
    assert cov.flat_s == 0 and cov.high == 500
    e = quality._Point("x", kind="number", unit="kWh", expect_s=60)
    quality._apply_defaults(e, {"brick:Electric_Energy_Sensor": 0, "brick:Energy_Sensor": 1})
    assert e.counter and e.flat_s == 0


def test_health_colours():
    assert quality._health(0, 0, 0).colour == "none"
    assert quality._health(1000, 995, 0).colour == "green"
    assert quality._health(1000, 980, 0).colour == "yellow"
    h = quality._health(1000, 1000, 80)
    assert (h.delivery, h.data, h.colour) == (100.0, 92.0, "red")


@needs_store
def test_a_counter_that_runs_backwards_or_leaps(real):
    db, zat, store = real["db"], real["zat"], real["store"]
    _series(db, zat, _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    points = [quality._Point(zat, kind="number", expect_s=60, counter=True)]
    # a total that climbs half a unit a minute, steps back once and leaps once
    sent = dt.datetime(2026, 12, 3, 12, 5, tzinfo=dt.UTC)
    total, rows = 1000.0, []
    old = dt.datetime(2026, 10, 1, tzinfo=dt.UTC)
    for m in range(300):
        total += -40.0 if m == 100 else 5000.0 if m == 200 else 0.5
        rows.append(
            (zat, old + m * MIN, total, None, None, None, None, None, None, None, "device", sent)
        )
    store.append_rows(design.POINT_DATA, rows)
    a = dt.datetime(2026, 9, 30)
    found, _, _ = quality._detect(store, points, a, dt.datetime(2026, 10, 2), a, live=False)
    faults = sorted((f.detail["how"], f.end) for f in found if f.kind == "counter")
    assert faults == [
        ("backwards", dt.datetime(2026, 10, 1, 1, 40)),
        ("leap", dt.datetime(2026, 10, 1, 3, 20)),
    ]
    back = {"how": "backwards", "from": 1050, "to": 1010}
    assert quality._words("counter", "kWh", 1, back, 60) == "ran backwards, 1,050 to 1,010 kWh"


@needs_store
def test_the_screens_the_tools_and_the_shell_read_the_same(real, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server

    db, b = real["db"], real["building"]
    values = _wiggle(1800)
    values[300] = 120.0
    _series(db, real["zat"], values)
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: real["store"])
    monkeypatch.setattr(real["store"], "close", lambda: None)
    # The tools and the shell take no clock, so device health would look back
    # from the day the test runs and find nothing once the samples above are
    # more than a week old. Look back from NOW, as the other tests do.
    week = dt.timedelta(days=quality.HEALTH_DAYS)
    monkeypatch.setattr(quality, "_since", lambda now: NOW.replace(tzinfo=None) - week)
    app = build_app(TEST_URL)
    since = {"since": "2026-12-01"}
    ask = {"building": b, "start": "2026-09-01", "end": "2026-09-02"}
    with signed_in(app, "viewer") as viewer:
        got = viewer.get("/api/quality", params={"building": b, **since}).json()
        assert (got["total"], got["now"]) == (1, 0)
        f = got["devices"][0]["groups"][0]["findings"][0]
        assert (f["kind"], f["point"]) == ("spike", "Zone Air Temperature Sensor")
        assert viewer.get("/api/quality", params={"building": "nowhere"}).json()["problems"]
        health = viewer.get("/api/quality/health").json()
        assert [d["label"] for d in health["devices"]] == ["VAV_201"]
        s = viewer.get(
            "/api/quality/series",
            params={"point": f["point_id"], "start": "2026-12-02T10:50", "end": "2026-12-02T11:05"},
        ).json()
        assert max(v[1] for v in s["values"]) == 120.0 and s["findings"][0]["kind"] == "spike"
        # asking for an older range is an operator's, and so is deciding
        assert viewer.post("/api/quality/check", json=ask).status_code == 403
        say = {"ids": [f["id"]], "outcome": "source", "commit": True}
        assert viewer.post("/api/quality/decide", json=say).status_code == 403
        rules = viewer.get("/api/quality/rules").json()
        assert rules["rules"] == [] and any(d["check"] == "missing" for d in rules["defaults"])
    with signed_in(build_app(TEST_URL), "operator") as operator:
        dry = operator.post("/api/quality/check", json=ask).json()
        assert dry["points"] == 2 and not dry["committed"]
        assert operator.post("/api/quality/check", json={**ask, "commit": True}).json()["committed"]
        said = operator.post("/api/quality/decide", json=say).json()
        assert (said["decided"], said["outcome_words"]) == (1, "Fix at the source")
        got = operator.get("/api/quality", params={"building": b, **since, "outcome": "source"})
        one = got.json()["devices"][0]["groups"][0]["findings"][0]
        assert (one["outcome"], one["decided_by"]) == ("source", "test-operator")
        back = operator.post("/api/quality/decide", json={**say, "outcome": "open"}).json()
        assert back["outcome"] is None and back["committed"]

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["data_quality"].annotations.read_only_hint is True
            assert listed["device_health"].annotations.read_only_hint is True
            assert "commit" in listed["check_data_quality"].input_schema["properties"]
            r = await c.call_tool("data_quality", {"building": b, **since})
            assert r.structured_content["total"] == 1
            r = await c.call_tool("device_health", {"building": b})
            assert r.structured_content["devices"][0]["health"]["colour"] == "green"
            assert listed["data_quality_rules"].annotations.read_only_hint is True
            for name in (
                "decide_data_quality",
                "set_data_quality_rule",
                "remove_data_quality_rule",
            ):
                assert "commit" in listed[name].input_schema["properties"]
            rule = {"check": "spike", "group": "Temperature Sensor", "size": 30, "unit": "°F"}
            r = await c.call_tool("set_data_quality_rule", rule)
            assert r.structured_content["rule"]["points"] == 1
            assert not r.structured_content["committed"]
            r = await c.call_tool("data_quality_rules", {})
            assert r.structured_content["rules"] == []
            r = await c.call_tool(
                "decide_data_quality", {"ids": [f["id"]], "outcome": "dismiss", "commit": True}
            )
            assert r.structured_content["decided"] == 1
            r = await c.call_tool("data_quality", {"building": b, **since})
            assert r.structured_content["total"] == 0

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["quality", "list", b, "--since", "2026-12-01", "--outcome", "all"]) == 0
    out = capsys.readouterr().out
    assert "1 findings, 0 going on now, 0 to decide" in out
    assert "Spike, VAV-201 Zone Air Temperature Sensor" in out and "[Not a problem]" in out
    assert cli.main(["quality", "decide", "open", f["id"], "--commit"]) == 0
    assert "1 finding: Undecided" in capsys.readouterr().out
    assert cli.main(["quality", "list", b, "--since", "2026-12-01", "--ids"]) == 0
    assert f"ids: {f['id']}" in capsys.readouterr().out
    rule = ["quality", "rule", "spike", "Temperature Sensor", "--unit", "°F"]
    assert cli.main([*rule, "--size", "30", "--commit"]) == 0
    assert "Spike, Temperature Sensor in °F: a finding at a jump of more than 30 °F" in (
        capsys.readouterr().out
    )
    assert cli.main(["quality", "rules"]) == 0
    out = capsys.readouterr().out
    assert "rule, Spike, Temperature Sensor in °F" in out and "default, Missing, Every point" in out
    assert cli.main([*rule, "--remove", "--commit"]) == 0
    assert "rule removed" in capsys.readouterr().out
    assert cli.main([*rule, "--high", "3"]) == 1
    assert cli.main(["quality", "health"]) == 0
    assert "VAV_201: delivery 100.0%, data 100.0%" in capsys.readouterr().out
    assert cli.main(["quality", "check", b, "2026-09-01", "2026-09-02"]) == 0
    assert "dry run" in capsys.readouterr().out


def test_the_help_names_only_controls_the_page_has():
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = re.sub(
        r"\s+",
        " ",
        "".join(
            (root / f).read_text()
            for f in (
                "ui/src/pages/DataQuality.tsx",
                "ui/src/BuildingScope.tsx",
                "ui/src/App.tsx",
                "src/plenum/ops/quality_fix.py",  # the ways to fill are named there
            )
        ),
    )
    named = set(re.findall(r"\*\*([^*]+)\*\*", ops.help("quality").text))
    not_controls = {"Delivery", "Data", "grouped by device"}
    for name in named - not_controls:
        assert name in page, f"the help names {name!r}, which the page does not have"
    assert {"Check an older range", "Check this range", "Building", "Missing"} <= named
    assert {"Utility", "Mechanical", "Outage"} <= named
    assert {"Needs repair", "Leave blank", "This reading is real", "Take back"} <= named
    assert "and stop flagging it on this point" in named
    assert {"Commit this fix", "Undo", "History", "Spread the total", "Straight line"} <= named
    assert {"Clean", "Rules", "Add a rule", "Save rule"} <= named


# --- 0.20.1: what the first building's real samples showed -----------------------


def _total(store, point, rows_from, steps):
    """A running total with a sample a minute from `rows_from`."""
    sent = dt.datetime(2026, 12, 3, 12, 5, tzinfo=dt.UTC)
    total, rows = 58000.0, []
    for m, step in enumerate(steps):
        total += step
        ts = rows_from + m * MIN
        rows.append((point, ts, total, None, None, None, None, None, None, None, "device", sent))
    store.append_rows(design.POINT_DATA, rows)


@needs_store
def test_equipment_starting_up_is_not_a_counter_leap(real):
    db, zat, store = real["db"], real["zat"], real["store"]
    _series(db, zat, _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    points = [quality._Point(zat, kind="number", expect_s=60, counter=True)]
    old = dt.datetime(2026, 10, 1, tzinfo=dt.UTC)
    # a heat pump's meter: idle at 0.004 a minute, then it runs at 0.4 for ten
    # minutes, twice. A hundred times the usual step, and a faithful record.
    steps = [0.004] * 100 + [0.4] * 10 + [0.004] * 60 + [0.4] * 10 + [0.004] * 60
    # and one step that stands alone, far above even the busy ones
    steps[200] = 400.0
    _total(store, zat, old, steps)
    a = dt.datetime(2026, 9, 30)
    found, _, _ = quality._detect(store, points, a, dt.datetime(2026, 10, 2), a, live=False)
    faults = [(f.detail["how"], f.end) for f in found if f.kind == "counter"]
    assert faults == [("leap", dt.datetime(2026, 10, 1, 3, 20))]


@needs_store
def test_a_value_next_to_zero_is_the_devices_zero(real):
    db, zat, store = real["db"], real["zat"], real["store"]
    _series(db, zat, _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    old = dt.datetime(2026, 10, 1, tzinfo=dt.UTC)
    sent = dt.datetime(2026, 12, 3, 12, 5, tzinfo=dt.UTC)
    # equipment that is off: a drive sends 3.5e-44, a meter a negative zero with noise
    off = [3.50325e-44, -9.18341e-41, 0.0, -9.18327e-41]
    rows = [
        (zat, old + m * MIN, off[m % 4], None, None, None, None, None, None, None, "device", sent)
        for m in range(26 * 60)
    ]
    store.append_rows(design.POINT_DATA, rows)
    a, to = dt.datetime(2026, 9, 30), dt.datetime(2026, 10, 3)

    def look(flat_zero):
        p = quality._Point(zat, kind="number", expect_s=60, flat_s=3600, flat_zero=flat_zero)
        return quality._detect(store, [p], a, to, a, live=False)[0]

    # a power sensor at zero is off: nothing is found, and nothing is "out of range"
    assert look(True) == []
    # where a flat zero is a finding, these are one flat zero, not four values
    [flat] = look(False)
    assert (flat.kind, flat.detail["value"], flat.samples) == ("flatline", 0.0, 26 * 60)


@needs_store
def test_a_point_that_keeps_going_bad_is_one_finding(real):
    db, zat = real["db"], real["zat"]
    values = _wiggle(1800)
    for at in (400, 410, 420):  # bad, good, bad again within minutes: one finding
        values[at : at + 3] = [900.0] * 3
    values[600] = 950.0  # hours later: another
    values[1790:1795] = [900.0] * 5  # and bad up to the newest samples
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 1800)
    # what an earlier release kept as one finding a time
    with db.cursor() as cur:
        for s, e in ((400, 402), (410, 412)):
            cur.execute(
                "insert into quality_finding (id, building_id, point_id, kind, started_at, "
                "ended_at, samples, detail) values (gen_random_uuid(), %s, %s, 'range', %s, %s, "
                "3, '{}')",
                (real["building"], zat, _at(s), _at(e)),
            )
    db.commit()
    _go(real)
    _, fs = _found(real, since=START, kind="range")
    assert [(f.started_at, f.ended_at, f.samples) for f in fs] == [
        (_at(1790), None, 5),  # still going on: it was bad minutes ago
        (_at(600), _at(600), 1),
        (_at(400), _at(422), 9),
    ]
    assert fs[2].words == "read 900 °F, above 500"
    # it reads good for more than half an hour: the finding ends where it last was bad
    late = END + MIN
    _samples(db, _topic(db, zat), _wiggle(40), start=late)
    _samples(db, _topic(db, real["zsp"]), [72.0] * 40, start=late)
    assert stream.stream(db, store=real["store"], now=NOW + 50 * MIN).ok
    assert quality.run(db, store=real["store"]).ok
    _, fs = _found(real, since=START, kind="range")
    assert (fs[0].started_at, fs[0].ended_at) == (_at(1790), _at(1794))


def _row(i, dev, node, start, end, kind="missing", owner="equipment"):
    return (
        f"f{i}", kind, f"p{i}", "A Sensor", "VAV", None, start, end, 3, {}, dev, owner, node,
        None, None, None, None,
    )  # fmt: skip


def test_devices_that_went_quiet_together_are_one_outage():
    t = dt.datetime(2026, 12, 5, 15, 5)
    rows = [_row(i, f"d{i % 4}", "North node", t + (i % 3) * MIN, t + 4 * MIN) for i in range(12)]
    rows += [
        _row(20, "d0", "North node", t + 9 * MIN, t + 12 * MIN),  # a second stop, two devices:
        _row(21, "d1", "North node", t + 9 * MIN, t + 12 * MIN),  # not an outage
        _row(22, "d7", "North node", t, None),  # one device that never came back
        _row(23, "d8", "South node", t, t + 4 * MIN),  # another node's
        _row(24, "d2", "North node", t, t + 4 * MIN, kind="flatline"),
    ]
    out, folded = quality._outages(rows, {}, {"d0": "VAV-1"}, t + _HOUR)
    assert len(out) == 1 and folded == {f"f{i}" for i in range(12)}
    o = out[0]
    assert (o.node, o.devices, o.points) == ("North node", 4, 12)
    assert (o.started_at, o.ended_at) == (t, t + 4 * MIN)
    assert o.words == "4 devices went quiet together: no samples for 4 min"
    assert o.labels[0] == "VAV-1"


def _finding(db, w, point, kind, start, end, outcome=None):
    with db.cursor() as cur:
        cur.execute(
            "insert into quality_finding (building_id, point_id, kind, started_at, ended_at, "
            "samples, outcome) values (%s, %s, %s, %s, %s, 3, %s)",
            (w["building"], point, kind, start, end, outcome),
        )
    db.commit()


def test_every_building_says_how_much_is_waiting_in_it(bound, capsys, monkeypatch):  # noqa: F811
    """0.38.1: the list of every building counts what each building's own
    list opens on, so nobody has to open each one to learn where to look."""
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.ops import quality_auto
    from tests.test_point_data import _start

    db, b, zat, zsp = bound["db"], bound["building"], bound["zat"], bound["zsp"]
    now = dt.datetime.now(dt.UTC).replace(tzinfo=None)
    # a building that never streamed has no samples to check: it is not listed
    assert quality.waiting(db).buildings == []
    _start(bound)
    got = quality.waiting(db)
    assert [(x.id, x.waiting, x.streaming) for x in got.buildings] == [(b, 0, True)]
    assert got.buildings[0].checked_through is None and got.with_some == 0
    _finding(db, bound, zat, "spike", now - 3 * _HOUR, now - 2 * _HOUR)
    _finding(db, bound, zat, "flatline", now - _HOUR, None)  # still going on
    _finding(db, bound, zsp, "range", now - 5 * _HOUR, now - 4 * _HOUR, "dismiss")  # dealt with
    _finding(db, bound, zsp, "flatline", now - 2 * _HOUR, None, "source")  # waits on a repair
    _finding(db, bound, zsp, "spike", now - 9 * 24 * _HOUR, now - 8 * 24 * _HOUR)  # too old
    got = quality.waiting(db)
    one = got.buildings[0]
    assert (one.waiting, one.now, one.critical, one.outages) == (3, 2, 0, 0)
    assert (got.waiting, got.critical, got.with_some) == (3, 0, 1)
    # the same number the building's own list opens on
    assert quality.findings(db, b).total == one.waiting
    # a critical point's are called out
    assert quality_auto.set_critical(db, point=zat, commit=True).ok
    got = quality.waiting(db)
    assert (got.buildings[0].critical, got.critical) == (2, 2)
    assert quality.findings(db, b).critical == 2

    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        said = viewer.get("/api/quality/buildings").json()
        assert said["buildings"][0]["waiting"] == 3 and said["buildings"][0]["critical"] == 2

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["data_quality_buildings"].annotations.read_only_hint is True
            r = await c.call_tool("data_quality_buildings", {})
            assert r.structured_content["waiting"] == 3

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["quality", "buildings"]) == 0
    out = capsys.readouterr().out
    assert "3 waiting" in out and "[2 critical]" in out and "(not checked yet)" in out


def test_buildings_are_listed_worst_first():
    w = [
        quality.BuildingWaiting("1", "Quiet", waiting=0),
        quality.BuildingWaiting("2", "Busy", waiting=40),
        quality.BuildingWaiting("3", "Critical", waiting=2, critical=1),
        quality.BuildingWaiting("4", "Also busy", waiting=40),
    ]
    assert [b.name for b in sorted(w, key=quality._worst_first)] == [
        "Critical", "Also busy", "Busy", "Quiet",
    ]  # fmt: skip


@needs_store
def test_findings_say_utility_or_mechanical_and_those_going_on_come_first(real):
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    values = _wiggle(240) + [71.3] * 1560  # frozen to the end: going on now
    values[100] = 120.0  # and a spike, long over
    _series(db, zat, values)
    _series(db, zsp, [72.0] * 1800)
    _go(real)
    got, fs = _found(real, since=START)
    assert (got.total, got.utility, got.mechanical) == (2, 0, 2)
    assert {f.area for f in fs} == {"mechanical"}
    assert {g.area for d in got.devices for g in d.groups} == {"mechanical"}
    assert _found(real, since=START, area="utility")[0].total == 0
    assert not quality.findings(db, real["building"], area="plumbing").ok
    # a cut list keeps what is going on now, and says it was cut
    got, fs = _found(real, since=START, limit=1)
    assert (got.total, got.listed, got.truncated) == (2, 1, True)
    assert [f.kind for f in fs] == ["flatline"]
    # a meter's point is utility
    with db.cursor() as cur:
        cur.execute(
            'update point_stream set row = row || \'{"owner_kind": "meter"}\' where point_id = %s',
            (zat,),
        )
    db.commit()
    got, _ = _found(real, since=START)
    assert (got.utility, got.mechanical) == (2, 0)
    assert _found(real, since=START, area="mechanical")[0].total == 0


# --- 0.20.3: decide, sensitivity rules, a counter that rolls over ----------------


def _look_again(w):
    """Go through the building's look-back again, as a run with new samples would."""
    with w["db"].cursor() as cur:
        cur.execute("update quality_building set checked_through = null")
    w["db"].commit()
    assert quality.run(w["db"], store=w["store"]).ok


def test_a_counter_rolling_over_is_told_from_one_running_backwards():
    roll = quality._rollover
    # a drive that counts to 1,000 in tenths; a 16-bit register, as it is and in tenths
    assert roll(999.9, 0.0, 0.3) == 1000
    assert roll(999.6, 0.2, 0.9) == 1000
    assert roll(65535, 0, 3) == 65536
    assert roll(6553.2, 0.4, 1.5) == 6553.6
    # a busy meter stops well short of the place and still rolled over
    assert roll(97_000, 1_500, 2_000) == 100_000
    # a step back that is not to zero, or from nowhere near a place, is a fault
    assert roll(1050, 1010, 1.5) is None
    assert roll(58_000, 0, 1.5) is None
    assert roll(999.9, -3, 0.3) is None
    # however busy, never from further than a twentieth of the place
    assert roll(900, 0, 500) is None


@needs_store
def test_a_counter_that_rolls_over_is_not_a_finding(real):
    db, zat, store = real["db"], real["zat"], real["store"]
    _series(db, zat, _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    points = [quality._Point(zat, kind="number", expect_s=60, counter=True)]
    sent = dt.datetime(2026, 12, 3, 12, 5, tzinfo=dt.UTC)
    old = dt.datetime(2026, 10, 1, tzinfo=dt.UTC)
    total, rows = 940.0, []
    for m in range(300):
        total += 0.3
        if total >= 1000:  # the drive's counter starts again
            total -= 1000
        if m == 250:
            total -= 20  # and this is a fault
        rows.append(
            (zat, old + m * MIN, total, None, None, None, None, None, None, None, "device", sent)
        )
    store.append_rows(design.POINT_DATA, rows)
    a = dt.datetime(2026, 9, 30)
    found, _, rolls = quality._detect(store, points, a, dt.datetime(2026, 10, 2), a, live=False)
    faults = [(f.detail["how"], f.end) for f in found if f.kind == "counter"]
    assert faults == [("backwards", dt.datetime(2026, 10, 1, 4, 10))]
    assert rolls == {zat: 1000}


def test_a_rule_changes_one_check_and_the_most_specific_decides():
    from plenum.ops.quality_rules import Rule

    above = {
        "brick:Zone_Air_Temperature_Sensor": 0,
        "brick:Temperature_Sensor": 1,
        "brick:Sensor": 2,
    }

    def rule(check, target, **kw):
        r = Rule("r", check, target, "", "")
        for k, v in kw.items():
            setattr(r, k, v)
        return r

    def settled(rules, pid="x", unit="°F"):
        p = quality._Point(pid, kind="number", unit=unit, expect_s=60, gap_s=180)
        quality._apply_defaults(p, above, rules)
        return p

    # what a rule does not say stays: high alone keeps the default low
    hot = rule("range", "class", class_curie="brick:Temperature_Sensor", unit="°F", high=600)
    p = settled([hot])
    assert (p.low, p.high, p.spike, p.flat_s) == (-60, 600, 20, 86400)
    assert settled([hot], unit="°C").high == 260  # a rule in °F is for points in °F
    # the nearer class decides over the further, and the point over both
    zone = rule("range", "class", class_curie="brick:Zone_Air_Temperature_Sensor", high=120)
    mine = rule("range", "point", point_id="x", low=40)
    p = settled([hot, zone, mine])
    assert (p.low, p.high) == (40, 120)
    assert settled([hot, zone, mine], pid="y").low == -60
    # a kind of value is the least specific
    assert settled([rule("spike", "kind", value_kind="number", size=5)]).spike == 5
    assert settled([rule("spike", "kind", value_kind="bool", size=5)]).spike == 20
    # off turns a check off for the group; a nearer rule turns it on again
    off = rule("flatline", "class", class_curie="brick:Sensor", off=True)
    assert settled([off]).flat_s == 0
    half = rule("flatline", "point", point_id="x", hours=0.5)
    assert settled([off, half]).flat_s == 1800
    p = settled([rule("range", "point", point_id="x", off=True)])
    assert (p.low, p.high, p.ranged) == (None, None, False)
    assert quality._given([p]).rows[0][9] is False  # not a number is not asked either
    # missing: how many in a row, or not at all
    assert settled([rule("missing", "kind", value_kind="number", intervals=10)]).gap_s == 600
    assert settled([rule("missing", "point", point_id="x", off=True)]).gap_s == 0
    # a rule makes a class Plenum does not know for one a counter
    assert settled([rule("counter", "class", class_curie="brick:Sensor")]).counter
    # a longer flatline makes a run read further back
    week = settled([rule("flatline", "point", point_id="x", hours=100)])
    assert quality._overlap([week]) == dt.timedelta(hours=101)
    assert quality._overlap([settled([])]) == dt.timedelta(hours=25)


@needs_store
def test_a_rule_is_set_by_asking_and_used_from_the_next_run(real):
    from plenum.ops import quality_rules

    db, zat = real["db"], real["zat"]
    values = _wiggle(1800)
    values[1700:] = [130.0] * 100  # a hot room, to the newest sample
    _series(db, zat, values)
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    assert _found(real)[1] == []
    cls = "Zone Air Temperature Sensor"
    # the dry run says what the group has and sets nothing
    dry = quality_rules.set_quality_rule(db, "range", cls, high=120, unit="°F", by="sam")
    assert dry.ok and not dry.committed and dry.rule.points == 1
    assert dry.rule.words == "a finding above 120 °F"
    assert quality_rules.quality_rules(db).rules == []
    # what cannot be a rule is refused in words
    bad = quality_rules.set_quality_rule
    assert "flatline has hours, zero_ok" in bad(db, "flatline", cls, high=3).problems[0]
    assert bad(db, "range", cls).problems == ["say what the rule is: off, or low, high"]
    assert not bad(db, "range", "all", off=True).ok
    assert not bad(db, "range", cls, low=5, high=2).ok
    assert not bad(db, "nope", cls, off=True).ok
    assert quality_rules.set_quality_rule(
        db, "range", cls, high=120, unit="°F", by="sam", commit=True
    ).committed
    _look_again(real)  # the look-back, with the rule in force
    got, fs = _found(real)
    assert [(f.kind, f.ended_at, f.words) for f in fs] == [
        ("range", None, "read 130 °F, above 120")
    ]
    listed = quality_rules.quality_rules(db)
    assert [(r.check, r.group, r.unit, r.points, r.set_by) for r in listed.rules] == [
        ("range", "brick:Zone_Air_Temperature_Sensor", "°F", 1, "sam")
    ]
    assert {"group_words": "Temperature Sensor", "unit": "°F", "check": "spike"}.items() <= next(
        d for d in listed.defaults if d["check"] == "spike" and d["unit"] == "°F"
    ).items()
    # setting it again changes it, and says what it was
    again = quality_rules.set_quality_rule(db, "range", cls, high=140, unit="°F", commit=True)
    assert again.before == "a finding above 120 °F"
    assert len(quality_rules.quality_rules(db).rules) == 1
    # the finding that was going on is one no longer: it ends
    _look_again(real)
    got, fs = _found(real)
    assert [(f.kind, f.ended_at is None) for f in fs] == [("range", False)]
    gone = quality_rules.remove_quality_rule(db, "range", cls, unit="°F", commit=True)
    assert gone.ok and gone.before == "a finding above 140 °F"
    assert quality_rules.quality_rules(db).rules == []
    assert not quality_rules.remove_quality_rule(db, "range", cls, unit="°F").ok


@needs_store
def test_a_rule_is_set_on_the_page_as_it_is_by_asking(real):
    """0.32.2: the Rules tab of the Data quality page sets and removes a
    rule through the web app; before, a rule could only be asked for."""
    from plenum.ops import quality_checks

    db = real["db"]
    _series(db, real["zat"], _wiggle(1800))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    cls = "brick:Zone_Air_Temperature_Sensor"
    rule = {"check": "range", "group": cls, "unit": "°F", "low": 40, "high": 110}
    assert quality_checks.set_quality_check(
        db, "Hot room", "Zone Air Temperature Sensor", "value > 95", by="sam", commit=True
    ).ok
    app = build_app(TEST_URL)
    with signed_in(app, "viewer") as viewer:
        # what a rule can be for is read by anyone; setting one is an operator's
        groups = {g["group"]: g for g in viewer.get("/api/quality/rules/groups").json()["groups"]}
        assert groups["kind:number"]["points"] == 2
        assert (groups[cls]["words"], groups[cls]["points"], groups[cls]["units"]) == (
            "Zone Air Temperature Sensor",
            1,
            ["°F"],
        )
        assert viewer.post("/api/quality/rules", json={**rule, "commit": True}).status_code == 403
        gone = {"name": "Hot room", "commit": True}
        assert viewer.post("/api/quality/checks/remove", json=gone).status_code == 403
    with signed_in(build_app(TEST_URL), "operator") as operator:
        # a dry run says how many points the rule covers and saves nothing
        dry = operator.post("/api/quality/rules", json=rule).json()
        assert not dry["committed"] and dry["problems"] == []
        assert (dry["rule"]["points"], dry["rule"]["words"]) == (
            1,
            "a finding below 40 °F or above 110 °F",
        )
        assert operator.get("/api/quality/rules").json()["rules"] == []
        # what cannot be a rule is refused in words, as it is when asked for
        bad = operator.post("/api/quality/rules", json={**rule, "low": 200}).json()
        assert bad["problems"] == ["low is below high"]
        assert operator.post("/api/quality/rules", json={**rule, "commit": True}).json()[
            "committed"
        ]
        (one,) = operator.get("/api/quality/rules").json()["rules"]
        assert (one["group"], one["unit"], one["low"], one["high"]) == (cls, "°F", 40, 110)
        assert one["set_by"] == "test-operator"
        # set again it is changed, and the answer says what it was
        again = operator.post("/api/quality/rules", json={**rule, "high": 120, "commit": True})
        assert again.json()["before"] == "a finding below 40 °F or above 110 °F"
        assert len(operator.get("/api/quality/rules").json()["rules"]) == 1
        # taken away: its points go back to what Plenum comes with
        off = {"check": "range", "group": cls, "unit": "°F", "remove": True, "commit": True}
        assert operator.post("/api/quality/rules", json=off).json()["committed"]
        assert operator.get("/api/quality/rules").json()["rules"] == []
        assert operator.post("/api/quality/rules", json=off).json()["problems"]
        # a check of one's own is listed and taken away there too
        assert [c["name"] for c in operator.get("/api/quality/checks").json()["checks"]] == [
            "Hot room"
        ]
        assert operator.post("/api/quality/checks/remove", json=gone).json()["committed"]
        assert operator.get("/api/quality/checks").json()["checks"] == []
        # the list of what was cleaned is asked for by one word
        got = operator.get(
            "/api/quality", params={"building": real["building"], "outcome": "cleaned"}
        )
        assert got.json()["problems"] == [] and got.json()["total"] == 0


@needs_store
def test_a_person_says_what_happens_to_a_finding(real):
    db, zat = real["db"], real["zat"]
    values = _wiggle(1800)
    values[300] = 120.0  # a spike
    _series(db, zat, values[:340] + [71.3] * 1460)  # and a flatline, still going on
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    got, fs = _found(real, since=START)
    by = {f.kind: f for f in fs}
    assert set(by) == {"spike", "flatline"} and got.undecided == 2
    assert all(f.outcome is None for f in fs)
    spike, flat = by["spike"], by["flatline"]
    # a dry run says and does nothing
    dry = quality.decide(db, [spike.id], "dismiss", by="sam")
    assert dry.ok and dry.decided == 1 and not dry.committed
    assert _found(real, since=START)[0].undecided == 2
    # what cannot be said is refused
    assert not quality.decide(db, [spike.id], "fill").ok
    assert not quality.decide(db, [], "dismiss").ok
    assert not quality.decide(db, ["not-an-id"], "dismiss").ok
    assert not quality.decide(db, [spike.id], "source", again=True).ok
    assert not quality.decide(db, ["00000000-0000-0000-0000-000000000001"], "dismiss").ok
    before = quality.device_health(db, real["building"], now=NOW.replace(tzinfo=None))
    assert before.devices[0].now == 1
    # not a problem: it leaves the list and no longer counts against the device
    r = quality.decide(db, [spike.id], "dismiss", note="a door was open", by="sam", commit=True)
    assert r.committed and r.outcome_words == "Not a problem"
    # fix at the source: it stays listed while it goes on
    assert quality.decide(db, [flat.id], "source", by="sam", commit=True).ok
    got, fs = _found(real, since=START)
    assert [(f.kind, f.outcome, f.outcome_words, f.decided_by) for f in fs] == [
        ("flatline", "source", "Fix at the source", "sam")
    ]
    assert (got.total, got.undecided) == (1, 0)
    assert got.devices[0].groups[0].outcome == "source"
    done = _found(real, since=START, outcome="dismiss")[1]
    assert [(f.kind, f.note) for f in done] == [("spike", "a door was open")]
    assert len(_found(real, since=START, outcome="all")[1]) == 2
    assert _found(real, since=START, outcome="open")[1] == []
    assert not quality.findings(db, real["building"], outcome="nope").ok
    # the graph's findings say it too
    s = quality.series(db, zat, _at(290), _at(310), store=real["store"])
    assert [f.outcome for f in s.findings] == ["dismiss"]
    # a later run keeps what was said
    assert quality.run(db, store=real["store"]).ok
    assert [f.outcome for f in _found(real, since=START, outcome="all")[1]] == ["source", "dismiss"]
    # taking it back
    assert quality.decide(db, [spike.id], "open", commit=True).outcome is None
    assert _found(real, since=START)[0].undecided == 1
    # exclude marks the samples in the store (tests/test_quality_fix.py has the rest)
    ex = quality.decide(db, [spike.id], "exclude", by="sam", commit=True, store=real["store"])
    assert ex.ok and ex.samples == 1 and "marked excluded" in ex.note
    # dismissed for good: the check goes off for the point, and the finding ends
    r = quality.decide(db, [flat.id], "dismiss", again=True, by="sam", commit=True)
    assert r.rules == ["Flatline off for VAV-201 Zone Air Temperature Sensor"]
    from plenum.ops import quality_rules

    rules = quality_rules.quality_rules(db).rules
    assert [(x.check, x.target, x.off, x.words, x.points) for x in rules] == [
        ("flatline", "point", True, "off", 1)
    ]
    _look_again(real)
    flat = next(f for f in _found(real, since=START, outcome="all")[1] if f.kind == "flatline")
    assert flat.outcome == "dismiss" and flat.ended_at is not None
    after = quality.device_health(db, real["building"], now=NOW.replace(tzinfo=None))
    assert after.devices[0].now == 0


@needs_store
def test_a_missing_finding_has_nothing_to_exclude(real):
    db = real["db"]
    _series(db, real["zat"], _wiggle(1800), skip=range(180, 190))
    _series(db, real["zsp"], [72.0] * 1800)
    _go(real)
    gap = _found(real, since=START)[1][0]
    r = quality.decide(db, [gap.id], "exclude", commit=True, store=real["store"])
    assert r.problems == [
        "a missing finding has no samples to exclude: fix it at the source, or fill it"
    ]
    assert quality.decide(db, [gap.id], "source", commit=True).ok
    # it is over, so being fixed at the source it is closed: off the list of what to do
    assert _found(real, since=START)[1] == []
    assert [f.kind for f in _found(real, since=START, outcome="source")[1]] == ["missing"]
