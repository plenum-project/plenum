"""0.14.0: publishing the model — the building list and the spatial area."""

import os
import uuid
from pathlib import Path
from urllib.parse import urlparse

import pytest

from plenum import ops
from plenum.adapters.csv_locations import CsvLocationAdapter
from plenum.adapters.loader import load_locations
from plenum.ops import publish as pub
from plenum.publish import clickhouse, design
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in

EXAMPLE = Path(__file__).parent.parent / "examples" / "locations.csv"
CLICKHOUSE_URL = os.environ.get("PLENUM_TEST_CLICKHOUSE_URL")


class FakeStore:
    """A store that keeps what it is given; `fail_on` breaks one table's swap."""

    def __init__(self, fail_on: str | None = None):
        self.tables: dict[str, list[dict]] = {}
        self.fail_on = fail_on
        self.swaps: list[str] = []
        # tables that are added to (point_data): the batches taken, in order.
        # `lose_ack`: take the next batch and then fail, as a store does whose
        # answer never arrives.
        self.batches: dict[str, list[list[tuple]]] = {}
        self.refused = 0  # batches dropped because the store already had them
        self.lose_ack = False

    def check(self):
        return clickhouse.StoreCheck(ok=True, version="fake", database="plenum")

    def replace_table(self, table, rows):
        if table.name == self.fail_on:
            raise clickhouse.StoreError("the store went away")
        for row in rows:  # what the real store would refuse
            for c in table.columns:
                clickhouse._value(c, row.get(c.name))
        self.tables[table.name] = rows
        self.swaps.append(table.name)
        return len(rows)

    def append_rows(self, table, rows):
        assert table.append
        if table.name == self.fail_on:
            raise clickhouse.StoreError("the store went away")
        for row in rows:  # what the real store would refuse
            assert len(row) == len(table.columns)
            for c, v in zip(table.columns, row, strict=True):
                clickhouse._value(c, v)
        taken = self.batches.setdefault(table.name, [])
        if rows and rows in taken:
            self.refused += 1  # the same rows in the same order: dropped on arrival
        elif rows:
            taken.append(list(rows))
        if self.lose_ack and rows:
            self.lose_ack = False
            raise clickhouse.StoreError("the store's answer never arrived")
        return len(rows)

    def sent_already(self, table, sent_at, after, through):
        out: dict[str, tuple] = {}
        key, ts, mark = (table.column_names.index(c) for c in (table.order[0], "ts", "sent_at"))
        for batch in self.batches.get(table.name, []):
            for r in batch:
                when = r[ts].replace(tzinfo=None)
                if r[mark] == sent_at and after < when <= through:
                    top, n = out.get(str(r[key]), (when, 0))
                    out[str(r[key])] = (max(top, when), n + 1)
        return out

    def rows(self, name):
        """An added-to table as a reader sees it: every batch taken."""
        return [
            dict(zip(design.BY_ALL[name].column_names, r, strict=True))
            for batch in self.batches.get(name, [])
            for r in batch
        ]

    def close(self):
        pass


@pytest.fixture
def model(db):
    load_locations(db, CsvLocationAdapter(EXAMPLE))
    db.commit()
    return db


def _col(rows, key):
    return sorted(str(r[key]) for r in rows)


def test_a_building_is_published_without_a_list_first(model):
    """0.14.5: someone building one building never meets the building list.
    Its spatial area takes the building's own record, and its site, with it."""
    store = FakeStore()
    st = pub.publish_status(model)
    assert st.building_list.status == "never" and st.building_count == 1
    assert st.records_changed == 1
    b = st.buildings[0]
    assert (b.name, b.code, b.site) == ("Building 1", "B1", "Example Medical Center")
    assert (b.spatial.count, b.mechanical.count) == (7, 0)
    assert b.spatial.status == "never" and b.spatial.blocked is None
    assert b.mechanical.blocked == "publish this building's spatial area first"

    dry = pub.publish(model, "spatial", "Building 1", store=store)
    assert dry.ok and dry.record and dry.changed and not store.tables
    r = pub.publish(model, "spatial", "Building 1", commit=True, store=store)
    assert r.committed and r.record and r.publish_no == 2  # 1 is the building's record
    assert _col(store.tables["building"], "building_name") == ["Building 1"]
    assert store.tables["building"][0]["site_name"] == "Example Medical Center"
    assert len(store.tables["room"]) == 5
    st = pub.publish_status(model)
    # with one building, its record and its site are the whole list
    assert (st.building_list.status, st.records_changed) == ("current", 0)
    assert st.buildings[0].spatial.status == "current"
    again = pub.publish(model, "spatial", "Building 1", store=store)
    assert again.ok and not again.record and not again.changed


def test_one_buildings_record_does_not_publish_anothers(model):
    """Publishing a building sends its own record, not the record someone is
    still filling in on another building. The list publish sends them all."""
    store = FakeStore()
    assert ops.create(model, "Building 2", "rec:Building", "Example Medical Center", commit=True).ok
    r = pub.publish(model, "spatial", "Building 1", commit=True, store=store)
    assert r.committed and r.record
    assert _col(store.tables["building"], "building_name") == ["Building 1"]
    st = pub.publish_status(model)
    assert (st.building_list.status, st.records_changed) == ("changed", 1)  # Building 2

    # a fact on Building 1 reaches the store with its next spatial publish
    assert ops.set_attribute(model, "Building 1", "gross_area", 182800, "ft²", commit=True).ok
    assert ops.set_attribute(model, "Building 2", "gross_area", 5000, "ft²", commit=True).ok
    assert pub.publish_status(model).records_changed == 2
    r = pub.publish(model, "spatial", "Building 1", commit=True, store=store)
    assert r.record and r.changed
    assert [(b["building_name"], b["gross_area"]) for b in store.tables["building"]] == [
        ("Building 1", 182800.0)
    ]
    assert pub.publish_status(model).records_changed == 1

    # the list, published whole, sends every record
    r = pub.publish(model, "buildings", commit=True, store=store)
    assert r.committed
    assert sorted((b["building_name"], b["gross_area"]) for b in store.tables["building"]) == [
        ("Building 1", 182800.0),
        ("Building 2", 5000.0),
    ]
    st = pub.publish_status(model)
    assert (st.building_list.status, st.records_changed) == ("current", 0)
    assert len(store.tables["room"]) == 5  # Building 1's rooms are still there


def test_publish_all_changed_never_publishes_for_the_first_time(model):
    store = FakeStore()
    assert ops.create(model, "Building 2", "rec:Building", "Example Medical Center", commit=True).ok
    assert ops.create(model, "Level 1", "rec:Level", "Building 2", commit=True).ok
    assert pub.publish_changed(model, store=store).areas == []  # nothing published yet
    pub.publish(model, "spatial", "Building 1", commit=True, store=store)
    assert pub.publish_changed(model, commit=True, store=store).areas == []

    assert ops.rename(model, "OR 1", "OR 1 (Hybrid)", commit=True).committed
    dry = pub.publish_changed(model, store=store)
    assert dry.areas == [
        {"building": "Building 1", "code": "B1", "area": "spatial", "first": False}
    ]
    assert not dry.committed and "OR 1" in _col(store.tables["room"], "room_name")
    swaps = len(store.swaps)
    wet = pub.publish_changed(model, by="sam", commit=True, store=store)
    assert wet.committed and wet.areas == dry.areas
    assert len(store.swaps) - swaps == len(design.TABLES)  # the store is loaded once
    assert "OR 1 (Hybrid)" in _col(store.tables["room"], "room_name")
    st = pub.publish_status(model)
    assert {b.name: b.spatial.status for b in st.buildings} == {
        "Building 1": "current",
        "Building 2": "never",  # never published: left for a person to publish
    }
    # a store that fails publishes nothing
    assert ops.rename(model, "OR 2", "OR 2 (Hybrid)", commit=True).committed
    bad = pub.publish_changed(model, commit=True, store=FakeStore(fail_on="room"))
    assert not bad.committed and "nothing was published" in bad.problems[0]
    assert pub.publish_status(model).buildings[0].spatial.status == "changed"


def test_publish_all_also_publishes_what_was_built_and_never_published(model):
    """0.17.7: with `first`, an area that holds something and was never
    published goes too, marked so; an empty one never does."""
    store = FakeStore()
    assert ops.create(model, "Building 2", "rec:Building", "Example Medical Center", commit=True).ok
    assert ops.create(model, "Building 3", "rec:Building", "Example Medical Center", commit=True).ok
    assert ops.create(model, "Level 1", "rec:Level", "Building 2", commit=True).ok
    assert pub.publish_changed(model, store=store).areas == []  # without first: as before

    dry = pub.publish_changed(model, store=store, first=True)
    assert [(a["building"], a["area"], a["first"]) for a in dry.areas] == [
        ("Building 1", "spatial", True),
        ("Building 2", "spatial", True),
    ]  # Building 3 holds nothing: not sent
    assert not dry.committed and pub.publish_status(model).buildings[0].spatial.status == "never"

    wet = pub.publish_changed(model, by="sam", commit=True, store=store, first=True)
    assert wet.committed and wet.areas == dry.areas
    st = {b.name: b.spatial.status for b in pub.publish_status(model).buildings}
    assert st == {"Building 1": "current", "Building 2": "current", "Building 3": "never"}
    assert pub.publish_changed(model, store=store, first=True).areas == []  # nothing left


def test_a_dry_run_writes_nothing(model):
    store = FakeStore()
    dry = pub.publish(model, "buildings", store=store)
    assert dry.ok and not dry.committed and dry.changed and dry.rows["building"] == 1
    assert not store.tables and pub.publish_status(model).building_list.status == "never"


def test_publish_the_list_then_a_building(model):
    store = FakeStore()
    first = pub.publish(model, "buildings", by="sam", commit=True, store=store)
    assert first.committed and first.publish_no == 1 and first.items == 2  # site + building
    assert store.swaps == [t.name for t in design.TABLES]  # coverage and the log last
    (b,) = store.tables["building"]
    assert (b["building_code"], b["building_name"], b["site_name"], b["site_code"]) == (
        "B1",
        "Building 1",
        "Example Medical Center",
        "SITE-1",
    )
    assert b["publish_no"] == 1 and b["gross_area"] is None  # unknown is empty
    assert store.tables["room"] == []
    assert [(c["area"], c["status"]) for c in store.tables["coverage"]] == [
        ("spatial", "not published"),
        ("mechanical", "not published"),
        ("utilities", "not published"),
        ("wiki", "not published"),  # 0.15.0: the building's wiki page
        ("points", "not published"),  # 0.19.0: its point data, started by a person
    ]

    r = pub.publish(model, "spatial", "B1", by="sam", commit=True, store=store)
    assert r.committed and r.publish_no == 2 and r.target.name == "Building 1"
    assert r.items == 7 and r.rows["room"] == 5  # two floors are not rooms
    rooms = {x["room_name"]: x for x in store.tables["room"]}
    assert sorted(rooms) == ["Lobby", "Mechanical Room 110", "OR 1", "OR 2", "Sterile Processing"]
    one = rooms["OR 1"]
    assert (one["room_code"], one["class_id"], one["class_label"]) == (
        "B1-L2-201",
        "rec:OperatingRoom",
        "Operating room",
    )
    assert (one["building_code"], one["building_name"]) == ("B1", "Building 1")
    assert (one["floor_code"], one["floor_name"]) == ("B1-L2", "Level 2")
    assert (one["room_area"], one["area_unit"], one["publish_no"]) == (640.0, "ft²", 2)
    # the full record: floors are only there
    kinds = sorted((e["kind"], e["entity_name"]) for e in store.tables["entity"])
    assert (
        kinds[:4]
        == [
            ("building", "Building 1"),
            ("floor", "Level 1"),
            ("floor", "Level 2"),
            ("room", "Lobby"),
        ]
        and ("site", "Example Medical Center") in kinds
    )
    # a fact with a column is not repeated; one without is an attribute row
    attrs = {(a["entity_name"], a["key"]) for a in store.tables["attribute"]}
    assert ("OR 1", "area") not in attrs
    assert {("OR 1", "height"), ("OR 1", "department"), ("OR 1", "space_type")} <= attrs
    h = next(
        a for a in store.tables["attribute"] if (a["entity_name"], a["key"]) == ("OR 1", "height")
    )
    assert (h["value_number"], h["value_text"], h["unit"]) == (10.0, None, "ft")
    # a room is part of its floor, a floor of its building, a building of its site
    links = {(x["subject_name"], x["object_name"]) for x in store.tables["relationship"]}
    assert {
        ("OR 1", "Level 2"),
        ("Level 2", "Building 1"),
        ("Building 1", "Example Medical Center"),
    } <= links
    assert {x["predicate"] for x in store.tables["relationship"]} == {"isPartOf"}
    # found by name or by code
    found = {(x["text_lower"], x["text_kind"], x["item_kind"]) for x in store.tables["lookup"]}
    assert {
        ("or 1", "name", "room"),
        ("b1-l2-201", "code", "room"),
        ("b1", "code", "building"),
        ("level 2", "name", "floor"),
        ("example medical center", "name", "site"),
    } <= found
    # every type in use, and what it is a kind of
    classes = {c["class_id"]: c for c in store.tables["class"]}
    assert classes["rec:OperatingRoom"]["origin"] == "rec"
    assert classes["rec:OperatingRoom"]["parent_class_id"] in classes
    assert len(classes) == len(store.tables["class"])  # one row per type
    cov = {c["area"]: c for c in store.tables["coverage"]}
    assert (cov["spatial"]["status"], cov["spatial"]["publish_no"], cov["spatial"]["items"]) == (
        "published",
        2,
        7,
    )
    assert cov["mechanical"]["status"] == "not published"
    assert [
        (x["publish_no"], x["area"], x["published_by"]) for x in store.tables["publish_log"]
    ] == [
        (1, "buildings", "sam"),
        (2, "spatial", "sam"),
    ]


def test_changed_since_and_removed(model):
    store = FakeStore()
    pub.publish(model, "buildings", commit=True, store=store)
    pub.publish(model, "spatial", "B1", commit=True, store=store)
    st = pub.publish_status(model)
    assert (st.building_list.status, st.buildings[0].spatial.status) == ("current", "current")
    assert st.buildings[0].spatial.blocked is None and len(st.log) == 2

    # an edit in the model does not reach the store, and shows as changed
    assert ops.rename(model, "OR 1", "OR 1 (Hybrid)", commit=True).committed
    assert ops.remove(model, "Lobby", commit=True).committed
    assert "OR 1" in _col(store.tables["room"], "room_name")
    st = pub.publish_status(model)
    assert (st.building_list.status, st.buildings[0].spatial.status) == ("current", "changed")
    dry = pub.publish(model, "spatial", "B1", store=store)
    assert dry.changed and dry.rows["room"] == 4

    r = pub.publish(model, "spatial", "B1", commit=True, store=store)
    assert r.publish_no == 3
    names = _col(store.tables["room"], "room_name")
    assert "OR 1 (Hybrid)" in names and "OR 1" not in names and "Lobby" not in names
    assert {x["publish_no"] for x in store.tables["room"]} == {3}  # current rows only
    assert {x["publish_no"] for x in store.tables["building"]} == {1}
    assert pub.publish_status(model).buildings[0].spatial.status == "current"
    again = pub.publish(model, "spatial", "B1", store=store)
    assert again.ok and not again.changed

    # renaming the building changes both the list and its rooms
    assert ops.rename(model, "Building 1", "North Tower", commit=True).committed
    st = pub.publish_status(model)
    assert (st.building_list.status, st.buildings[0].spatial.status) == ("changed", "changed")


def test_a_failed_store_publishes_nothing(model):
    good = FakeStore()
    pub.publish(model, "buildings", commit=True, store=good)
    bad = FakeStore(fail_on="lookup")
    r = pub.publish(model, "spatial", "B1", commit=True, store=bad)
    assert not r.committed and r.publish_no is None
    assert r.problems == ["nothing was published: the store went away"]
    st = pub.publish_status(model)
    assert st.buildings[0].spatial.status == "never" and len(st.log) == 1
    # and the next publish puts every table right, the half-swapped ones too
    ok = pub.publish(model, "spatial", "B1", commit=True, store=good)
    assert ok.committed and len(good.tables["room"]) == 5


def test_a_building_gone_from_the_model_leaves_with_the_list(model):
    store = FakeStore()
    pub.publish(model, "buildings", commit=True, store=store)
    pub.publish(model, "spatial", "B1", commit=True, store=store)
    assert ops.remove(model, "Building 1", commit=True).committed
    r = pub.publish(model, "buildings", commit=True, store=store)
    assert r.committed and r.dropped == ["Building 1"]
    assert store.tables["building"] == [] and store.tables["room"] == []
    assert store.tables["coverage"] == []
    assert len(store.tables["publish_log"]) == 3  # the log keeps what happened


def test_refusals(model):
    store = FakeStore()
    assert "unknown area" in pub.publish(model, "pipes", "B1").problems[0]
    assert pub.publish(model, "spatial").problems == ["name the building to publish"]
    assert "published whole" in pub.publish(model, "buildings", "B1").problems[0]
    pub.publish(model, "buildings", commit=True, store=store)
    assert pub.publish(model, "spatial", "OR 1", store=store).problems == ["OR 1 is not a building"]
    assert "no location matches" in pub.publish(model, "spatial", "Nowhere").problems[0]
    # with no store set up, a real publish says so and changes nothing
    r = pub.publish(model, "spatial", "B1", commit=True)
    assert r.problems == [
        "nothing was published: the analytics store is not set up yet (Settings, Analytics store)"
    ]


def test_store_settings_keep_the_password_out_of_reach(db, tmp_path, monkeypatch):
    monkeypatch.setenv("PLENUM_MASTER_KEY_FILE", str(tmp_path / "master.key"))
    assert pub.store_settings(db).configured is False
    bad = pub.set_store_settings(db, "http://ch.example/", "", port=0, database="pl enum")
    assert len(bad.problems) == 4 and pub.store_settings(db).host is None
    no_key = pub.set_store_settings(db, "ch.example", "plenum", password="s3cret-value")
    assert no_key.problems and not no_key.password_set  # no master key yet: says so
    from plenum.ops import credentials

    assert credentials.init_key(db).ok
    s = pub.set_store_settings(db, "ch.example", "plenum", password="s3cret-value", actor="sam")
    assert s.ok and s.configured and (s.host, s.port, s.database) == ("ch.example", 8123, "plenum")
    assert "s3cret-value" not in str(s.to_dict())
    # saved again without a password: the one there is kept
    s = pub.set_store_settings(db, "ch2.example", "plenum", port=8443, secure=True)
    assert s.configured and (s.host, s.port, s.secure) == ("ch2.example", 8443, True)
    with db.cursor() as cur:
        cur.execute(
            "select source_kind, username from credential where name = %s", (pub.CREDENTIAL,)
        )
        assert cur.fetchone() == ("analytics-store", "plenum")
    db.rollback()


def test_the_store_tables_describe_themselves():
    for table in design.TABLES:
        assert table.description and all(c.description for c in table.columns), table.name
        nullable = {c.name for c in table.columns if c.nullable}
        assert not nullable & set(table.order), table.name
        sql = clickhouse.create_sql("plenum", table)
        assert f"CREATE TABLE `plenum`.`{table.name}`" in sql and "COMMENT" in sql
    # one type per column name, across every table
    types: dict[str, set[str]] = {}
    for table in design.TABLES:
        for c in table.columns:
            types.setdefault(c.name, set()).add(c.type)
    assert {n: t for n, t in types.items() if len(t) > 1} == {}
    assert "`building_id` UUID COMMENT" in clickhouse.create_sql("plenum", design.ROOM)
    assert "Nullable(String)" in clickhouse.create_sql("plenum", design.ROOM)
    assert clickhouse._lit("it's a \\ test") == "'it\\'s a \\\\ test'"
    with pytest.raises(clickhouse.StoreError):
        clickhouse.ClickHouseStore(object(), "plenum; drop")


class _Client:
    """Records what the ClickHouse store sends."""

    def __init__(self, exists=1, engine="Atomic"):
        self.sql: list[str] = []
        self.inserted: list[tuple] = []
        self.exists, self.engine = exists, engine

    def command(self, sql, parameters=None):
        self.sql.append(sql)
        if sql.startswith("SELECT version"):
            return "26.8.1"
        if "system.databases" in sql:
            return self.engine
        if "system.tables" in sql:
            return self.exists
        return ""

    def insert(self, table, data, column_names=None, database=None):
        self.inserted.append((database, table, column_names, data))


def test_clickhouse_swaps_a_table_in_whole():
    c = _Client()
    store = clickhouse.ClickHouseStore(c, "plenum")
    bid = str(uuid.uuid4())
    row = {"building_id": bid, "building_name": "B", "publish_no": 4, "latitude": "37.7"}
    assert store.replace_table(design.BUILDING, [row]) == 1
    assert c.sql[0] == "DROP TABLE IF EXISTS `plenum`.`building__new`"
    assert c.sql[1].startswith("CREATE TABLE `plenum`.`building__new` (")
    assert c.sql[-2:] == [
        "EXCHANGE TABLES `plenum`.`building` AND `plenum`.`building__new`",
        "DROP TABLE `plenum`.`building__new`",
    ]
    database, table, names, data = c.inserted[0]
    assert (database, table, names) == ("plenum", "building__new", design.BUILDING.column_names)
    assert data[0][0] == uuid.UUID(bid) and data[0][names.index("latitude")] == 37.7
    assert data[0][names.index("city")] is None
    # the first time, there is nothing to swap with
    first = _Client(exists=0)
    clickhouse.ClickHouseStore(first, "plenum").replace_table(design.BUILDING, [])
    assert first.sql[-1] == "RENAME TABLE `plenum`.`building__new` TO `plenum`.`building`"
    assert not first.inserted
    with pytest.raises(clickhouse.StoreError, match="building_name has no value"):
        store.replace_table(design.BUILDING, [{"building_id": bid, "publish_no": 1}])


def test_clickhouse_check_says_what_is_missing():
    assert clickhouse.ClickHouseStore(_Client(), "plenum").check().ok
    missing = clickhouse.ClickHouseStore(_Client(engine=""), "plenum").check()
    assert not missing.ok and "no database named plenum" in missing.problems[0]
    old = clickhouse.ClickHouseStore(_Client(engine="Ordinary"), "plenum").check()
    assert not old.ok and "cannot swap tables" in old.problems[0]


@pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
def test_against_a_real_clickhouse(model):
    """The whole path on a real server: tables made, swapped, described."""
    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/") or "plenum_test"
    store = clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username or "default", u.password or "", database
    )
    store.client.command(f"CREATE DATABASE IF NOT EXISTS `{database}`")
    for t in design.TABLES:
        store.client.command(f"DROP TABLE IF EXISTS `{database}`.`{t.name}`")
    assert store.check().ok
    assert pub.publish(model, "buildings", by="ci", commit=True, store=store).committed
    assert pub.publish(model, "spatial", "B1", by="ci", commit=True, store=store).committed
    q = store.client.query
    assert q(f"SELECT count() FROM `{database}`.room").result_rows == [(5,)]
    assert q(
        f"SELECT room_name, floor_name, room_area, area_unit FROM `{database}`.room "
        "WHERE room_code = 'B1-L2-201'"
    ).result_rows == [("OR 1", "Level 2", 640.0, "ft²")]
    assert q(
        f"SELECT status, publish_no FROM `{database}`.coverage WHERE area = 'spatial'"
    ).result_rows == [("published", 2)]
    comment = q(
        "SELECT comment FROM system.columns WHERE database = {d:String} "
        "AND table = 'room' AND name = 'room_code'",
        parameters={"d": database},
    ).result_rows[0][0]
    assert "space records" in comment
    # a second publish swaps; nothing is left behind
    ops.remove(model, "Lobby", commit=True)
    assert pub.publish(model, "spatial", "B1", by="ci", commit=True, store=store).committed
    assert q(f"SELECT count() FROM `{database}`.room").result_rows == [(4,)]
    assert q(
        "SELECT count() FROM system.tables WHERE database = {d:String} AND name LIKE '%\\_\\_new'",
        parameters={"d": database},
    ).result_rows == [(0,)]
    store.close()


def test_the_api_is_role_checked(model, tmp_path, monkeypatch):
    if not TEST_URL:
        pytest.skip("PLENUM_TEST_DATABASE_URL not set")
    store = FakeStore()
    monkeypatch.setattr(pub, "open_store", lambda conn, actor=None: store)
    app = build_app(TEST_URL)
    viewer = signed_in(app, "viewer")
    st = viewer.get("/api/publish").json()
    assert st["building_list"]["status"] == "never" and st["store"]["configured"] is False
    assert (
        viewer.post("/api/publish", json={"area": "buildings", "commit": True}).status_code == 403
    )
    operator = signed_in(app, "operator")
    dry = operator.post("/api/publish", json={"area": "buildings"}).json()
    assert dry["committed"] is False and dry["rows"]["building"] == 1
    done = operator.post("/api/publish", json={"area": "buildings", "commit": True}).json()
    assert done["committed"] is True and done["publish_no"] == 1
    b = operator.get("/api/publish").json()["buildings"][0]
    r = operator.post("/api/publish", json={"area": "spatial", "building": b["id"], "commit": True})
    assert r.json()["committed"] is True and len(store.tables["room"]) == 5
    assert store.tables["publish_log"][-1]["published_by"] == "test-operator"
    # the connection is an admin's to set
    body = {"host": "ch.example", "username": "plenum", "password": "x"}
    assert operator.put("/api/settings/publish", json=body).status_code == 403
    assert operator.post("/api/settings/publish/test").status_code == 403


def test_publish_all_changed_over_the_api(model, monkeypatch):
    """The page's button: an operator's act, like any publish."""
    store = FakeStore()
    monkeypatch.setattr(pub, "open_store", lambda conn, actor=None: store)
    pub.publish(model, "spatial", "Building 1", commit=True, store=store)
    assert ops.rename(model, "OR 1", "OR 1 (Hybrid)", commit=True).committed
    app = build_app(TEST_URL)
    viewer = signed_in(app, "viewer")
    assert viewer.post("/api/publish/changed", json={"commit": True}).status_code == 403
    assert viewer.get("/api/publish").json()["records_changed"] == 0
    operator = signed_in(app, "operator")
    dry = operator.post("/api/publish/changed", json={}).json()
    assert [a["area"] for a in dry["areas"]] == ["spatial"] and not dry["committed"]
    wet = operator.post("/api/publish/changed", json={"commit": True}).json()
    assert wet["committed"]
    assert "OR 1 (Hybrid)" in _col(store.tables["room"], "room_name")
