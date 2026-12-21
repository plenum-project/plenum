"""0.37.0: checks that learn what is usual for a point (docs/data-quality.md,
Checks that learn)."""

import datetime as dt

from plenum.ops import quality, quality_checks, quality_fix, quality_learn
from plenum.publish import design
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import (  # noqa: F401  (fixture)
    START,
    _at,
    _found,
    _go,
    _series,
    needs_store,
    real,
)

DAYS = 35  # of history before START, a sample a minute
ZAT, ZSP = "Zone Air Temperature Sensor", "Zone Air Temperature Setpoint"
HOT = dt.datetime(2026, 11, 25, 15)  # three hours far above anything it reads
NIGHT = dt.datetime(2026, 11, 27, 3)  # three hours of a day's reading, at night
MOVED = dt.datetime(2026, 11, 29)  # the setpoint is three higher from here on


def _usual(t):
    """A room: warmer from 14:00 to 24:00 UTC, a little different every day."""
    return (72.0 if t.hour >= 14 else 66.0) + (t.minute % 7) * 0.1 + (t.toordinal() % 5) * 0.1


def _room(t):
    if HOT <= t < HOT + dt.timedelta(hours=3):
        return 95.0
    if NIGHT <= t < NIGHT + dt.timedelta(hours=3):
        return 72.0 + (t.minute % 7) * 0.1
    return _usual(t)


def _setpoint(t):
    return 72.0 + (t.toordinal() % 5) * 0.1 + (3.0 if t >= MOVED else 0.0)


def _history(w, room=None, setpoint=None):
    """Five weeks before START, written to the store as sent samples are."""
    room, setpoint = room or _room, setpoint or _setpoint
    cols, rows = quality_fix._COLS, []
    t = START - dt.timedelta(days=DAYS)
    while t < START:
        at = t.replace(tzinfo=dt.UTC)
        for point, value in ((w["zat"], room(t)), (w["zsp"], setpoint(t))):
            row = {"point_id": point, "ts": at, "val_num": value, "source": "polled", "sent_at": at}
            rows.append(tuple(row.get(c) for c in cols))
        t += dt.timedelta(minutes=1)
    w["store"].append_rows(design.POINT_DATA, rows, dedupe=False)


def test_a_learned_check_is_said_in_words_and_looks_when_an_hour_ends():
    assert quality_learn.words("unusual", "normal", 120) == (
        "Unusual for this point: readings far from what the point has read at that time of "
        "day in the last two weeks, for 2 hours or more (normal sensitivity)"
    )
    assert quality_learn.words("shift", "high", 120).endswith("two days (high sensitivity)")
    at = dt.datetime(2026, 12, 2, 10, 30)
    assert not quality_learn.steps("unusual", at, at + dt.timedelta(minutes=29))
    assert quality_learn.steps("unusual", at, at + dt.timedelta(minutes=30))
    assert not quality_learn.steps("shift", at, at + dt.timedelta(hours=13))
    assert quality_learn.steps("shift", at, at + dt.timedelta(hours=14))
    assert quality_learn.checks(quality._Point("a"))
    assert not quality_learn.checks(quality._Point("a", counter=True))
    assert not quality_learn.checks(quality._Point("a", kind="bool"))


@needs_store
def test_the_three_find_what_no_limit_would(real):  # noqa: F811
    db, store, b, zat, zsp = real["db"], real["store"], real["building"], real["zat"], real["zsp"]
    _series(db, zat, [_usual(_at(i)) for i in range(1800)])
    _series(db, zsp, [_setpoint(_at(i)) for i in range(1800)])
    _go(real)
    _history(real)
    since = START - dt.timedelta(days=21)

    def look(group, method, **kw):
        r = quality_checks.look(db, b, group, "", since, START, method=method, store=store, **kw)
        assert r.ok, r.problems
        return r

    three = dt.timedelta(hours=3)
    # far outside the same hours of the two weeks before (0.46.0): the hot afternoon, and
    # a day's reading at 3 am, which every other day is cool then
    seen = look(ZAT, "unusual")
    assert [(x.started_at, x.ended_at) for x in seen.found] == [
        (HOT, HOT + three),
        (NIGHT, NIGHT + three),
    ]
    one = seen.found[0]
    assert (one.low, one.high, one.samples) == (95.0, 95.0, 180)
    # usual is what the room reads in the afternoon, not over the whole day (0.46.0)
    assert 70 < one.usual_low < 72 and 73 < one.usual_high < 95
    assert seen.condition.startswith("Unusual for this point")
    assert (seen.points, seen.checked) == (1, 1)
    # a day's reading at night is inside every limit, and not what the room reads then
    # at that time of the week either
    seen = look(ZAT, "pattern")
    assert [(x.started_at, x.ended_at) for x in seen.found] == [
        (HOT, HOT + three),
        (NIGHT, NIGHT + three),
    ]
    assert seen.found[1].usual_high < 72 < seen.found[1].high
    # it must last: four hours is more than either did
    assert look(ZAT, "pattern", minutes=240).found == []
    # the setpoint moved and stayed: from the first day it was different
    seen = look(ZSP, "shift")
    assert [(x.started_at, x.ended_at) for x in seen.found] == [(MOVED, dt.datetime(2026, 12, 2))]
    assert look(ZAT, "shift").found == []
    # at that time of day the room barely moves, so even the lowest level flags 95 there
    # (0.46.0; over the whole day, which swings six, it did not)
    low = look(ZAT, "unusual", level="low").found
    assert [x.started_at for x in low] == [HOT, NIGHT]
    # `least` is counted from the nearest edge of the band shown: 95 is at least 11 above
    # the afternoon's band in each of its hours, 72 at night about 4 above the night's
    assert [x.started_at for x in look(ZAT, "unusual", least=8).found] == [HOT]
    assert look(ZAT, "unusual", least=25).found == []
    # what is asked for is checked as it is for a written check
    for ask, why in (
        ({"method": "odd"}, "method is one of unusual, pattern, shift"),
        ({"method": "unusual", "level": "loud"}, "level is one of low, normal, high"),
        ({"method": "unusual", "minutes": 90}, "whole hours"),
    ):
        r = quality_checks.look(db, b, ZAT, "", since, START, store=store, **ask)
        assert why in r.problems[0]
    r = quality_checks.look(db, b, "number", "", since, START, method="unusual", store=store)
    assert "a Brick point class or one point" in r.problems[0]
    r = quality_checks.look(db, b, ZAT, "value > 1", since, START, method="unusual", store=store)
    assert "takes no condition" in r.problems[0]


def _held(t):
    """A room held within a fifth of a degree, as a good controller holds one."""
    steady = 66.0 + (t.minute % 3) * 0.05 + (t.toordinal() % 3) * 0.05
    if HOT <= t < HOT + dt.timedelta(hours=3):
        return steady + 0.5  # half a degree up: far, counted in its own spread
    if NIGHT <= t < NIGHT + dt.timedelta(hours=3):
        return steady + 3.0
    return steady


@needs_store
def test_a_steady_point_is_not_flagged_for_a_move_nobody_would_look_at(real):  # noqa: F811
    db, store, b = real["db"], real["store"], real["building"]
    _series(db, real["zat"], [_held(_at(i)) for i in range(1800)])
    _series(db, real["zsp"], [_setpoint(_at(i)) for i in range(1800)])
    _go(real)
    _history(real, room=_held)
    since = START - dt.timedelta(days=21)

    def look(method, **kw):
        r = quality_checks.look(db, b, ZAT, "", since, START, method=method, store=store, **kw)
        assert r.ok, r.problems
        return [(x.started_at, x.ended_at) for x in r.found]

    three = dt.timedelta(hours=3)
    # half a degree is many of this room's spreads away, and is not flagged; three degrees is
    for method in ("unusual", "pattern"):
        assert look(method) == [(NIGHT, NIGHT + three)], method
        assert look(method, level="high") == [(NIGHT, NIGHT + three)], method
        # its owner may say the least that matters, in the point's own unit, counted from
        # the nearest edge of the usual band (0.46.0): three degrees up is about two outside
        assert look(method, least=1) == [(NIGHT, NIGHT + three)], method
        assert look(method, least=4) == [], method
    said = quality_checks.set_quality_check(db, "Odd", ZAT, "", method="unusual", least=2)
    assert said.ok and said.check.least == 2
    assert ", and at least 2 outside what is usual (normal sensitivity)" in said.check.words
    bad = quality_checks.set_quality_check(db, "Odd", ZAT, "value > 1", least=2)
    assert "least is for a check that learns" in bad.problems[0]


COLD = dt.datetime(2026, 11, 26, 7)  # the one morning the room was not warmed


def _morning(t):
    """A room held at 68, warmed to 73 every morning from 7 to 10 UTC, a little
    different every day: outside the middle half of the whole day, every day."""
    warm = 7 <= t.hour < 10 and not COLD <= t < COLD + dt.timedelta(hours=3)
    return (73.0 if warm else 68.0) + (t.minute % 3) * 0.05 + (t.toordinal() % 3) * 0.05


@needs_store
def test_a_daily_routine_is_never_unusual(real):  # noqa: F811
    """`unusual` compares with the same hours of the day (0.46.0): a room
    warmed every morning is what is usual in the morning, and is not flagged
    for it (compared with every hour, it was, every morning); the one morning
    it was not warmed is flagged."""
    db, store, b = real["db"], real["store"], real["building"]
    _series(db, real["zat"], [_morning(_at(i)) for i in range(1800)])
    _series(db, real["zsp"], [_setpoint(_at(i)) for i in range(1800)])
    _go(real)
    _history(real, room=_morning)
    since = START - dt.timedelta(days=21)
    for level in quality_learn.LEVELS:
        r = quality_checks.look(
            db, b, ZAT, "", since, START, method="unusual", level=level, store=store, minutes=60
        )
        assert r.ok, r.problems
        # only the cold morning, at its middle hour (the hours either side of it are
        # half warm, half not, in what is usual)
        assert [(x.started_at, x.ended_at) for x in r.found] == [
            (COLD + dt.timedelta(hours=1), COLD + dt.timedelta(hours=2))
        ], level
        assert r.found[0].low < 69 < r.found[0].usual_low, level


@needs_store
def test_a_saved_learned_check_runs_with_the_others(real, capsys, monkeypatch):  # noqa: F811
    from plenum import cli
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    live = [_usual(_at(i)) for i in range(1800)]
    live[602:782] = [95.0] * 180  # 16:00 to 19:00 UTC, the day after START began
    _series(db, zat, live)
    _series(db, zsp, [_setpoint(_at(i)) for i in range(1800)])
    _send(real)
    dry = quality_checks.set_quality_check(db, "Odd room", ZAT, "", method="unusual")
    assert dry.ok and not dry.committed
    assert (dry.check.method, dry.check.level, dry.check.minutes) == ("unusual", "normal", 120)
    assert (dry.check.points, dry.check.checked) == (1, 1)
    assert "next hour that ends" in dry.note
    assert quality_checks.set_quality_check(db, "Odd room", ZAT, "", method="unusual", commit=True)
    did = quality_checks.set_quality_check(
        db, "Moved", f"point:{zsp}", "", method="shift", level="high", commit=True
    )
    assert did.committed and did.check.minutes == 0
    listed = quality_checks.quality_checks(db).checks
    assert [(c.name, c.method, c.condition) for c in listed] == [
        ("Moved", "shift", ""),
        ("Odd room", "unusual", ""),
    ]
    assert listed[1].words.startswith("Unusual for this point: readings far from")
    assert quality_checks.longest(db.cursor()) == dt.timedelta(hours=2)
    # the store is given its history, then the run goes through the look-back a day at a time
    with db.cursor() as cur:
        cur.execute("select count(*) from quality_finding")
        assert cur.fetchone()[0] == 0
    db.rollback()
    _history(real)
    assert quality.run(db, store=real["store"]).ok
    _, found = _found(real, since=START - dt.timedelta(days=30))
    mine = sorted((f.started_at, f.ended_at, f.point_id) for f in found if f.kind == "custom")
    hot = _at(602)
    assert mine == [
        (HOT, HOT + dt.timedelta(hours=3), zat),
        (NIGHT, NIGHT + dt.timedelta(hours=3), zat),  # a day's reading at 3 am (0.46.0)
        (MOVED, dt.datetime(2026, 12, 3), zsp),  # the last whole day the run saw
        (hot, hot + dt.timedelta(hours=3), zat),
    ]
    words = {f.started_at: f.words for f in found if f.kind == "custom"}
    assert words[hot].startswith("Odd room: read 95 °F where ") or words[hot].startswith(
        "Odd room: read 95 where "
    )
    assert " is usual, over 3 h" in words[hot]
    # the same hours were hot a week before: that does not hide these from the pattern
    seen = quality_checks.look(
        db, real["building"], ZAT, "", START, _at(1799), method="pattern", store=real["store"]
    )
    assert [(x.started_at, x.ended_at) for x in seen.found] == [(hot, hot + dt.timedelta(hours=3))]
    # a run with nothing new past the hour finds nothing again and loses nothing
    assert quality.run(db, store=real["store"]).buildings[0].found == 0
    # the page and the shell ask as the tools do
    store = real["store"]
    monkeypatch.setattr(quality.core, "open_store", lambda conn, actor=None: store)
    monkeypatch.setattr(store, "close", lambda: None)
    say = {"name": "Night", "group": ZAT, "method": "pattern", "level": "high", "minutes": 180}
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        assert viewer.post("/api/quality/checks", json=say).status_code == 403
        listed = viewer.get("/api/quality/checks").json()["checks"]
        assert [(c["name"], c["method"], c["level"]) for c in listed] == [
            ("Moved", "shift", "high"),
            ("Odd room", "unusual", "normal"),
        ]
    with signed_in(build_app(TEST_URL), "operator") as operator:
        dry = operator.post("/api/quality/checks", json=say).json()
        assert not dry["committed"] and dry["check"]["minutes"] == 180
        assert dry["check"]["words"].endswith("for 3 hours or more (high sensitivity)")
        bad = operator.post("/api/quality/checks", json={**say, "group": "number"}).json()
        assert "a Brick point class or one point" in bad["problems"][0]
    b = real["building"]
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert (
        cli.main(["quality", "look", b, ZAT, "", "2026-11-20", "2026-12-01", "--learn", "unusual"])
        == 0
    )
    out = capsys.readouterr().out
    assert "2 found" in out and "read 95 °F where " in out and " is usual" in out
    assert (
        cli.main(["quality", "custom", "Night", ZAT, "--learn", "pattern", "--level", "low"]) == 0
    )
    assert "would set: Night, Zone Air Temperature Sensor: Broke its daily pattern" in (
        capsys.readouterr().out
    )
    # turned into a written check, it is one: the method goes
    did = quality_checks.set_quality_check(db, "Odd room", ZAT, "value > 90", commit=True)
    assert did.committed and did.check.method is None and "Unusual" in did.before


def _send(w):
    """Start the building streaming and send what Postgres holds, without checking it."""
    from plenum.ops import stream
    from tests.test_quality import NOW

    r = stream.start_streaming(w["db"], w["building"], by="sam", commit=True, store=w["store"])
    assert r.ok, r.problems
    for _ in range(20):
        s = stream.stream(w["db"], store=w["store"], now=NOW)
        assert s.ok
        if s.buildings[0].caught_up:
            break
