"""0.29.0: history import. A building's past samples are sent to a landing
table in the store and copied from there into point data (ops/history.py).

The copy is statements the store runs, so this needs a real ClickHouse
(PLENUM_TEST_CLICKHOUSE_URL) and is skipped without one. The building is
test_point_data's: VAV-201 with a zone temperature sensor (°F) and its
setpoint. The sender is a file."""

import datetime as dt

import pytest

from plenum import ops
from plenum.ops import history, stream
from plenum.ops import publish as pub
from plenum.publish import design
from tests.test_point_data import _samples, _topic, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)
from tests.test_quality import needs_store, real  # noqa: F401  (fixture)

NOW = dt.datetime(2026, 12, 3, 12, 0, tzinfo=dt.UTC)
OWN = dt.datetime(2026, 12, 3, 11, 0)  # the points' first samples of their own
ZAT, ZSP = "h:zat-01", "h:zsp-01"


@pytest.fixture
def hist(real, tmp_path):  # noqa: F811
    """The building streaming, its two points carrying historian ids, each
    with ten samples of its own from 11:00 on 2026-12-03."""
    db, store = real["db"], real["store"]
    name = store.database
    for t in ("history_landing", "history_map"):
        store.client.command(f"DROP TABLE IF EXISTS `{name}`.{t}")
    store._made.clear()
    assert ops.set_historian_id(db, real["zat"], ZAT, by="sam", commit=True).ok
    assert ops.set_historian_id(db, real["zsp"], ZSP, by="sam", commit=True).ok
    for p, v in ((real["zat"], 72.5), (real["zsp"], 72.0)):
        _samples(db, _topic(db, p), [v] * 10, start=OWN)
    r = stream.start_streaming(db, real["building"], by="sam", commit=True, store=store)
    assert r.ok, r.problems
    assert stream.stream(db, store=store, now=NOW).ok
    real["tmp"] = tmp_path
    return real


def _file(w, rows, name="history.csv", head="source_id,ts,value,unit"):
    path = w["tmp"] / name
    path.write_text(head + "\n" + "".join(",".join(str(c) for c in r) + "\n" for r in rows))
    return path


def _load(w, rows, **kw):
    r = history.load_history(w["db"], _file(w, rows, **kw), by="sam", commit=True, store=w["store"])
    assert r.ok and r.committed, r.problems
    return r


def _copy(w, **kw):
    return history.copy_history(
        w["db"], w["building"], by="sam", commit=True, store=w["store"], **kw
    )


def _data(w, point, source="historian"):
    return w["store"].query(
        "SELECT ts, val_num, source, in_alarm FROM {db}.point_data "
        "WHERE point_id = {p:UUID} AND source = {s:String} ORDER BY ts",
        {"p": point, "s": source},
    )


def _status(w):
    r = history.history_status(w["db"], w["building"], store=w["store"])
    assert r.ok, r.problems
    return r


@needs_store
def test_a_file_lands_and_a_copy_puts_it_under_the_points(hist):
    db, b = hist["db"], hist["building"]
    s = _status(hist)
    assert (s.points, s.with_id, s.landed, s.months) == (2, 2, 0, [])
    assert s.no_history_count == 2 and not s.can_clear
    rows = [(ZAT, f"2025-03-01T00:{m:02d}:00Z", 70 + m, "") for m in range(0, 60, 15)]
    rows += [(ZAT, "2025-04-01T00:00:00Z", 68.5, "°F")]
    rows += [
        (ZSP, "2025-03-01T00:00:00+00:00", 72, ""),
        ("h:nobody", "2025-03-01T00:00:00Z", 1, ""),
    ]
    dry = history.load_history(db, _file(hist, rows), store=hist["store"])
    assert dry.ok and not dry.committed and (dry.samples, dry.sources) == (7, 3)
    assert _status(hist).landed == 0  # a dry run sends nothing
    r = _load(hist, rows)
    assert (r.samples, r.first, r.last) == (7, dt.datetime(2025, 3, 1), dt.datetime(2025, 4, 1))
    s = _status(hist)
    assert [(m.month, m.landed, m.state) for m in s.months] == [
        ("2025-03", 5, "waiting"),
        ("2025-04", 1, "waiting"),
    ]
    assert (s.landed, s.sources, s.waiting, s.no_history_count) == (6, 2, 2, 0)
    # a row no point claims is listed and never copied
    assert [(u.source_id, u.samples) for u in s.unclaimed] == [("h:nobody", 1)]
    assert (s.unclaimed_count, s.unclaimed_samples) == (1, 1)
    # nothing is in point data until a person copies
    assert _data(hist, hist["zat"]) == []
    dry = history.copy_history(db, b, store=hist["store"])
    assert dry.ok and not dry.committed and (dry.landed, dry.points) == (6, 2)
    assert _data(hist, hist["zat"]) == []
    r = _copy(hist)
    assert r.ok and r.committed and r.samples == 6, r.problems
    got = _data(hist, hist["zat"])
    assert [(t, v) for t, v, _, _ in got] == [
        (dt.datetime(2025, 3, 1, 0, 0), 70.0),
        (dt.datetime(2025, 3, 1, 0, 15), 85.0),
        (dt.datetime(2025, 3, 1, 0, 30), 100.0),
        (dt.datetime(2025, 3, 1, 0, 45), 115.0),
        (dt.datetime(2025, 4, 1), 68.5),
    ]
    assert {(s_, f) for _, _, s_, f in got} == {("historian", None)}  # marked, and no flags
    assert len(_data(hist, hist["zsp"])) == 1
    assert len(_data(hist, hist["zat"], "device")) == 10  # its own samples are untouched
    s = _status(hist)
    assert [(m.state, m.copied, m.copied_by) for m in s.months] == [
        ("copied", 5, "sam"),
        ("copied", 1, "sam"),
    ]
    assert s.waiting == 0 and s.can_clear


@needs_store
def test_copying_again_adds_only_what_is_missing(hist):
    rows = [(ZAT, "2025-03-01T00:00:00Z", 70, ""), (ZAT, "2025-03-01T00:15:00Z", 71, "")]
    _load(hist, rows)
    _load(hist, rows)  # the same file twice: the store keeps one of each
    # a dry run counts what the copy would add, not only the rows that wait (0.41.0)
    dry = history.copy_history(hist["db"], hist["building"], store=hist["store"])
    assert dry.ok and not dry.committed and dry.would_add == 2
    assert dry.months[0].would_add == 2 and "would add 2 samples" in dry.note
    assert _copy(hist).samples == 2
    # nothing waits, so a plain copy has nothing to do; `again` adds nothing
    r = _copy(hist)
    assert not r.ok and "has been copied" in r.problems[0]
    dry = history.copy_history(hist["db"], hist["building"], again=True, store=hist["store"])
    assert dry.ok and dry.would_add == 0 and "there already" in dry.note
    r = _copy(hist, again=True)
    assert r.ok and r.samples == 0
    assert len(_data(hist, hist["zat"])) == 2
    # more of the month arrives: it waits again, and only the new row is added
    _load(hist, [(ZAT, "2025-03-01T00:30:00Z", 72, "")], name="more.csv")
    assert [m.state for m in _status(hist).months] == ["waiting"]
    # ... and a dry run with `again` says so too: it used to say nothing would be added
    dry = history.copy_history(hist["db"], hist["building"], again=True, store=hist["store"])
    assert dry.would_add == 1 and dry.months[0].would_add == 1
    r = _copy(hist)
    assert r.ok and r.samples == 1
    assert [v for _, v, _, _ in _data(hist, hist["zat"])] == [70.0, 71.0, 72.0]
    assert _status(hist).months[0].copied == 3
    # one month, by name
    _load(hist, [(ZAT, "2025-05-02T00:00:00Z", 60, "")], name="may.csv")
    r = _copy(hist, month="2025-03")  # a month asked for by name is copied, waiting or not
    assert r.ok and r.samples == 0
    assert not _copy(hist, month="2024-01").ok and not _copy(hist, month="March").ok
    r = _copy(hist, month="2025-05")
    assert r.ok and [m.month for m in r.months] == ["2025-05"] and r.samples == 1


@needs_store
def test_history_stops_at_a_points_first_sample_of_its_own(hist):
    before = OWN - dt.timedelta(minutes=1)
    rows = [
        (ZAT, before.isoformat() + "Z", 60, ""),
        (ZAT, OWN.isoformat() + "Z", 61, ""),  # the very time of its first own sample
        (ZAT, (OWN + dt.timedelta(minutes=30)).isoformat() + "Z", 62, ""),  # after it
    ]
    _load(hist, rows)
    assert _copy(hist).samples == 1
    assert [(t, v) for t, v, _, _ in _data(hist, hist["zat"])] == [(before, 60.0)]
    assert len(_data(hist, hist["zat"], "device")) == 10


@needs_store
def test_history_stops_there_on_a_host_that_is_not_kept_in_utc(hist, monkeypatch):
    """0.41.1: the store's client reads a time with no zone as the host's local
    time. Where a point's own samples begin was handed over with no zone, so on
    a host eight hours behind UTC the copy ran eight hours past it."""
    import time

    monkeypatch.setenv("TZ", "America/Los_Angeles")
    time.tzset()
    try:
        before = OWN - dt.timedelta(minutes=1)
        rows = [
            (ZAT, before.isoformat() + "Z", 60, ""),
            (ZAT, (OWN + dt.timedelta(hours=1)).isoformat() + "Z", 62, ""),
            (ZAT, (OWN + dt.timedelta(hours=7, minutes=59)).isoformat() + "Z", 63, ""),
        ]
        _load(hist, rows)
        got = _copy(hist)
        assert got.samples == 1 and got.overlap == 0
        # and the landed samples carry the times the file gave, not shifted ones
        assert [(t, v) for t, v, _, _ in _data(hist, hist["zat"])] == [(before, 60.0)]
    finally:
        monkeypatch.undo()
        time.tzset()


@needs_store
def test_a_copy_takes_out_copied_samples_that_overlap_a_points_own(hist):
    """What a copy by an earlier release left on such a host: copied samples
    after the point's first sample of its own. The next copy of that month
    takes them out; a dry run counts them."""
    before = OWN - dt.timedelta(minutes=1)
    _load(hist, [(ZAT, before.isoformat() + "Z", 60, "")])
    assert _copy(hist).samples == 1
    store = hist["store"]
    late = [OWN + dt.timedelta(minutes=30), OWN + dt.timedelta(hours=7)]
    names = design.POINT_DATA.column_names
    for t in late:
        row = dict.fromkeys(names)
        row.update(point_id=hist["zat"], ts=t, val_num=61.0, source="historian", sent_at=t)
        store.append_rows(design.POINT_DATA, [tuple(row[n] for n in names)])
    assert len(_data(hist, hist["zat"])) == 3
    dry = history.copy_history(hist["db"], hist["building"], again=True, by="sam", store=store)
    assert dry.ok and dry.overlap == 2 and "take out 2 copied samples" in dry.note
    assert len(_data(hist, hist["zat"])) == 3  # a dry run writes nothing
    got = _copy(hist, again=True)
    assert got.ok and got.samples == 0 and got.overlap == 2, got.problems
    assert "2 copied samples" in got.note
    assert [(t, v) for t, v, _, _ in _data(hist, hist["zat"])] == [(before, 60.0)]
    assert len(_data(hist, hist["zat"], "device")) == 10  # its own samples are untouched
    # nothing left to take out: the next copy deletes nothing
    assert _copy(hist, again=True).overlap == 0


@needs_store
def test_a_number_in_another_unit_is_converted_or_left_out(hist):
    _load(
        hist,
        [
            (ZAT, "2025-03-01T00:00:00Z", 20, "°C"),  # the point is °F
            (ZSP, "2025-03-01T00:00:00Z", 5, "kW"),  # not a temperature
        ],
    )
    s = _status(hist)
    assert [x.point for x in s.left_out] == ["Zone Air Temperature Setpoint"]
    assert "kW" in s.left_out[0].why
    r = _copy(hist)
    assert r.ok and r.samples == 1 and r.points == 1
    assert [x.point for x in r.left_out] == ["Zone Air Temperature Setpoint"]
    ((_, v, _, _),) = _data(hist, hist["zat"])
    assert v == pytest.approx(68.0)
    assert _data(hist, hist["zsp"]) == []


@needs_store
def test_a_start_date_and_taking_a_wrong_match_out(hist):
    db, store, zat = hist["db"], hist["store"], hist["zat"]
    _load(
        hist,
        [(ZAT, "2025-01-10T00:00:00Z", 1, ""), (ZAT, "2025-03-01T00:00:00Z", 70, "")],
    )
    since = dt.datetime(2025, 2, 1, tzinfo=dt.UTC)
    assert not history.set_history_start(db, zat, since).committed  # a dry run
    assert history.set_history_start(db, zat, since, by="sam", commit=True).committed
    assert _copy(hist).samples == 1
    assert [t for t, *_ in _data(hist, zat)] == [dt.datetime(2025, 3, 1)]
    # the match was wrong after all: its imported samples come out, its own stay
    dry = history.remove_history(db, zat, store=store)
    assert dry.ok and dry.samples == 1 and not dry.committed
    r = history.remove_history(db, zat, by="sam", commit=True, store=store)
    assert r.ok and r.committed
    assert _data(hist, zat) == [] and len(_data(hist, zat, "device")) == 10
    assert not history.remove_history(db, zat, store=store).ok
    # back to "from its first sample", and copied again while the rows are still there
    assert history.set_history_start(db, zat, None, by="sam", commit=True).committed
    r = _copy(hist, again=True)
    assert r.ok and r.samples == 2


@needs_store
def test_clearing_waits_for_the_copy_and_leaves_what_nobody_claims(hist):
    db, b, store = hist["db"], hist["building"], hist["store"]
    r = history.clear_history(db, b, store=store)
    assert not r.ok and "nothing is in the landing table" in r.problems[0]
    _load(
        hist, [(ZAT, "2025-03-01T00:00:00Z", 70, ""), ("h:nobody", "2025-03-01T00:00:00Z", 1, "")]
    )
    r = history.clear_history(db, b, commit=True, store=store)
    assert not r.ok and "not copied" in r.problems[0]
    assert _copy(hist).ok
    dry = history.clear_history(db, b, store=store)
    assert dry.ok and dry.samples == 1 and not dry.committed
    r = history.clear_history(db, b, by="sam", commit=True, store=store)
    assert r.ok and r.committed
    s = _status(hist)
    assert s.landed == 0 and s.unclaimed_samples == 1  # the unclaimed row is still there
    assert [(m.state, m.landed, m.cleared_at is not None) for m in s.months] == [
        ("copied", 0, True)
    ]
    assert len(_data(hist, hist["zat"])) == 1  # what was copied stays


@needs_store
def test_only_published_points_under_the_id_that_was_published(hist):
    db, b, store = hist["db"], hist["building"], hist["store"]
    _load(hist, [("h:new", "2025-03-01T00:00:00Z", 70, "")])
    # the id is changed in Plenum but not published: the copy does not know it
    assert ops.set_historian_id(db, hist["zat"], "h:new", by="sam", commit=True).ok
    r = history.copy_history(db, b, commit=True, store=store)
    assert not r.ok and "nothing is in the landing table" in r.problems[0]
    assert [u.source_id for u in _status(hist).unclaimed] == ["h:new"]
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).ok
    r = _copy(hist)
    assert r.ok and r.samples == 1


@needs_store
def test_correcting_a_points_adjustment_leaves_imported_history_alone(hist):
    db, b, store, zat = hist["db"], hist["building"], hist["store"], hist["zat"]
    _load(hist, [(ZAT, "2025-03-01T00:00:00Z", 70, "")])
    assert _copy(hist).ok
    # the device turns out to send tenths: its own samples are put right ...
    assert ops.adjust_point(db, zat, divide=10, by="sam", commit=True).ok
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).ok
    r = ops.correct_history(db, zat, by="sam", commit=True, store=store)
    assert r.ok and r.samples == 10, r.problems
    assert {v for _, v, _, _ in _data(hist, zat, "device")} == {7.25}
    # ... and what came from the old system, already in the point's unit, is not
    assert [v for _, v, _, _ in _data(hist, zat)] == [70.0]


def test_a_building_that_is_not_streaming_takes_no_history(bound):  # noqa: F811
    db, store = bound["db"], bound["store"]
    r = history.copy_history(db, bound["building"], store=store)
    assert not r.ok and "start streaming first" in r.problems[0]
    r = history.copy_history(db, "no such building", store=store)
    assert not r.ok


def test_a_file_that_cannot_be_read_says_where(bound, tmp_path):  # noqa: F811
    db = bound["db"]
    bound["tmp"] = tmp_path
    r = history.load_history(db, tmp_path / "missing.csv")
    assert not r.ok and "no file" in r.problems[0]
    r = history.load_history(db, _file(bound, [("a", "x", 1)], head="point,when,v"))
    assert not r.ok and "no ts column" in r.problems[0]
    r = history.load_history(db, _file(bound, [("a", "yesterday", 1, "")]))
    assert not r.ok and "line 2" in r.problems[0]
    r = history.load_history(db, _file(bound, [("a", "2025-03-01T00:00:00Z", "", "")]))
    assert not r.ok and r.skipped == 1 and "no samples" in r.problems[0]
    r = history.load_history(
        db,
        _file(
            bound,
            [
                ("a", "2025-03-01T00:00:00-08:00", "true", ""),
                ("a", "2025-03-01 09:00:00", "Occupied", ""),
            ],
        ),
    )
    assert r.ok and (r.samples, r.sources) == (2, 1)
    assert (r.first, r.last) == (dt.datetime(2025, 3, 1, 8), dt.datetime(2025, 3, 1, 9))


def test_the_landing_table_can_be_written_without_naming_every_column():
    from plenum.publish.clickhouse import create_sql

    sql = create_sql("plenum", design.HISTORY_LANDING)
    assert "`loaded_at` DateTime64(3, 'UTC') DEFAULT now64(3)" in sql
    assert "`unit` LowCardinality(Nullable(String))" in sql
    assert "ReplacingMergeTree(`loaded_at`)" in sql and "ORDER BY (`source_id`, `ts`)" in sql
    assert design.HISTORY_LANDING not in design.TABLES  # no publish reloads it


@needs_store
def test_the_screens_the_tools_and_the_shell_do_the_same(hist, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    b, store = hist["building"], hist["store"]
    monkeypatch.setattr(history.core, "open_store", lambda conn, actor=None: store)
    monkeypatch.setattr(store, "close", lambda: None)
    rows = [(ZAT, "2025-03-01T00:00:00Z", 70, ""), (ZSP, "2025-03-01T00:00:00Z", 72, "")]
    path = str(_file(hist, rows))
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        got = viewer.get("/api/history", params={"building": b}).json()
        assert (got["points"], got["with_id"], got["landed"]) == (2, 2, 0)
        assert "source_id" in viewer.get("/api/history/template").json()["columns"]
        # sending, copying and clearing are an operator's
        assert viewer.post("/api/history/load", json={"file": path}).status_code == 403
        assert viewer.post(f"/api/history/{b}/copy", json={}).status_code == 403
        assert viewer.post(f"/api/history/{b}/clear", json={}).status_code == 403
    with signed_in(build_app(TEST_URL), "operator") as operator:
        dry = operator.post("/api/history/load", json={"file": path}).json()
        assert dry["samples"] == 2 and not dry["committed"]
        sent = operator.post("/api/history/load", json={"file": path, "commit": True}).json()
        assert sent["committed"]
        got = operator.get("/api/history", params={"building": b}).json()
        assert [(m["month"], m["state"]) for m in got["months"]] == [("2025-03", "waiting")]
        dry = operator.post(f"/api/history/{b}/copy", json={}).json()
        assert dry["landed"] == 2 and not dry["committed"]
        done = operator.post(f"/api/history/{b}/copy", json={"commit": True}).json()
        assert done["committed"] and done["samples"] == 2
        assert done["months"][0]["copied_by"] is None and done["months"][0]["state"] == "copied"
        got = operator.get("/api/history", params={"building": b}).json()
        assert got["months"][0]["copied_by"] == "test-operator" and got["can_clear"]

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["history_status"].annotations.read_only_hint is True
            for name in (
                "load_history",
                "copy_history",
                "clear_history",
                "set_history_start",
                "remove_history",
            ):
                assert "commit" in listed[name].input_schema["properties"]
            r = await c.call_tool("history_status", {"building": b})
            assert r.structured_content["months"][0]["copied"] == 2
            r = await c.call_tool("remove_history", {"point": hist["zsp"]})
            assert r.structured_content["samples"] == 1 and not r.structured_content["committed"]
            r = await c.call_tool("clear_history", {"building": b})
            assert r.structured_content["samples"] == 2 and not r.structured_content["committed"]

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["history", "status", b]) == 0
    out = capsys.readouterr().out
    assert "2 of 2 published points carry a historian id" in out
    assert "2025-03  copied" in out and "2 samples copied" in out
    assert cli.main(["history", "copy", b]) == 1  # nothing waits
    assert "has been copied" in capsys.readouterr().err
    assert cli.main(["history", "clear", b, "--commit"]) == 0
    assert "2 landing rows [committed]" in capsys.readouterr().out
    assert cli.main(["history", "template"]) == 0
    assert capsys.readouterr().out.startswith("source_id,ts,value,unit")
