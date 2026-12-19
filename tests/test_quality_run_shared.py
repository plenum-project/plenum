"""0.45.2: the data quality run on an install of many small buildings.

The run read the whole model's setups again for each building, so it cost
about the same for every building however few its points. It now reads
them once a run. And one building's send failing no longer keeps the
checks (and the virtual points) from the buildings whose send worked."""

from plenum.ops import quality, stream, virtual_calc
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)


def test_the_points_read_with_what_a_run_shares_are_the_same(bound, monkeypatch):  # noqa: F811
    db, b = bound["db"], bound["building"]
    r = stream.start_streaming(db, b, by="sam", commit=True, store=bound["store"])
    assert r.ok, r.problems
    with db.cursor() as cur:
        alone = quality._points(cur, b)
    db.rollback()
    shared = quality._shared(db)
    loads = []
    real_load = quality.publish_points.load
    monkeypatch.setattr(
        quality.publish_points, "load", lambda *a, **k: loads.append(1) or real_load(*a, **k)
    )
    with db.cursor() as cur:
        once = quality._points(cur, b, shared=shared)
        again = quality._points(cur, b, shared=shared)
    db.rollback()
    assert alone and once == alone and again == alone
    assert loads == []  # the model is not read again for each building
    assert quality._overlap(once, custom=shared.custom) == quality._overlap(alone, db)


def test_the_checks_run_when_one_buildings_send_failed(db, monkeypatch):
    from plenum.cli import main
    from tests.conftest import TEST_URL

    ran = []

    def sent(conn, budget_s=None):
        r = stream.StreamResult()
        r.buildings = [
            stream.Streamed(id="a", name="Building A", rows=10),
            stream.Streamed(id="b", name="Building B", error="the store refused"),
        ]
        return r

    monkeypatch.setattr(stream, "stream", sent)
    monkeypatch.setattr(
        virtual_calc, "run", lambda conn, **kw: ran.append("virtual") or virtual_calc.CalcResult()
    )
    monkeypatch.setattr(
        quality, "run", lambda conn, **kw: ran.append("checks") or quality.RunResult()
    )
    # the run still says a send failed
    assert main(["--database-url", TEST_URL, "publish", "stream"]) == 1
    assert ran == ["virtual", "checks"]


def test_nothing_goes_on_when_nothing_could_be_sent(db, monkeypatch):
    from plenum.cli import main
    from tests.conftest import TEST_URL

    ran = []

    def refused(conn, budget_s=None):
        r = stream.StreamResult()
        r.problems.append("nothing was sent: the store did not answer")
        return r

    monkeypatch.setattr(stream, "stream", refused)
    monkeypatch.setattr(virtual_calc, "run", lambda conn, **kw: ran.append("virtual"))
    monkeypatch.setattr(quality, "run", lambda conn, **kw: ran.append("checks"))
    assert main(["--database-url", TEST_URL, "publish", "stream"]) == 1
    assert ran == []
