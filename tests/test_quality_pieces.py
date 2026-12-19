"""0.45.3: the data quality checks at scale.

Seen on an install whose checks had stopped for a day: the first run held one
transaction for half an hour on one building, writing its findings one
statement at a time, and the timer's next send waited behind it. Now the
findings of a window are written together, a long catch-up is done in pieces
of time that each commit, the run's time is honoured inside a building, and a
run that ends on its time is recorded as one that worked."""

import datetime as dt
import uuid
from types import SimpleNamespace

from plenum import ops
from plenum.ops import quality, settings
from plenum.ops.quality import _Found, _Point
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import (  # noqa: F401  (fixture)
    START,
    _series,
    needs_store,
    real,
)
from tests.test_quality_learn import _send

DAYS = 2  # of backlog before START, a sample a minute
MIN = dt.timedelta(minutes=1)


def _rows(db):
    """Every finding as it is kept, without its id or times of writing."""
    with db.cursor() as cur:
        cur.execute(
            "select point_id::text, kind, started_at, ended_at, samples, detail, check_id "
            "from quality_finding order by point_id, kind, started_at"
        )
        rows = cur.fetchall()
    db.rollback()
    return rows


def _forget(db):
    """As if the checks had never run."""
    with db.cursor() as cur:
        cur.execute(
            "delete from quality_finding; delete from quality_building; "
            "delete from quality_point_day; delete from quality_point; delete from job_run"
        )
    db.commit()


def _backlog(w):
    """Two days before START with a spike every 40 minutes and an hour out of
    range each day, in the store as sent samples are; then the 1,800 minutes
    from START in Postgres, sent by the stream."""
    from plenum.ops import quality_fix
    from plenum.publish import design

    cols, rows = quality_fix._COLS, []
    t = START - dt.timedelta(days=DAYS)
    i = 0
    while t < START:
        at = t.replace(tzinfo=dt.UTC)
        v = 70 + (i % 7) * 0.1
        if i % 40 == 20:
            v = 120.0  # a spike: there and back
        if t.hour == 3:
            v = 900.0  # no room is 900 °F
        for point, value in ((w["zat"], v), (w["zsp"], 72.0 + (i % 3) * 0.1)):
            row = {"point_id": point, "ts": at, "val_num": value, "source": "polled", "sent_at": at}
            rows.append(tuple(row.get(c) for c in cols))
        t += MIN
        i += 1
    w["store"].append_rows(design.POINT_DATA, rows, dedupe=False)
    _series(w["db"], w["zat"], [70 + (i % 7) * 0.1 for i in range(1800)])
    _series(w["db"], w["zsp"], [72.0] * 1800)
    # look back only as far as the backlog goes
    settings.set_setting(w["db"], quality.LOOK_BACK_DAYS, "3")
    w["db"].commit()
    _send(w)


@needs_store
def test_a_long_backlog_is_checked_in_pieces_that_each_commit(real):  # noqa: F811
    db, store = real["db"], real["store"]
    _backlog(real)

    # a run with no time left still does one piece, commits it, and says so
    first = quality.run(db, store=store, budget_s=0)
    one = first.buildings[0]
    assert first.ok and one.pieces == 1 and not one.caught_up
    with db.cursor() as cur:
        cur.execute("select look_back_from, checked_through from quality_building")
        floor, through = cur.fetchone()
        cur.execute("select scope, error from job_run where job = 'checks'")
        recorded = cur.fetchall()
    db.rollback()
    assert through == floor + quality._PIECE == one.checked_through
    # recorded as a run that worked, with more to do
    assert recorded == [("more to do: 1 of 1 buildings not caught up", None)]

    # each later run goes on from there until it has caught up
    runs = 1
    while not quality.run(db, store=store, budget_s=0).buildings[0].caught_up:
        runs += 1
        assert runs < 40
    assert runs > 4
    bounded = _rows(db)
    assert any(r[1] == "spike" for r in bounded) and any(r[1] == "range" for r in bounded)
    with db.cursor() as cur:
        cur.execute("select scope from job_run where job = 'checks' order by started_at desc")
        assert cur.fetchone()[0] is None  # the run that caught up has nothing left
    db.rollback()

    # one run with all the time it wants finds the same
    _forget(db)
    whole = quality.run(db, store=store, budget_s=10_000)
    assert whole.buildings[0].caught_up and whole.buildings[0].pieces > 4
    assert _rows(db) == bounded


@needs_store
def test_pieces_find_what_one_window_finds(real, monkeypatch):  # noqa: F811
    """The pieces are a way to commit as it goes, not another way to check."""
    db, store = real["db"], real["store"]
    _backlog(real)
    assert quality.run(db, store=store, budget_s=10_000).buildings[0].caught_up
    pieces = _rows(db)
    _forget(db)
    monkeypatch.setattr(quality, "_PIECE", dt.timedelta(days=30))
    r = quality.run(db, store=store, budget_s=10_000)
    assert r.buildings[0].pieces == 1
    assert _rows(db) == pieces


@needs_store
def test_a_building_the_run_had_no_time_for_goes_first_next_run(real):  # noqa: F811
    db, store = real["db"], real["store"]
    _backlog(real)
    site = ops.create(db, "Campus East", "rec:Site", commit=True).target.id
    other = ops.create(db, "Zeta Hall", "rec:Building", site, commit=True).target.id
    with db.cursor() as cur:
        cur.execute(
            "insert into point_stream_building (building_id, streaming, newest_sent) "
            "values (%s, true, %s)",
            (other, START),
        )
    db.commit()
    first = quality.run(db, store=store, budget_s=0)
    assert [(b.name, b.reached) for b in first.buildings] == [
        ("Building A", True),
        ("Zeta Hall", False),
    ]
    second = quality.run(db, store=store, budget_s=0)
    assert [(b.name, b.reached) for b in second.buildings] == [
        ("Zeta Hall", True),
        ("Building A", False),
    ]
    # the command line says what was not reached
    from plenum.cli import _quality_lines

    assert "Building A: not reached in this run's time" in _quality_lines(second)


def test_a_windows_findings_are_written_together_and_join_as_before(db):
    """Two findings, then a third that bridges them: one row with the whole
    range, written once; the second never reaches the table."""
    building, point = str(uuid.uuid4()), str(uuid.uuid4())
    points = [_Point(point, expect_s=60)]
    t0 = dt.datetime(2026, 12, 1)
    at = [t0 + dt.timedelta(minutes=m) for m in (0, 10, 20, 30, 5, 25)]
    found = [
        _Found(point, "range", at[0], at[1], 10, {"min": 1.0}),
        _Found(point, "range", at[2], at[3], 10, {"max": 9.0}),
        _Found(point, "range", at[4], at[5], 20, {"max": 12.0}),
    ]
    statements = []

    class Counting:
        """The cursor, counting what is written."""

        def __init__(self, cur):
            self.cur = cur

        def execute(self, sql, *a, **kw):
            statements.append((sql.split()[0], 1))
            return self.cur.execute(sql, *a, **kw)

        def executemany(self, sql, rows, **kw):
            statements.append((sql.split()[0], len(rows)))
            return self.cur.executemany(sql, rows, **kw)

        def fetchall(self):
            return self.cur.fetchall()

    with db.cursor() as cur:
        new, gone = quality._merge(
            Counting(cur), building, points, found, t0, live=False, asked=False
        )
    db.commit()
    assert (new, gone) == (2, 0)  # counted as found, as one statement a finding counted them
    assert statements == [("select", 1), ("insert", 1)]  # what is kept, read; one row added
    rows = _rows(db)
    assert len(rows) == 1
    _p, kind, s, e, n, detail, _c = rows[0]
    assert (kind, s, e, n) == ("range", at[0], at[3], 20)
    assert detail == {"min": 1.0, "max": 12.0}

    # a later window that runs on from it changes the kept row in one statement
    later = at[3] - dt.timedelta(minutes=1)
    more = [_Found(point, "range", later, at[3] + dt.timedelta(minutes=5), 25, {"max": 15.0})]
    statements.clear()
    with db.cursor() as cur:
        quality._merge(Counting(cur), building, points, more, t0, live=False, asked=False)
    db.commit()
    assert statements == [("select", 1), ("update", 1)]
    [(_p, _k, s, e, n, detail, _c)] = _rows(db)
    assert (s, e, n, detail["max"]) == (at[0], at[3] + dt.timedelta(minutes=5), 25, 15.0)


def test_what_follows_the_send_has_what_is_left_of_the_run():
    """`plenum publish stream`: the virtual points and the checks work within
    what the send left of the run's time, and never less than a floor."""
    import time

    from plenum.cli import _AFTER_FLOOR, _left

    args = SimpleNamespace(total_seconds=270.0)
    now = time.monotonic()
    assert _left(args, now, 60.0) == 60.0  # a quick send leaves the step its own most
    assert 39.0 < _left(args, now - 230, 60.0) <= 40.0  # a slow one leaves what is left
    assert 29.0 < _left(args, now - 230, 60.0, keep=10.0) <= 30.0
    assert _left(args, now - 400, 60.0) == _AFTER_FLOOR  # never nothing


def test_diagnostics_reads_a_run_that_ended_on_its_time_as_one_that_worked(db):
    from plenum.ops import diagnostics, jobs

    now = dt.datetime.now(dt.UTC)
    jobs.record(db, "checks", now - dt.timedelta(minutes=5), 60.0, 40, "points")
    jobs.record(
        db, "checks", now, 60.0, 40, "points", scope="more to do: 1 of 2 buildings not caught up"
    )
    r = diagnostics.report(db)
    label = jobs.JOBS["checks"]
    rows = next(b.rows for s in r.sections for g in s.groups for b in g.blocks if b.title == label)
    said = {row.label: row.text for row in rows}
    assert said["Result"] == "worked, more to do"
    assert said["Of"] == "more to do: 1 of 2 buildings not caught up"
    assert not [w for w in r.warnings if w.id == "job/checks"]
