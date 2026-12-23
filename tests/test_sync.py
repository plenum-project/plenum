"""0.30.0: sync sources. A system that holds samples with their own times
sends Plenum its point list, a person binds points, and it sends what is
newer than Plenum has. The building is test_points' world."""

import datetime as dt

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import stream, sync
from plenum.ops.credentials import Denied
from tests.test_point_data import _clear
from tests.test_points import BRICK_POINTS, ZAT, ZSP, world  # noqa: F401  (fixture)
from tests.test_publish import FakeStore

assert BRICK_POINTS


def _now():
    return dt.datetime.now(dt.UTC).replace(microsecond=0)


def _z(ts):
    return ts.astimezone(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


LIST = [
    {"id": "p:1", "name": "Main kW", "group": "North Site", "kind": "number", "unit": "kW"},
    {"id": "p:2", "name": "Main kWh", "group": "North Site", "kind": "number", "unit": "kWh"},
    {"id": "p:3", "name": "Gate open", "group": "South Site", "kind": "bool"},
]


@pytest.fixture
def source(world):  # noqa: F811
    """The world, and a sync source `hist` that has sent three points in two groups."""
    db = world["db"]
    _clear(db)
    r = sync.add_sync_source(db, "hist", "Old historian", by="sam", commit=True)
    assert r.ok and r.committed and r.token.startswith("pln_"), r.problems
    world["token"] = r.token
    got = sync.receive_points(db, r.token, {"sender": "test 1.0", "points": LIST})
    assert (got["added"], got["changed"], got["missing"], got["complete"]) == (3, 0, 0, True)
    yield world
    db.rollback()
    _clear(db)


def _bind(w, connection="North Site", name="Main kW", cls=ZAT):
    cp = {p.name: p.id for p in ops.learned_points(w["db"], connection).points}
    r = ops.bind_points(
        w["db"], w["vav"], [{"point": cp[name], "brick_class": cls}], by="sam", commit=True
    )
    assert r.committed, r.problems
    return r.points[0].id


def _samples_of(db, point):
    with db.cursor() as cur:
        cur.execute(
            "select ts, value_num, value_bool, in_alarm from sample "
            "where point_id = %s order by ts",
            (point,),
        )
        rows = cur.fetchall()
    db.rollback()
    return rows


def test_adding_a_source_is_a_dry_run_until_it_is_meant(world):  # noqa: F811
    db = world["db"]
    r = sync.add_sync_source(db, "hist", "Old historian")
    assert r.ok and not r.committed and r.token == ""
    assert sync.sync_sources(db).sources == []
    assert not sync.add_sync_source(db, "Not A Code", commit=True).ok
    assert sync.add_sync_source(db, "hist", commit=True).committed
    again = sync.add_sync_source(db, "hist", commit=True)
    assert not again.ok and "already exists" in again.problems[0]


def test_its_points_are_held_like_a_devices_learned_points(source):
    db = source["db"]
    groups = {c.label: c for c in ops.connections(db).connections if c.kind == "sync"}
    assert sorted(groups) == ["North Site", "South Site"]
    north = groups["North Site"]
    assert (north.node, north.device_path, north.learned_points) == ("hist", "hist/North_Site", 2)
    assert north.status == "ok" and "test 1.0" in north.status_detail
    points = {p.name: p for p in ops.learned_points(db, "North Site").points}
    assert points["Main kW"].unit == "kW" and points["Main kW"].kind == "number"
    # it is not a node that reads devices, and no device can be added to it
    assert [n.code for n in ops.nodes(db).nodes] == ["test"] or "hist" not in [
        n.code for n in ops.nodes(db).nodes
    ]
    bad = ops.add_connection(db, "hist", "bacnet", "X", "bacnet://10.0.0.9/9", "a/b", commit=True)
    assert not bad.ok and "sync source" in bad.problems[0]
    (s,) = sync.sync_sources(db).sources
    assert (s.code, s.groups, s.points, s.bound_points, s.status) == ("hist", 2, 3, 0, "ok")
    assert s.sender == "test 1.0" and s.token and len(s.token) == 12


def test_a_list_sent_again_changes_only_what_changed(source):
    db, token = source["db"], source["token"]
    with db.cursor() as cur:
        cur.execute("select count(*) from activity")
        before = cur.fetchone()[0]
    db.rollback()
    same = sync.receive_points(db, token, {"points": LIST})
    assert (same["added"], same["changed"], same["missing"]) == (0, 0, 0)
    with db.cursor() as cur:
        cur.execute("select count(*) from activity")
        assert cur.fetchone()[0] == before  # nothing written, nothing on Activity
    db.rollback()
    # one renamed, one gone, in two parts of one run
    part = [dict(LIST[0], name="Main demand")]
    a = sync.receive_points(db, token, {"run": "r2", "last": False, "points": part})
    assert (a["changed"], a["missing"], a["complete"]) == (1, 0, False)
    b = sync.receive_points(db, token, {"run": "r2", "last": True, "points": [LIST[2]]})
    assert (b["added"], b["changed"], b["missing"], b["complete"]) == (0, 0, 1, True)
    points = {p.name: p for p in ops.learned_points(db, "North Site").points}
    assert points["Main kWh"].missing and not points["Main demand"].missing
    # and it comes back when the source lists it again
    c = sync.receive_points(db, token, {"points": LIST})
    assert (c["changed"], c["missing"]) == (2, 0)


def test_only_a_bound_point_takes_samples(source):
    db, token = source["db"], source["token"]
    now = _now()
    body = {
        "points": [
            {
                "group": "North Site",
                "id": "p:1",
                "samples": [[_z(now - dt.timedelta(minutes=30)), 41.5]],
            }
        ]
    }
    got = sync.receive_samples(db, token, body)
    assert (got["accepted"], got["unbound"]) == (0, 1)
    assert sync.wanted(db, token)["points"] == []
    point = _bind(source)
    (want,) = sync.wanted(db, token)["points"]
    assert want == {
        "group": "North Site",
        "id": "p:1",
        "kind": "number",
        "unit": "kW",
        "received_through": None,
    }
    assert sync.receive_samples(db, token, body)["accepted"] == 1
    ((ts, num, _flag, alarm),) = _samples_of(db, point)
    assert (ts, num, alarm) == (now - dt.timedelta(minutes=30), 41.5, None)  # no status flags


def test_the_marks_are_plenums_and_a_repeat_adds_nothing(source):
    db, token = source["db"], source["token"]
    point = _bind(source)
    now = _now()
    t = [now - dt.timedelta(minutes=m) for m in (45, 30, 15)]
    first = {
        "points": [
            {"group": "North Site", "id": "p:1", "samples": [[_z(t[0]), 1], [_z(t[1]), 2.5]]}
        ]
    }
    assert sync.receive_samples(db, token, first)["accepted"] == 2
    (want,) = sync.wanted(db, token)["points"]
    assert want["received_through"] == t[1].strftime("%Y-%m-%dT%H:%M:%S.000Z")
    # the same again, a correction of one, and a newer one as milliseconds
    again = {
        "points": [
            {
                "group": "North Site",
                "id": "p:1",
                "samples": [[_z(t[0]), 1], [_z(t[1]), 3.0], [int(t[2].timestamp() * 1000), 4]],
            }
        ]
    }
    assert sync.receive_samples(db, token, again)["accepted"] == 3
    assert [(ts, v) for ts, v, _b, _a in _samples_of(db, point)] == [
        (t[0], 1.0),
        (t[1], 3.0),
        (t[2], 4.0),
    ]
    (want,) = sync.wanted(db, token)["points"]
    assert want["received_through"] == t[2].strftime("%Y-%m-%dT%H:%M:%S.000Z")
    (s,) = sync.sync_sources(db).sources
    assert (s.samples, s.refused, s.bound_points) == (5, 0, 1)


def test_a_source_that_only_asks_or_sends_is_seen(source):
    """Asking what is wanted and sending samples both count as hearing from the
    source: its status must not go quiet while it is syncing (0.30.0 lost this)."""
    db, token = source["db"], source["token"]

    def seen():
        return sync.sync_sources(db).sources[0].seen_at

    with db.cursor() as cur:
        cur.execute("update sync_contact set seen_at = now() - interval '2 hours'")
    db.commit()
    before = seen()
    sync.wanted(db, token)
    after_wanted = seen()
    assert after_wanted > before
    with db.cursor() as cur:
        cur.execute("update sync_contact set seen_at = now() - interval '2 hours'")
    db.commit()
    sync.receive_samples(db, token, {"points": []})
    assert seen() > before
    assert sync.sync_sources(db).sources[0].status == "ok"


def test_a_source_opens_as_a_tree_of_sites_equipment_and_points(source):
    db, token = source["db"], source["token"]
    sync.receive_points(
        db,
        token,
        {
            "points": [
                {"id": "p:1", "name": "Main kW", "group": "North Site", "unit": "kW",
                 "attributes": {"equip": "Main Meter"}},
                {"id": "p:2", "name": "Main kWh", "group": "North Site", "unit": "kWh",
                 "attributes": {"equip": "Main Meter"}},
                {"id": "p:4", "name": "Supply temp", "group": "North Site",
                 "attributes": {"equip": "AHU-1"}},
                {"id": "p:5", "name": "Outside temp", "group": "North Site"},
                {"id": "p:3", "name": "Gate open", "group": "South Site", "kind": "bool"},
            ]
        },
    )  # fmt: skip
    _bind(source)  # Main kW

    top = sync.sync_tree(db, "hist")
    assert top.level == "sites"
    sites = {s["name"]: s for s in top.sites}
    assert (sites["North Site"]["points"], sites["North Site"]["bound"]) == (4, 1)
    assert sites["North Site"]["equips"] == 3  # Main Meter, AHU-1, and none
    assert sites["South Site"]["points"] == 1

    north = sites["North Site"]["id"]
    equips = {e["name"]: e for e in sync.sync_tree(db, "hist", site=north).equips}
    assert set(equips) == {"Main Meter", "AHU-1", ""}
    assert (equips["Main Meter"]["points"], equips["Main Meter"]["bound"]) == (2, 1)

    pts = sync.sync_tree(db, "hist", site=north, equip="Main Meter").points
    assert [p.name for p in pts] == ["Main kW", "Main kWh"]
    assert [bool(p.bound_to) for p in pts] == [True, False]
    # the ids are the ones bind_points takes
    assert {p.id for p in pts} <= {p.id for p in ops.learned_points(db, "North Site").points}

    # find narrows every level; unbound leaves out what is in the model
    found = sync.sync_tree(db, "hist", find="kw")
    assert [(s["name"], s["points"]) for s in found.sites] == [("North Site", 2)]
    left = sync.sync_tree(db, "hist", site=north, equip="Main Meter", unbound=True).points
    assert [p.name for p in left] == ["Main kWh"]
    assert sync.sync_tree(db, "hist", find="100%").sites == []

    with pytest.raises(LookupError):
        sync.sync_tree(db, "hist", site="00000000-0000-0000-0000-000000000000")


def test_a_sources_bound_points_are_listed_with_where_they_are(source):
    db, token = source["db"], source["token"]
    assert sync.sync_points(db, "hist").points == []
    pid = _bind(source)
    sync.receive_samples(
        db,
        token,
        {"points": [{"group": "North Site", "id": "p:1", "samples": [[_z(_now()), 4.5]]}]},
    )
    (p,) = sync.sync_points(db, "hist").points
    assert (p.id, p.source_name, p.site, p.equip) == (pid, "Main kW", "North Site", "")
    assert p.on and p.samples == 1 and p.received_through is not None
    assert p.received_through.tzinfo is not None


def test_what_is_not_taken_is_counted_by_reason(source):
    db, token = source["db"], source["token"]
    point = _bind(source)
    gate = _bind(source, "South Site", "Gate open", ZSP)
    now = _now()
    keep_days = stream.sample_days(db)
    body = {
        "points": [
            {
                "group": "North Site",
                "id": "p:1",
                "samples": [
                    [_z(now - dt.timedelta(days=keep_days + 2)), 1],  # older than Plenum keeps
                    [_z(now + dt.timedelta(hours=2)), 2],  # a wrong clock
                    ["2026-12-09T10:00:00", 3],  # no zone: not guessed at
                    [_z(now - dt.timedelta(minutes=5)), None],
                    [_z(now - dt.timedelta(minutes=5)), float("nan")],
                    [_z(now - dt.timedelta(hours=30)), 9.25],  # a day with no partition yet
                ],
            },
            {"group": "North Site", "id": "nobody", "samples": [[_z(now), 1], [_z(now), 2]]},
            {
                "group": "South Site",
                "id": "p:3",
                "samples": [[_z(now - dt.timedelta(hours=1)), True]],
            },
            {"group": "South Site", "id": "p:3"},
        ]
    }
    got = sync.receive_samples(db, token, body)
    assert got == {
        "source": "hist",
        "accepted": 2,
        "unbound": 2,
        "too_old": 1,
        "too_new": 1,
        "invalid": 4,
        "keep_from": got["keep_from"],
    }
    assert [v for _t, v, _b, _a in _samples_of(db, point)] == [9.25]
    assert [b for _t, _v, b, _a in _samples_of(db, gate)] == [True]
    (s,) = sync.sync_sources(db).sources
    assert s.refused == 8 and "older than Plenum keeps" in s.last_refusal
    # the day in the past has its own partition, so it is dropped with its day
    with db.cursor() as cur:
        cur.execute("select count(*) from volttron.data_default")
        assert cur.fetchone()[0] == 0
    db.rollback()


def test_a_token_that_is_not_a_sync_sources_is_refused(source):
    db = source["db"]
    for call in (
        lambda t: sync.wanted(db, t),
        lambda t: sync.receive_points(db, t, {"points": []}),
        lambda t: sync.receive_samples(db, t, {"points": []}),
    ):
        with pytest.raises(Denied):
            call("pln_not-a-token")
    # a node that reads devices cannot send samples with its token
    from plenum.ops import credentials

    node = next(n.code for n in ops.nodes(db).nodes)
    node_token = credentials.issue_token(db, node, actor="sam").token
    with pytest.raises(Denied):
        sync.receive_samples(db, node_token, {"points": []})
    # a renewed token ends the old one
    old = source["token"]
    new = sync.renew_sync_token(db, "hist", by="sam", commit=True)
    assert new.committed and new.revoked == 1 and new.token != old
    with pytest.raises(Denied):
        sync.wanted(db, old)
    assert sync.wanted(db, new.token)["source"] == "hist"
    # and a body that is not the shape is said to be
    with pytest.raises(ValueError, match="points"):
        sync.receive_samples(db, new.token, {"samples": []})
    with pytest.raises(ValueError, match="at most"):
        sync.receive_points(db, new.token, {"points": [{}] * (sync.MAX_POINTS + 1)})


def test_a_group_switched_off_takes_nothing(source):
    db, token = source["db"], source["token"]
    _bind(source)
    assert ops.set_connection(db, "North Site", enabled=False, commit=True).ok
    assert sync.wanted(db, token)["points"] == []
    body = {"points": [{"group": "North Site", "id": "p:1", "samples": [[_z(_now()), 1]]}]}
    assert sync.receive_samples(db, token, body)["unbound"] == 1
    north = next(c for c in ops.connections(db).connections if c.label == "North Site")
    assert north.status == "disabled"


def test_a_group_is_known_by_the_senders_name_for_it(source):
    db, token = source["db"], source["token"]
    _bind(source)
    # a person renames the group, and a point arrives with no group at all
    assert ops.set_connection(db, "North Site", label="North campus", commit=True).ok
    got = sync.receive_points(db, token, {"points": [*LIST, {"id": "p:9", "name": "Loose"}]})
    assert (got["added"], got["changed"], got["missing"]) == (1, 0, 0)
    groups = sorted(c.label for c in ops.connections(db).connections if c.kind == "sync")
    assert groups == ["North campus", "Old historian", "South Site"]
    (want,) = sync.wanted(db, token)["points"]
    assert (want["group"], want["id"]) == ("North Site", "p:1")
    body = {"points": [{"group": "North Site", "id": "p:1", "samples": [[_z(_now()), 1]]}]}
    assert sync.receive_samples(db, token, body)["accepted"] == 1
    cp = {p.name: p.id for p in ops.learned_points(db, "Old historian").points}
    r = ops.bind_points(
        db, source["vav"], [{"point": cp["Loose"], "brick_class": ZSP}], by="sam", commit=True
    )
    assert r.committed, r.problems
    assert ("", "p:9") in {(p["group"], p["id"]) for p in sync.wanted(db, token)["points"]}
    body = {"points": [{"id": "p:9", "samples": [[_z(_now()), 2]]}]}
    assert sync.receive_samples(db, token, body)["accepted"] == 1


def test_a_synced_point_is_published_and_streamed_as_one(source):
    db, token = source["db"], source["token"]
    point = _bind(source)
    store = FakeStore()
    for area in ("spatial", "mechanical"):
        assert pub.publish(db, area, source["building"], by="sam", commit=True, store=store).ok
    now = _now()
    t = [now - dt.timedelta(hours=h) for h in (26, 25, 2)]
    body = {
        "points": [
            {"group": "North Site", "id": "p:1", "samples": [[_z(x), i] for i, x in enumerate(t)]}
        ]
    }
    assert sync.receive_samples(db, token, body)["accepted"] == 3
    r = stream.start_streaming(db, source["building"], by="sam", commit=True, store=store)
    assert r.ok and r.committed, r.problems
    row = next(p for p in store.tables["point"] if p["point_id"] == point)
    # the source's times, at the source's own spacing: no interval is promised
    assert (row["origin"], row["sample_interval_s"]) == ("sync", None)
    assert stream.stream(db, store=store, now=now).rows == 3
    sent = [r for r in store.rows("point_data") if str(r["point_id"]) == point]
    assert [(r["ts"], r["val_num"]) for r in sent] == [(x, float(i)) for i, x in enumerate(t)]
    assert {r["source"] for r in sent} == {"sync"}
    # a sample that arrives late, but newer than the point's last, is sent too
    late = now - dt.timedelta(hours=1)
    more = {"points": [{"group": "North Site", "id": "p:1", "samples": [[_z(late), 7]]}]}
    assert sync.receive_samples(db, token, more)["accepted"] == 1
    assert stream.stream(db, store=store, now=now + dt.timedelta(minutes=5)).ok
    sent = [r for r in store.rows("point_data") if str(r["point_id"]) == point]
    assert sent[-1]["ts"] == late and len(sent) == 4


def _historian_id(db, point):
    with db.cursor() as cur:
        cur.execute(
            "select external_id from identifier "
            "where entity_id = %s and source_system = 'historian'",
            (point,),
        )
        row = cur.fetchone()
    db.rollback()
    return row[0] if row else None


def test_a_bound_point_claims_the_sources_history_of_it(source):
    """0.30.7: the source keeps the point's past under the id it listed it
    with, so binding makes that id the point's historian id, which is what
    history import matches a landing row by. Nobody types it."""
    db = source["db"]
    point = _bind(source)
    assert _historian_id(db, point) == "p:1"
    # the point's panel shows it, and does not call a source's point "not sampling" (0.30.8)
    shown = ops.tree(db, point, 0).roots[0].point
    assert shown["historian_id"] == "p:1" and shown["sampling"] == "synced"
    # and names the sync source it comes from
    assert shown["synced"] is True and shown["data_source"]
    # it is published with the point, which is where the copy reads it
    store = FakeStore()
    for area in ("spatial", "mechanical"):
        assert pub.publish(db, area, source["building"], by="sam", commit=True, store=store).ok
    r = stream.start_streaming(db, source["building"], by="sam", commit=True, store=store)
    assert r.ok and r.committed, r.problems
    row = next(p for p in store.tables["point"] if p["point_id"] == point)
    assert row["historian_id"] == "p:1"
    # an id a person already gave something else is theirs: the point goes without
    assert ops.set_historian_id(db, source["vav"], "p:2", by="sam", commit=True).committed
    other = _bind(source, name="Main kWh", cls=ZSP)
    assert _historian_id(db, other) is None
    # and a person can still say otherwise on the point itself
    assert ops.set_historian_id(db, point, "elsewhere:9", by="sam", commit=True).committed
    assert _historian_id(db, point) == "elsewhere:9"


def test_points_bound_before_0_30_7_are_given_theirs(source):
    """Migration 0072 does for the points already bound what binding now does."""
    from importlib import resources

    db = source["db"]
    point = _bind(source)
    mine = _bind(source, name="Main kWh", cls=ZSP)
    with db.cursor() as cur:
        cur.execute("delete from identifier where source_system = 'historian'")
    db.commit()
    assert ops.set_historian_id(db, mine, "typed:1", by="sam", commit=True).committed
    sql = resources.files("plenum.db.migrations").joinpath("0072_sync_historian_id.sql").read_text()
    with db.cursor() as cur:
        cur.execute(sql)
    db.commit()
    assert _historian_id(db, point) == "p:1"
    assert _historian_id(db, mine) == "typed:1"  # a person's own is left


def test_the_screens_the_tools_and_the_shell_do_the_same(source, capsys, monkeypatch):
    import anyio
    from mcp import Client

    from plenum import cli
    from plenum.mcp_server import build_server
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    db, token = source["db"], source["token"]
    _bind(source)
    with signed_in(build_app(TEST_URL), "viewer") as viewer:
        (got,) = viewer.get("/api/sync-sources").json()["sources"]
        assert (got["code"], got["points"], got["bound_points"]) == ("hist", 3, 1)
        assert "token" in got and len(got["token"]) == 12  # its first characters only
    # adding a source and renewing a token let a system outside write samples: an admin's
    with signed_in(build_app(TEST_URL), "operator") as operator:
        assert operator.post("/api/sync-sources", json={"code": "feed"}).status_code == 403
        assert operator.post("/api/sync-sources/hist/token", json={}).status_code == 403
        assert operator.post("/api/sync-sources/hist", json={"scope": "x"}).status_code == 403
        assert operator.post("/api/sync-sources/hist/learn", json={}).status_code == 403
    with signed_in(build_app(TEST_URL), "admin") as admin:
        dry = admin.post("/api/sync-sources", json={"code": "feed", "label": "A feed"}).json()
        assert not dry["committed"] and dry["token"] == ""
        made = admin.post("/api/sync-sources", json={"code": "feed", "commit": True}).json()
        assert made["committed"] and made["token"].startswith("pln_")
        # the sender's three calls need no session, only its token
        admin.cookies.clear()
        sender = {"Authorization": f"Bearer {token}"}
        assert admin.get("/api/sync/wanted").status_code == 403
        assert admin.get("/api/sync-sources").status_code == 401
        want = admin.get("/api/sync/wanted", headers=sender).json()
        assert [p["id"] for p in want["points"]] == ["p:1"] and want["interval_s"] == 900
        body = {"points": [{"group": "North Site", "id": "p:1", "samples": [[_z(_now()), 5]]}]}
        assert admin.post("/api/sync/samples", json=body, headers=sender).json()["accepted"] == 1
        assert admin.post("/api/sync/samples", json=body).status_code == 403
        listed = admin.post("/api/sync/points", json={"points": LIST}, headers=sender).json()
        assert (listed["added"], listed["changed"]) == (0, 0)
        bad = admin.post("/api/sync/samples", json={"nope": 1}, headers=sender)
        assert bad.status_code == 400 and "points" in bad.json()["detail"]
        # a source for one project: the sender says where it runs in a header
        admin2 = signed_in(build_app(TEST_URL), "admin")
        with admin2 as a2:
            assert not a2.post("/api/sync-sources/hist/learn", json={}).json()["committed"]
            assert a2.post("/api/sync-sources/hist/learn", json={"commit": True}).json()[
                "committed"
            ]
            set_ = a2.post(
                "/api/sync-sources/hist", json={"scope": "campus", "commit": True}
            ).json()
            assert set_["committed"] and set_["scope"] == "campus"
        wrong = admin.get("/api/sync/wanted", headers={**sender, "X-Plenum-Sync-Scope": "demo"})
        assert wrong.status_code == 409 and "campus" in wrong.json()["detail"]
        assert admin.post("/api/sync/samples", json=body, headers=sender).status_code == 409
        right = admin.get("/api/sync/wanted", headers={**sender, "X-Plenum-Sync-Scope": "campus"})
        assert right.json()["scope"] == "campus" and right.json()["send_points"] is True
        other = {"Authorization": f"Bearer {made['token']}"}  # another source's token
        assert admin.post("/api/sync/samples", json=body, headers=other).json()["unbound"] == 1

    async def tools():
        async with Client(build_server(TEST_URL)) as c:
            listed = {t.name: t for t in (await c.list_tools()).tools}
            assert listed["sync_sources"].annotations.read_only_hint is True
            for name in (
                "add_sync_source",
                "renew_sync_token",
                "set_sync_source",
                "learn_sync_source",
            ):
                assert listed[name].annotations.read_only_hint is False
            got = (await c.call_tool("sync_sources", {})).structured_content
            assert sorted(s["code"] for s in got["sources"]) == ["feed", "hist"]
            dry = (await c.call_tool("add_sync_source", {"code": "third"})).structured_content
            assert not dry["committed"] and dry["token"] == ""

    anyio.run(tools)
    monkeypatch.setenv("PLENUM_DATABASE_URL", TEST_URL)
    assert cli.main(["sync", "list"]) == 0
    out = capsys.readouterr().out
    assert "hist  Old historian: ok" in out and "1 bound" in out and "1 samples taken" in out
    assert cli.main(["sync", "add", "fourth"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["sync", "token", "feed", "--commit"]) == 0
    assert "pln_" in capsys.readouterr().out
    assert cli.main(["sync", "add", "hist", "--commit"]) == 1
    assert cli.main(["sync", "learn", "feed"]) == 0
    assert "dry run" in capsys.readouterr().out
    assert cli.main(["sync", "set", "feed", "--project", "lab", "--commit"]) == 0
    assert "'lab'" in capsys.readouterr().out
    assert cli.main(["sync", "list"]) == 0
    assert "project: lab" in capsys.readouterr().out
    assert cli.main(["sync", "set", "nope", "--project", "lab", "--commit"]) == 1
    assert [s.code for s in sync.sync_sources(db).sources] == ["feed", "hist"]


def test_a_source_for_one_project_refuses_a_sender_in_another(source):
    """0.30.2: a source system may hold several projects and one sender can run
    in each. A sync source said to be for one takes only that one's sender."""
    db, token = source["db"], source["token"]
    # no project set: any sender, as before
    assert sync.wanted(db, token, scope="other")["scope"] is None
    dry = sync.set_sync_source(db, "hist", " campus ", by="sam")
    assert dry.ok and not dry.committed and dry.scope == "campus"
    assert sync.sync_sources(db).sources[0].scope is None
    assert sync.set_sync_source(db, "hist", "campus", by="sam", commit=True).committed
    assert sync.sync_sources(db).sources[0].scope == "campus"
    assert sync.wanted(db, token, scope="campus")["scope"] == "campus"
    point = _bind(source)
    body = {"points": [{"group": "North Site", "id": "p:1", "samples": [[_z(_now()), 5]]}]}
    for said in ("demo", "Campus", None):  # another, another case, and not said
        with pytest.raises(sync.WrongScope, match="campus"):
            sync.wanted(db, token, scope=said)
        with pytest.raises(sync.WrongScope):
            sync.receive_points(
                db, token, {"points": LIST + [{"id": "p:9", "name": "x"}]}, scope=said
            )
        with pytest.raises(sync.WrongScope):
            sync.receive_samples(db, token, body, scope=said)
    s = sync.sync_sources(db).sources[0]
    assert s.points == 3 and s.samples == 0 and _samples_of(db, point) == []
    assert "campus" in s.last_refusal  # a person sees what was refused, and why
    assert sync.receive_samples(db, token, body, scope="campus")["accepted"] == 1
    # cleared: any sender again
    assert sync.set_sync_source(db, "hist", "", commit=True).scope is None
    assert sync.wanted(db, token)["scope"] is None
    assert not sync.set_sync_source(db, "nope", "x", commit=True).ok


def test_learn_asks_the_sender_for_its_list_at_its_next_call(source):
    """0.30.2: Plenum does not reach into a source. Learn leaves an ask the
    sender is told of, which a whole list answers."""
    db, token = source["db"], source["token"]
    s = sync.sync_sources(db).sources[0]
    assert s.points_asked_at is None and s.points_at is not None and s.listed == 3
    assert sync.wanted(db, token)["send_points"] is False
    assert not sync.ask_points(db, "hist", by="sam").committed
    assert sync.wanted(db, token)["send_points"] is False
    with db.cursor() as cur:  # the list the fixture sent ended a while ago
        cur.execute("update sync_contact set points_at = now() - interval '1 hour'")
    db.commit()
    learned = sync.sync_sources(db).sources[0].points_at
    assert sync.ask_points(db, "hist", by="sam", commit=True).committed
    assert sync.sync_sources(db).sources[0].points_asked_at is not None
    assert sync.wanted(db, token)["send_points"] is True
    # a part of a list does not answer it; the last part does
    sync.receive_points(db, token, {"run": "r1", "last": False, "points": LIST[:1]})
    assert sync.wanted(db, token)["send_points"] is True
    sync.receive_points(
        db,
        token,
        {
            "run": "r1",
            "last": True,
            "points": LIST[1:] + [{"id": "p:4", "name": "New meter", "group": "North Site"}],
        },
    )
    s = sync.sync_sources(db).sources[0]
    assert s.points_asked_at is None and s.points_at > learned and s.listed == 4
    assert sync.wanted(db, token)["send_points"] is False
    assert not sync.ask_points(db, "nope", commit=True).ok


def test_a_sender_may_say_where_a_group_is_level_by_level(world):  # noqa: F811
    """0.34.2: `group_path` on a listed point is its group's place at the
    source, outermost first. The tree gives it back; a group that says none
    is one level, its own name; a later list may correct it."""
    db = world["db"]
    assert sync.add_sync_source(db, "levels", "Levels", commit=True).ok
    with db.cursor() as cur:
        cur.execute("select id::text from acquisition_node where code = 'levels'")
        nid = cur.fetchone()[0]
        sync.take_points(
            cur,
            nid,
            "levels",
            [
                {
                    "id": "a",
                    "group": "Campus / East / Floor 1",
                    "group_path": ["Campus", "East", "Floor 1"],
                },
                {"id": "b", "group": "Plain"},
                {"id": "c", "group": "Odd", "group_path": ["x"] * 9},
            ],
            "run1",
            True,
            True,
        )
    db.commit()
    paths = {s["name"]: s["path"] for s in sync.sync_tree(db, "levels").sites}
    assert paths == {
        "Campus / East / Floor 1": ["Campus", "East", "Floor 1"],
        "Plain": ["Plain"],
        "Odd": ["Odd"],  # too deep to be a place: left as its name
    }
    with db.cursor() as cur:
        moved = {"id": "a", "group": "Campus / East / Floor 1"}
        moved["group_path"] = ["Campus", "East Wing", "Floor 1"]
        sync.take_points(cur, nid, "levels", [moved], "run2", True, True)
    db.commit()
    paths = {s["name"]: s["path"] for s in sync.sync_tree(db, "levels").sites}
    assert paths["Campus / East / Floor 1"] == ["Campus", "East Wing", "Floor 1"]


def test_a_sender_may_say_where_an_equipment_is_inside_its_group(world):  # noqa: F811
    """0.40.1: `equip_path` on a listed point is where its equipment is inside
    the group, outermost first. The tree gives it with each equipment; two of
    one name at two places are two entries, each with its own points; a
    sender cannot set it as a plain attribute, and one too deep is dropped."""
    db = world["db"]
    assert sync.add_sync_source(db, "inside", "Inside", commit=True).ok

    def point(i, equip, path=None, **more):
        p = {"id": i, "name": i, "group": "East", "attributes": {"equip": equip}, **more}
        if path is not None:
            p["equip_path"] = path
        return p

    with db.cursor() as cur:
        cur.execute("select id::text from acquisition_node where code = 'inside'")
        nid = cur.fetchone()[0]
        sync.take_points(
            cur,
            nid,
            "inside",
            [
                point("a", "VAV-1", ["Floor 1", "Room 101"]),
                point("b", "VAV-1", ["Floor 2", "Room 201"]),
                point("c", "Fan", ["Floor 1", "AHU-1"]),
                point("d", "AHU-1", ["Floor 1"]),
                point("e", "Meter"),
                point("f", "Deep", ["x"] * 9),
                {"id": "g", "group": "East", "attributes": {"equip": "Sly", "equip_path": ["no"]}},
            ],
            "run1",
            True,
            True,
        )
    db.commit()
    site = sync.sync_tree(db, "inside").sites[0]["id"]
    equips = sync.sync_tree(db, "inside", site).equips
    assert sorted((e["path"], e["name"]) for e in equips) == [
        ([], "Deep"),
        ([], "Meter"),
        ([], "Sly"),
        (["Floor 1"], "AHU-1"),
        (["Floor 1", "AHU-1"], "Fan"),
        (["Floor 1", "Room 101"], "VAV-1"),
        (["Floor 2", "Room 201"], "VAV-1"),
    ]

    def ids(**kw):
        return [p.external_id for p in sync.sync_tree(db, "inside", site, **kw).points]

    assert ids(equip="VAV-1", place=["Floor 1", "Room 101"]) == ["a"]
    assert ids(equip="VAV-1", place=["Floor 2", "Room 201"]) == ["b"]
    assert ids(equip="VAV-1") == ["a", "b"]  # with no place said: all of that name
    assert ids(equip="Meter", place=[]) == ["e"]
    # a place is found by its name
    found = sync.sync_tree(db, "inside", site, find="Room 201").equips
    assert [(e["path"], e["name"]) for e in found] == [(["Floor 2", "Room 201"], "VAV-1")]
    # a later list moves it
    with db.cursor() as cur:
        sync.take_points(
            cur, nid, "inside", [point("a", "VAV-1", ["Floor 3"])], "run2", False, True
        )
    db.commit()
    assert ids(equip="VAV-1", place=["Floor 3"]) == ["a"]


def test_home_judges_synced_points_by_their_source_not_as_sampling(source):
    """0.44.2: a synced point's samples carry the source's own times, which may
    run behind, so Home does not call its building "stopped". Synced points are
    counted apart from the devices Plenum reads, judged by the source's last
    contact, and a source out of touch is its own line, not a failing device."""
    db = source["db"]
    _bind(source)
    h = ops.home(db)
    a = next(b for b in h.buildings if b.name == "Building A")
    assert (a.synced, a.sync_sources, a.syncing) == (1, 1, True)
    assert a.synced_at is not None
    # the source's sites are not devices, and do not make the building "stopped"
    assert not a.sampling and a.last_sample_at is None
    assert h.totals.sync_sources == 1
    assert h.totals.devices == len([c for c in ops.connections(db).connections if c.kind != "sync"])
    assert not any("Old historian" in x.text for x in h.attention)

    with db.cursor() as cur:
        cur.execute("update sync_contact set seen_at = now() - interval '3 hours'")
    db.commit()
    h = ops.home(db)
    a = next(b for b in h.buildings if b.name == "Building A")
    assert a.synced == 1 and not a.syncing
    line = next(x for x in h.attention if "Old historian" in x.text)
    assert line.blocking and line.count == 1 and "out of touch" in line.text
    assert "nothing heard" in line.detail
    # it is not counted again as a failing device
    failing = next((x for x in h.attention if x.text.endswith("failing")), None)
    assert failing is None or failing.count == len(
        [c for c in ops.connections(db).connections if c.kind != "sync" and c.status == "fail"]
    )


def test_an_assistant_reads_a_sources_points_a_page_at_a_time(source):
    """0.48.0: over MCP, a list that grows with the install comes in pages,
    with `total` and `truncated`, and can be narrowed."""
    import json

    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server
    from tests.conftest import TEST_URL

    _bind(source)

    async def go():
        async with Client(build_server(TEST_URL)) as c:

            async def call(tool, **arguments):
                r = await c.call_tool(tool, arguments)
                assert not r.is_error, r.content
                return r.structured_content or json.loads(r.content[0].text)

            every = await call("learned_points", connection="North Site")
            assert every["total"] == len(every["points"]) >= 2 and not every["truncated"]
            one = await call("learned_points", connection="North Site", limit=1)
            assert len(one["points"]) == 1 and one["truncated"] and one["total"] == every["total"]
            rest = await call("learned_points", connection="North Site", offset=1)
            assert [p["id"] for p in one["points"] + rest["points"]] == [
                p["id"] for p in every["points"]
            ]
            found = await call("learned_points", connection="North Site", find="KWH")
            assert [p["name"] for p in found["points"]] == ["Main kWh"]
            free = await call("learned_points", connection="North Site", unbound=True)
            assert free["total"] == every["total"] - 1
            assert all(p["bound_to"] is None for p in free["points"])

            bound = await call("sync_points", source="hist")
            assert bound["total"] == 1 and not bound["truncated"]
            assert (await call("sync_points", source="hist", find="north"))["total"] == 1
            assert (await call("sync_points", source="hist", find="no such"))["total"] == 0

            asked = await call("past_data")
            assert asked["requests"] == [] and asked["total"] == 0 and not asked["truncated"]

    anyio.run(go)


def test_what_an_assistant_asks_for_is_under_its_users_name(source):
    """0.48.0: a request made over MCP carries the person whose token made
    it, not "agent", so one person's request is not taken for another's."""
    from fastapi.testclient import TestClient

    from plenum.web import build_app
    from tests.conftest import TEST_URL
    from tests.test_access_tokens import _call, _token

    db = source["db"]
    ops.set_mcp_builds(db, True)
    secret = _token(db, "sam", "operator").secret
    with db.cursor() as cur:
        cur.execute("update sync_contact set points_at = now() - interval '1 hour'")
    db.commit()
    with TestClient(build_app(TEST_URL)) as client:
        status, answer, said = _call(
            client, secret, "learn_sync_source", {"source": "hist", "commit": True}
        )
    assert status == 200 and said is None and answer["committed"], said
    with db.cursor() as cur:
        cur.execute("select points_asked_by from sync_setting")
        assert cur.fetchone()[0] == "sam (MCP)"
    db.rollback()
