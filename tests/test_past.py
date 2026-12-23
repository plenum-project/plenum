"""0.41.0: bring in past data. A person asks a sync source for the history
it holds from before Plenum; its sender picks the request up, sends a month
at a time to the landing table, and Plenum copies each month to the points
(ops/past.py). The building is test_history's: two published points that
carry historian ids, on a real store. The sender is this file."""

import datetime as dt

import pytest

from plenum.ops import history, past, sync
from plenum.ops.credentials import Denied
from plenum.publish import design
from tests.test_history import OWN, ZAT, ZSP, _data, hist  # noqa: F401  (fixture)
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import needs_store, real  # noqa: F401  (fixture)

LIST = [
    {"id": ZAT, "name": "Zone temp", "group": "North Site", "kind": "number", "unit": "°F"},
    {"id": ZSP, "name": "Zone setpoint", "group": "North Site", "kind": "number", "unit": "°F"},
    {"id": "h:nobody", "name": "Spare", "group": "North Site", "kind": "number"},
    {"id": "h:gate", "name": "Gate open", "group": "South Site", "kind": "bool"},
]
SINCE = "2026-08"  # before the points' first samples of their own (OWN)


@pytest.fixture
def src(hist):  # noqa: F811
    """test_history's building, and a sync source `hist` whose point ids are
    the historian ids the building's two points carry."""
    db = hist["db"]
    with db.cursor() as cur:
        cur.execute("delete from acquisition_node where kind = 'sync'")
    db.commit()
    r = sync.add_sync_source(db, "hist", "Old historian", by="sam", commit=True)
    assert r.ok and r.committed, r.problems
    hist["token"] = r.token
    assert sync.receive_points(db, r.token, {"sender": "test 1.0", "points": LIST})["added"] == 4
    yield hist
    db.rollback()
    with db.cursor() as cur:
        cur.execute("delete from acquisition_node where kind = 'sync'")
    db.commit()


def _ask(w, **kw):
    kw.setdefault("since", SINCE)
    return past.ask_past(w["db"], "hist", by="sam", store=w["store"], **kw)


def _land(w, rows):
    """What a sender does with a month: write rows to the landing table."""
    stamp = dt.datetime(2026, 12, 15, 0, 0)  # noqa: DTZ001
    w["store"].append_rows(
        design.HISTORY_LANDING,
        [
            (sid, dt.datetime.fromisoformat(ts), v, None, None, None, "test", stamp)
            for sid, ts, v in rows
        ],
    )


def _send(w, rows=(), earliest=None, stop_after=None):
    """Play the sender until nothing waits: take each month handed out, land
    the rows that fall in it, and report. -> the months it was handed."""
    db, token, seen = w["db"], w["token"], []
    while True:
        got = past.past_next(db, token)
        if got["request"] is None:
            return seen
        seen.append(got)
        a = dt.datetime.fromisoformat(got["from"].replace("Z", ""))
        t = dt.datetime.fromisoformat(got["until"].replace("Z", ""))
        mine = [r for r in rows if r[0] in got["ids"] and a <= dt.datetime.fromisoformat(r[1]) < t]
        if mine:
            _land(w, mine)
        body = {"request": got["request"], "month": got["month"], "rows": len(mine)}
        if earliest:
            body["earliest"] = earliest
        assert past.past_report(db, token, body)["taken"]
        if stop_after and len(seen) >= stop_after:
            return seen


ROWS = [
    (ZAT, "2026-10-05 00:00:00", 70.0),
    (ZAT, "2026-10-05 00:15:00", 71.0),
    (ZSP, "2026-10-05 00:00:00", 72.0),
    ("h:nobody", "2026-10-05 00:00:00", 1.0),
]


@needs_store
def test_a_request_is_sent_a_month_at_a_time_and_copied_to_the_points(src):
    db, store, token = src["db"], src["store"], src["token"]
    # the points that know where their past data comes from: the two published
    # points whose historian ids are ids of the source. Nobody bound anything.
    st = past.past_data(db, "hist")
    assert [(s.name, s.points, s.ready) for s in st.sites] == [
        ("North Site", 3, 2),
        ("South Site", 1, 0),
    ]
    assert sync.wanted(db, token)["past"] is None
    dry = _ask(src)
    assert dry.ok and not dry.committed and dry.points == 2
    assert [(x["site"], x["points"]) for x in dry.sites] == [("North Site", 2)]
    assert past.past_data(db, "hist").requests == []
    r = _ask(src, commit=True)
    assert r.committed and r.sites[0]["request"]
    rid = r.sites[0]["request"]
    # asked twice: the one that is open stands
    again = _ask(src, commit=True)
    assert not again.ok and "already being brought in" in again.problems[0]

    (q,) = past.past_data(db, "hist").requests
    assert (q.state, q.site, q.since, q.months_done) == ("waiting", "North Site", SINCE, 0)
    assert q.months[0].month == q.until and q.months[-1].month == SINCE
    # the sender is told at its next call, and handed the newest month first
    brief = sync.wanted(db, token)["past"]
    assert brief == {"request": rid, "group": "North Site", "month": q.until}
    got = past.past_next(db, token)
    assert got["month"] == q.until and got["ids"] == [ZAT, ZSP] and got["group"] == "North Site"
    assert got["table"] == "history_landing" and got["from"].endswith("-01T00:00:00Z")
    # a sender stopped part way is handed the same month again
    assert past.past_next(db, token)["month"] == q.until
    assert past.past_data(db, "hist").requests[0].state == "sending"
    # a month that was not handed out is not taken
    with pytest.raises(ValueError, match="not handed"):
        past.past_report(db, token, {"request": rid, "month": SINCE, "rows": 1})
    with pytest.raises(Denied):
        past.past_next(db, "pln_nope")

    # the sender sends every month; the source holds nothing before October
    seen = _send(src, ROWS, earliest="2026-10-05T00:00:00Z")
    assert seen[0]["month"] == q.until and seen[-1]["month"] == "2026-10"
    q = past.past_data(db, "hist").requests[0]
    states = {m.month: m.state for m in q.months}
    assert states["2026-10"] == "sent" and states["2026-09"] == states[SINCE] == "skipped"
    assert "nothing this far back" in q.months[-1].note
    assert sync.wanted(db, token)["past"] is None

    # Plenum copies what was sent, a month at a time, and the request is done
    assert _data(src, src["zat"]) == []
    assert past.work(db, store) == len(seen)
    assert [v for _, v, _, _ in _data(src, src["zat"])] == [70.0, 71.0]
    assert [v for _, v, _, _ in _data(src, src["zsp"])] == [72.0]
    q = past.past_data(db, "hist").requests[0]
    assert (q.state, q.months_done, q.months_all) == ("done", len(q.months), len(q.months))
    assert (q.sent_rows, q.samples) == (3, 3) and q.ended_at is not None
    october = next(m for m in q.months if m.month == "2026-10")
    assert (october.state, october.sent_rows, october.samples) == ("copied", 3, 3)
    assert past.work(db, store) == 0
    (north, _south) = past.past_data(db, "hist").sites
    assert north.sent_from == "2026-10" and not north.asked
    # the copy is the history import's own: its status shows the month copied
    h = history.history_status(db, src["building"], store=store)
    assert [(m.month, m.state) for m in h.months if m.month == "2026-10"] == [("2026-10", "copied")]


@needs_store
def test_a_later_ask_sends_only_what_is_new(src):
    db, store = src["db"], src["store"]
    assert _ask(src, since="2026-10", commit=True).committed
    first = _send(src, ROWS)
    assert past.work(db, store) == len(first)
    # the same again: every point was sent those months, so nothing is handed out
    assert _ask(src, since="2026-10", commit=True).committed
    assert _send(src, ROWS) == []
    q = past.past_data(db, "hist").requests[0]
    assert q.state == "done" and {m.state for m in q.months} == {"skipped"}
    assert q.months[0].note == "already sent for every point"
    # further back: only the months before are handed out
    assert _ask(src, since="2026-08", commit=True).committed
    assert [g["month"] for g in _send(src, ROWS)] == ["2026-09", "2026-08"]
    assert past.work(db, store) == 2
    # `again` sends it all once more, and the copy adds nothing a point has
    assert _ask(src, since="2026-10", again=True, commit=True).committed
    assert _send(src, ROWS)[-1]["month"] == "2026-10"
    past.work(db, store)
    assert past.past_data(db, "hist").requests[0].samples == 0
    assert len(_data(src, src["zat"])) == 2


@needs_store
def test_a_month_that_cannot_be_sent_stops_the_request_until_it_is_tried_again(src):
    db, store, token = src["db"], src["store"], src["token"]
    rid = _ask(src, since="2026-10", commit=True).sites[0]["request"]
    got = past.past_next(db, token)
    body = {"request": rid, "month": got["month"], "error": "the store refused: no such user"}
    assert past.past_report(db, token, body) == {"source": "hist", "taken": False, "more": False}
    q = past.past_data(db, "hist").requests[0]
    assert q.state == "stopped" and "no such user" in q.error and q.months[0].state == "failed"
    assert sync.wanted(db, token)["past"] is None
    assert past.past_next(db, token)["request"] is None
    assert not past.retry_past(db, rid, by="sam").committed
    assert past.retry_past(db, rid, by="sam", commit=True).committed
    assert not past.retry_past(db, rid, by="sam", commit=True).ok  # it is open again
    seen = _send(src, ROWS)
    assert seen[0]["month"] == got["month"]
    assert past.work(db, store) == len(seen)
    assert past.past_data(db, "hist").requests[0].state == "done"
    # cancelling: what waits is not sent
    rid = _ask(src, since="2026-06", commit=True).sites[0]["request"]
    _send(src, ROWS, stop_after=1)
    assert not past.cancel_past(db, rid, by="sam").committed
    r = past.cancel_past(db, rid, by="sam", commit=True)
    assert r.committed and r.state == "cancelled"
    assert past.past_next(db, token)["request"] is None
    assert past.work(db, store) == 1  # the month that was in is still copied
    q = past.past_data(db, "hist").requests[0]
    assert q.state == "cancelled" and not past.cancel_past(db, rid, commit=True).ok
    assert not past.cancel_past(db, "nope", commit=True).ok


@needs_store
def test_what_cannot_be_asked_says_why(src):
    db = src["db"]
    assert "no site" in _ask(src, site="West").problems[0]
    r = _ask(src, site="South Site")
    assert not r.ok and "no point takes past data from South Site" in r.problems[0]
    assert "not a month" in _ask(src, since="October").problems[0]
    assert "has not come yet" in _ask(src, since="2999-01").problems[0]
    assert "at most" in _ask(src, since="1900-01").problems[0]
    assert not past.ask_past(db, "nope").ok and not past.past_data(db, "nope").ok
    assert past.past_data(db).requests == []
    # by its site's id, and two years when it does not say how far back
    north = past.past_data(db, "hist").sites[0]
    r = past.ask_past(db, "hist", site=north.id, store=src["store"])
    assert r.ok and r.sites[0]["months"] == 25
    # past data lands in the store, so a Plenum with no store set up says so before asking
    r = past.ask_past(db, "hist", commit=True)
    assert not r.committed and "data foundation" in r.problems[0]
    assert past.past_data(db, "hist").requests == []


@needs_store
def test_the_screens_the_tools_and_the_shell_do_the_same(src, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    store, token = src["store"], src["token"]
    monkeypatch.setattr(history.core, "open_store", lambda conn, actor=None: store)
    monkeypatch.setattr(store, "close", lambda: None)
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        got = viewer.get("/api/sync-sources/hist/past").json()
        assert [s["ready"] for s in got["sites"]] == [2, 0] and got["requests"] == []
    # asking sets the source system reading for hours: an admin's, like Learn
    with signed_in(build_app(TEST_URL), "operator") as operator:
        assert operator.post("/api/sync-sources/hist/past", json={}).status_code == 403
    with signed_in(build_app(TEST_URL), "admin") as admin:
        dry = admin.post("/api/sync-sources/hist/past", json={"since": "2026-10"}).json()
        assert dry["points"] == 2 and not dry["committed"]
        made = admin.post(
            "/api/sync-sources/hist/past", json={"since": "2026-10", "commit": True}
        ).json()
        rid = made["sites"][0]["request"]
        assert made["committed"]
        assert not admin.post(f"/api/sync-sources/hist/past/{rid}/retry", json={}).json()[
            "committed"
        ]
        # the sender's two calls need no session, only its token
        admin.cookies.clear()
        sender = {"Authorization": f"Bearer {token}"}
        assert admin.get("/api/sync/past").status_code == 403
        assert admin.get("/api/sync/wanted", headers=sender).json()["past"]["request"] == rid
        got = admin.get("/api/sync/past", headers=sender).json()
        assert got["request"] == rid and got["ids"] == [ZAT, ZSP]
        bad = admin.post("/api/sync/past", json={"nope": 1}, headers=sender)
        assert bad.status_code == 400 and "request" in bad.json()["detail"]
        body = {"request": rid, "month": got["month"], "rows": 0}
        assert admin.post("/api/sync/past", json=body).status_code == 403
        assert admin.post("/api/sync/past", json=body, headers=sender).json()["taken"]
    _send(src, ROWS)

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["past_data"].annotations.read_only_hint is True
            for name in ("bring_in_past_data", "cancel_past_data", "retry_past_data"):
                assert "commit" in listed[name].input_schema["properties"]
            got = (await c.call_tool("past_data", {"source": "hist"})).structured_content
            assert got["requests"][0]["id"] == rid and got["sites"][0]["ready"] == 2
            dry = (await c.call_tool("cancel_past_data", {"request": rid})).structured_content
            assert not dry["committed"] and dry["site"] == "North Site"

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["sync", "past", "hist", "--work"]) == 0
    assert "copied to the points" in capsys.readouterr().out
    assert cli.main(["sync", "past", "hist", "--months"]) == 0
    out = capsys.readouterr().out
    assert "North Site: 2 points take past data" in out and "sent back to 2026-10" in out
    assert "done" in out and "3 samples added" in out and "2026-10  copied" in out
    assert cli.main(["sync", "past", "hist", "--ask", "--since", "2026-09"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["sync", "past", "hist", "--ask", "--site", "West"]) == 1
    assert cli.main(["sync", "past", "hist", "--cancel", rid]) == 1  # it has ended
    assert "has ended" in capsys.readouterr().err
    assert OWN
