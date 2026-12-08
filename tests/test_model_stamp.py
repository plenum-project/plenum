"""0.28.2: what depends on the model alone is kept until the model changes."""

from plenum import ops
from plenum.db import connect
from plenum.ops import diagnostics, model_stamp, publish
from tests.conftest import TEST_URL
from tests.test_points import world  # noqa: F401 - the fixture


def _counted(monkeypatch):
    calls = []
    real = publish._model_status

    def counting(conn):
        calls.append(1)
        return real(conn)

    monkeypatch.setattr(publish, "_model_status", counting)
    return calls


def test_every_table_is_watched_or_named_as_not_watched(db):
    """A table added by a later migration gets `select watch_model('it')` in
    that migration, or a line in `NOT_WATCHED` saying who writes it. Leaving
    a table of the model out would show a stale Home and Publish."""
    with db.cursor() as cur:
        cur.execute(
            "select table_name from information_schema.tables "
            "where table_schema = 'plenum' and table_type = 'BASE TABLE'"
        )
        tables = {r[0] for r in cur.fetchall()}
        cur.execute(
            "select c.relname, array_agg(t.tgname order by t.tgname) from pg_trigger t "
            "join pg_class c on c.oid = t.tgrelid join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'plenum' and t.tgname in ('model_changed', 'model_emptied') "
            "group by 1"
        )
        watched = dict(cur.fetchall())
    db.rollback()
    assert set(model_stamp.NOT_WATCHED) <= tables
    assert set(watched) == tables - set(model_stamp.NOT_WATCHED)
    assert all(v == ["model_changed", "model_emptied"] for v in watched.values())
    assert set(model_stamp.WATCHED_COLUMNS) <= set(watched)
    with db.cursor() as cur:
        cur.execute(
            "select c.relname from pg_trigger t join pg_class c on c.oid = t.tgrelid "
            "where t.tgname = 'model_changed' and t.tgattr::text <> ''"
        )
        assert {r[0] for r in cur.fetchall()} == set(model_stamp.WATCHED_COLUMNS)
    db.rollback()


def test_publish_status_is_worked_out_once_until_the_model_changes(world, monkeypatch):  # noqa: F811
    db = world["db"]
    calls = _counted(monkeypatch)
    first = publish.publish_status(db)
    again = publish.publish_status(db)
    assert len(calls) == 1 and again.to_dict() == first.to_dict()
    # the caller's copy is its own
    again.buildings.clear()
    assert publish.publish_status(db).buildings and len(calls) == 1

    # a change by another connection is seen on the next call
    other = connect(TEST_URL)
    assert ops.create(other, "Building B", "rec:Building", "Campus", commit=True).ok
    other.close()
    r = publish.publish_status(db)
    assert len(calls) == 2 and "Building B" in {b.name for b in r.buildings}
    publish.publish_status(db)
    assert len(calls) == 2


def test_a_change_that_is_not_committed_is_never_kept(world, monkeypatch):  # noqa: F811
    db = world["db"]
    calls = _counted(monkeypatch)
    publish.publish_status(db)
    before = model_stamp.stamp(db)
    db.rollback()
    with db.cursor() as cur:
        cur.execute("update entity set name = 'Building Z' where name = 'Building A'")
        # inside the change: worked out for this connection, kept for nobody
        assert model_stamp.stamp(db) is None
        r, _ = publish._model_status(db)
        assert "Building Z" in {b.name for b in r.buildings}
    db.rollback()
    assert model_stamp.stamp(db) == before
    names = {b.name for b in publish.publish_status(db).buildings}
    assert "Building A" in names and "Building Z" not in names and len(calls) == 2


def test_a_node_asking_for_its_configs_does_not_count_as_a_change(world):  # noqa: F811
    db = world["db"]
    before = model_stamp.stamp(db)
    with db.cursor() as cur:
        cur.execute("update acquisition_node set config_checked_at = now()")
        cur.execute("insert into job_run (job, started_at, seconds) values ('send', now(), 1)")
    db.commit()
    assert model_stamp.stamp(db) == before
    with db.cursor() as cur:
        cur.execute("update acquisition_node set label = label || ' (moved)'")
    db.commit()
    assert model_stamp.stamp(db) != before


def test_bookkeeping_that_is_not_the_model_does_not_count(world):  # noqa: F811
    """0.28.3: seen on a real install. A token being used, a sign-in, the
    send recording its run and the virtual points job recording how far it
    got each moved the count, so nothing was ever kept for long."""
    db = world["db"]
    with db.cursor() as cur:
        cur.execute("select id from acquisition_node limit 1")
        node = cur.fetchone()[0]
        cur.execute(
            "insert into app_user (username, role, password_hash) "
            "values ('ada', 'admin', 'x') returning id"
        )
        user = cur.fetchone()[0]
        cur.execute(
            "insert into node_token (node_id, token_hash, prefix) values (%s, 'h1', 'p1')",
            (node,),
        )
        cur.execute(
            "insert into access_token (user_id, name, token_hash, prefix, expires_at) "
            "values (%s, 'laptop', 'h2', 'p2', now() + interval '1 day')",
            (user,),
        )
        cur.execute(
            "insert into point_stream_building (building_id, streaming) values (%s, true)",
            (world["building"],),
        )
    db.commit()
    before = model_stamp.stamp(db)
    for quiet in (
        "update node_token set last_used_at = now()",
        "update access_token set last_used_at = now(), last_used_ip = '192.0.2.1'",
        "update app_user set last_login_at = now()",
        "update point_stream_building set last_run_at = now(), newest_sent = now()",
        "update virtual_point set calculated_through = now(), redo_from = null, error = null",
        "update acquisition_node set config_checked_at = now()",
    ):
        with db.cursor() as cur:
            cur.execute(quiet)
        db.commit()
        assert model_stamp.stamp(db) == before, quiet
    # what a person sets on a virtual point still counts
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from pg_trigger where tgname = 'model_changed' "
            "and tgrelid = 'plenum.virtual_point'::regclass and tgattr::text <> ''"
        )
        assert cur.fetchone()[0] == 1
    db.rollback()


def test_the_count_says_what_moved_it(world):  # noqa: F811
    db = world["db"]
    assert ops.create(db, "Building B", "rec:Building", "Campus", commit=True).ok
    at, table = model_stamp.last_change(db)
    db.rollback()
    assert table == "entity" and at is not None
    system = next(s for s in diagnostics.report(db).sections if s.id == "system")
    rows = {r.label: r.text for g in system.groups for b in g.blocks for r in b.rows}
    assert rows["Model last changed"].endswith("(table entity)")


def test_many_statements_in_one_change_count_once(db):
    before = model_stamp.stamp(db)
    with db.cursor() as cur:
        for key in ("a", "b", "c"):
            cur.execute("insert into setting (key, value) values (%s, 'x')", (f"test.{key}",))
        cur.execute("select n from model_change where pid = pg_backend_pid()")
        n = cur.fetchone()[0]
    db.commit()
    with db.cursor() as cur:
        cur.execute("select n from model_change where pid = pg_backend_pid()")
        assert cur.fetchone()[0] == n
        cur.execute("delete from setting where key like 'test.%'")
    db.commit()
    with db.cursor() as cur:
        cur.execute("select n from model_change where pid = pg_backend_pid()")
        assert cur.fetchone()[0] == n + 1
    db.rollback()
    assert model_stamp.stamp(db) != before
