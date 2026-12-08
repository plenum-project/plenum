"""0.22.0: Trends, points over time read from the store (ops/trends.py,
docs/trends.md)."""

import datetime as dt
import re
from pathlib import Path

from plenum import ops
from plenum.ops import quality_fix, trends
from tests.test_point_data import _start, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import START, _at, needs_store, real  # noqa: F401  (fixtures)
from tests.test_quality_fix import gap  # noqa: F401  (fixture)

DAY = dt.timedelta(days=1)


def test_auto_takes_the_shortest_interval_that_stays_readable():
    hour = 3600
    assert trends.auto_interval(24 * hour) == 60  # a day: every minute
    assert trends.auto_interval(7 * 24 * hour) == 900
    assert trends.auto_interval(30 * 24 * hour) == 3600
    assert trends.auto_interval(90 * 24 * hour) == 86400
    assert trends.auto_interval(5 * 365 * 24 * hour) == 86400  # never longer than a day


def test_what_can_be_asked_is_checked_before_anything_is_read(bound):  # noqa: F811
    db, zat = bound["db"], bound["zat"]
    end = START + DAY

    def no(points, start=START, end=end, **kw):
        r = ops.trend(db, points, start, end, store=bound["store"], **kw)
        assert not r.ok and not r.points
        return r.problems[0]

    assert no([]) == "name at least one point"
    assert no(["VAV-201"]) == "points are named by their ids"
    assert no([zat], start="yesterday") == "start and end are times"
    assert no([zat], start=end, end=START) == "the range ends before it starts"
    assert "at most 24" in no([f"00000000-0000-0000-0000-{i:012d}" for i in range(25)])
    assert no([zat], interval="7").startswith("interval is auto, samples")
    assert "too many values" in no([zat], end=START + 30 * DAY, interval=60)
    assert no([zat], time_zone="Mars/Olympus") == "Mars/Olympus is not a time zone"
    assert no([zat], time_zone="x'; DROP") == "x'; DROP is not a time zone"


def test_a_point_never_published_says_so_and_the_store_is_not_asked(bound):  # noqa: F811
    db, zat = bound["db"], bound["zat"]
    gone = "00000000-0000-0000-0000-000000000001"
    r = ops.trend(db, [zat, gone], START, START + DAY, store=None)
    assert r.ok and r.interval_s == 60
    mine, other = r.points
    assert mine.name and "not published yet" in mine.problem and not mine.values
    assert other.problem == "there is no such point"
    # the picker is told which points have samples: none yet, then the published ones
    assert ops.trend_points(db).stored == []
    _start(bound)
    got = ops.trend_points(db, bound["building"])
    assert got.ok and zat in got.stored and got.meter_points == []


@needs_store
def test_points_come_as_one_value_an_interval_or_as_every_sample(gap, monkeypatch):  # noqa: F811
    db, zat, zsp, store = gap["db"], gap["zat"], gap["zsp"], gap["store"]
    first, last = START - dt.timedelta(minutes=1), _at(1799)
    r = ops.trend(db, [zat, zsp], first, last, 3600, store=store)
    assert r.ok, r.problems
    t, sp = r.points
    assert (t.name, t.owner, t.building, t.unit, t.kind) == (
        "Zone Air Temperature Sensor", "VAV-201", "Building A", "°F", "number",
    )  # fmt: skip
    assert (t.samples, sp.samples) == (1790, 1800)
    assert len(sp.values) == 31 and {tuple(v[1:]) for v in sp.values} == {(72.0, 72.0, 72.0, None)}
    assert sp.values[0][0] == "2026-12-02T05:00:00" and sp.values[-1][0] == "2026-12-03T11:00:00"
    # the spike is one sample of sixty: the mean hardly moves, the highest says it
    by_hour = {v[0]: v for v in t.values}
    spike = by_hour["2026-12-02T10:00:00"]
    assert spike[3] == 120.0 and spike[1] < 72 and spike[2] >= 70
    assert by_hour["2026-12-02T12:00:00"][3] == 900.0
    # the findings against it in the range come with it, none decided yet
    assert sorted(f.kind for f in t.findings) == ["missing", "range", "spike"]
    assert {f.outcome for f in t.findings} == {None} and all(f.words for f in t.findings)
    assert sp.findings == []

    # every sample, as stored
    s = ops.trend(db, [zat], first, _at(59), "samples", store=store)
    assert s.ok and s.interval_s == 0
    assert [v[0] for v in s.points[0].values] == [_at(m).isoformat() for m in range(60)]
    assert s.points[0].values[0][1:] == [70.0, None, None, None]
    # and refused when there are too many of them
    monkeypatch.setattr(trends, "MAX_SAMPLES", 500)
    no = ops.trend(db, [zat, zsp], first, last, "samples", store=store)
    assert not no.ok and "3,590 samples" in no.problems[0]

    # a day starts where the person looking is
    d = ops.trend(db, [zsp], first, last, 86400, "America/Los_Angeles", store=store)
    assert d.ok, d.problems
    assert [v[0] for v in d.points[0].values] == [
        "2026-12-01T08:00:00", "2026-12-02T08:00:00", "2026-12-03T08:00:00",
    ]  # fmt: skip
    u = ops.trend(db, [zsp], first, last, 86400, store=store)
    assert [v[0] for v in u.points[0].values] == ["2026-12-02T00:00:00", "2026-12-03T00:00:00"]


@needs_store
def test_what_a_person_filled_or_excluded_is_marked(gap):  # noqa: F811
    db, zat, store = gap["db"], gap["zat"], gap["store"]
    first, last = START - dt.timedelta(minutes=1), _at(1799)
    assert quality_fix.fill(db, gap["by"]["missing"].id, "line", commit=True, store=store).ok
    assert quality_fix.exclude(db, gap["by"]["range"].id, commit=True, store=store).ok
    s = ops.trend(db, [zat], _at(170), _at(410), "samples", store=store).points[0]
    marks = {v[0]: v[4] for v in s.values if v[4]}
    assert [m for m in marks.values()].count("estimated") == 10
    assert marks[_at(180).isoformat()] == "estimated" and marks[_at(401).isoformat()] == "excluded"
    gone = next(v for v in s.values if v[0] == _at(401).isoformat())
    assert gone[1] is None  # excluded: no value
    r = ops.trend(db, [zat], first, last, 300, store=store).points[0]
    by = {v[0]: v for v in r.values}
    assert by["2026-12-02T08:55:00"][4] == "estimated"  # minutes 180 to 181 are in it
    assert by["2026-12-02T12:35:00"][4] == "excluded" and by["2026-12-02T12:35:00"][3] < 100
    assert by["2026-12-02T07:00:00"][4] is None
    # decided findings come with what was decided
    said = {f.kind: f.outcome_words for f in r.findings}
    assert said == {"missing": "Filled", "range": "Excluded", "spike": ""}


def test_the_help_names_only_controls_the_page_has():
    root = Path(__file__).resolve().parents[1]
    page = re.sub(
        r"\s+",
        " ",
        "".join(
            (root / "ui/src" / f).read_text()
            for f in ("pages/Trends.tsx", "BuildingScope.tsx", "PointDetail.tsx")
        ),
    )
    named = set(re.findall(r"\*\*([^*]+)\*\*", ops.help("trends").text))
    for name in sorted(named):
        assert name in page, f"the help names {name}, which the page does not have"
