"""0.14.2: publishing the utilities area — meters, what they measure, building totals."""

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import publish_utilities as pu
from tests.test_publish import CLICKHOUSE_URL, FakeStore
from tests.test_utilities import BRICK

GAS = 'brick:Gas_Meter a owl:Class ; rdfs:label "Gas Meter" ; rdfs:subClassOf brick:Meter .\n'


def _ok(r):
    assert r.ok and r.committed, r.problems
    return r.target.id


@pytest.fixture
def m(db, tmp_path):
    """Building A: EM-MAIN measures the building, with EM-F1 (floor 1), EM-CH
    (the chiller) and EM-MRI (an MRI only the meter knows) under it. GM-1 is
    in A and measures A and B. CHWM-1 measures one room of A. M-1 is in A
    and measures nothing. Building B: EM-B measures it."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK + GAS)
    ops.brick_load(db, ttl)
    site = _ok(ops.create(db, "Campus", "rec:Site", commit=True))
    a = _ok(ops.create(db, "Building A", "rec:Building", site, commit=True))
    b = _ok(ops.create(db, "Building B", "rec:Building", site, commit=True))
    f1 = _ok(ops.create(db, "Floor 1", "rec:Level", a, commit=True))
    room = _ok(ops.create(db, "Suite 100", "rec:Room", f1, commit=True))
    m = {"db": db, "a": a, "b": b, "f1": f1, "room": room, "store": FakeStore()}

    def eq(name, cls, where=None, **kw):
        return _ok(ops.add_equipment(db, name, cls, located_in=where, commit=True, **kw))

    def link(meter, predicate, obj):
        assert ops.meter_link(db, meter, predicate, obj, commit=True).ok

    m["chiller"] = eq("CH-1", "brick:Chiller", a)
    m["mri"] = eq("MRI-1", "brick:Equipment", room, metered_only=True)
    m["main"] = eq("EM-MAIN", "brick:Building_Electrical_Meter", a)
    for name, thing in (("EM-F1", f1), ("EM-CH", m["chiller"]), ("EM-MRI", m["mri"])):
        m[name] = eq(name, "brick:Electrical_Meter", a)
        link(m["main"], "hasSubMeter", m[name])
        link(m[name], "meters", thing)
    link(m["main"], "meters", a)
    m["gas"] = eq("GM-1", "brick:Gas_Meter", a)
    link(m["gas"], "meters", a)
    link(m["gas"], "meters", b)
    m["chw"] = eq("CHWM-1", "brick:Chilled_Water_Meter", a)
    link(m["chw"], "meters", room)
    m["plain"] = eq("M-1", "brick:Water_Meter", a)
    m["emb"] = eq("EM-B", "brick:Electrical_Meter", b)
    link(m["emb"], "meters", b)
    m["loose"] = eq("EM-SPARE", "brick:Electrical_Meter")  # in no building, measures nothing
    assert ops.set_meter_identifier(db, m["main"], "meter-id", "OWN-E-0042", commit=True).ok
    assert ops.set_meter_identifier(db, m["main"], "utility-account", "4455667788", commit=True).ok
    assert ops.set_meter_identifier(db, m["EM-F1"], "utility-account", "4455667788", commit=True).ok
    assert ops.set_historian_id(db, m["main"], "p:demo:r:em-main", commit=True).ok
    assert ops.set_meter_virtual(db, m["EM-F1"], True, commit=True).ok
    assert pub.publish(db, "buildings", commit=True, store=m["store"]).committed
    return m


def _go(m, area, building):
    r = pub.publish(m["db"], area, building, by="sam", commit=True, store=m["store"])
    assert r.committed, r.problems
    return r


def _totals(m):
    out: dict = {}
    for r in m["store"].tables["building_total"]:
        out.setdefault((r["building_name"], r["utility"]), (r["status"], []))[1].append(
            r["meter_name"]
        )
    return out


def test_utilities_waits_for_spatial(m):
    r = pub.publish(m["db"], "utilities", "Building A", commit=True, store=m["store"])
    assert r.problems == ["publish Building A's spatial area first"]
    st = pub.publish_status(m["db"])
    a = next(b for b in st.buildings if b.name == "Building A")
    assert a.utilities.blocked == "publish this building's spatial area first"
    assert a.utilities.count == 8  # 7 meters and the MRI
    assert st.unplaced == {"meters": ["EM-SPARE"]}


def test_one_buildings_utilities_area(m):
    db, t = m["db"], m["store"].tables
    _go(m, "spatial", "Building A")
    r = _go(m, "utilities", "Building A")
    assert r.items == 8 and r.rows["meter"] == 7 and r.rows["equipment"] == 1

    meters = {x["meter_name"]: x for x in t["meter"]}
    assert sorted(meters) == ["CHWM-1", "EM-CH", "EM-F1", "EM-MAIN", "EM-MRI", "GM-1", "M-1"]
    main = meters["EM-MAIN"]
    assert (main["utility"], main["class_label"]) == ("electricity", "Building Electrical Meter")
    assert (main["owner_meter_id"], main["account_number"]) == ("OWN-E-0042", "4455667788")
    assert (main["historian_id"], main["is_virtual"], main["unit"]) == (
        "p:demo:r:em-main",
        False,
        None,
    )
    assert (main["parent_meter_id"], main["building_name"]) == (None, "Building A")
    f1 = meters["EM-F1"]
    assert (f1["parent_meter_name"], f1["is_virtual"], f1["account_number"]) == (
        "EM-MAIN",
        True,
        "4455667788",
    )
    assert f1["owner_meter_id"] is None
    assert {n: x["utility"] for n, x in meters.items() if not n.startswith("EM")} == {
        "CHWM-1": "chilled water",
        "GM-1": "natural gas",
        "M-1": "water",
    }

    measures = {(x["meter_name"], x["measured_name"]): x for x in t["meter_measures"]}
    assert (
        measures["EM-MAIN", "Building A"]["measured_kind"],
        measures["EM-F1", "Floor 1"]["measured_kind"],
    ) == ("building", "floor")
    assert measures["CHWM-1", "Suite 100"]["measured_kind"] == "room"
    assert measures["CHWM-1", "Suite 100"]["building_id"] == m["a"]
    assert measures["GM-1", "Building B"]["building_id"] == m["b"]
    assert measures["EM-MRI", "MRI-1"]["measured_kind"] == "equipment"
    assert all(x["share"] is None for x in t["meter_measures"])
    # the chiller is mechanical's: that link waits for the mechanical area
    assert ("EM-CH", "CH-1") not in measures

    # equipment only a meter knows is published with utilities, into `equipment`
    (mri,) = t["equipment"]
    assert (mri["equipment_name"], mri["room_id"], mri["floor_id"]) == ("MRI-1", m["room"], m["f1"])

    assert _totals(m) == {
        ("Building A", "electricity"): ("total", ["EM-MAIN"]),  # its submeters are not summed
        ("Building A", "natural gas"): ("shared", ["GM-1"]),  # it measures Building B too
        ("Building A", "chilled water"): ("partial", ["CHWM-1"]),  # one room, not the building
        ("Building A", "water"): ("none", [None]),  # in the building, measures nothing
    }  # Building B's utilities are not published: no rows for it

    kinds = {(e["entity_name"], e["kind"], e["area"]) for e in t["entity"]}
    assert {("EM-MAIN", "meter", "utilities"), ("MRI-1", "equipment", "utilities")} <= kinds
    links = {(x["subject_name"], x["predicate"], x["object_name"]) for x in t["relationship"]}
    assert {
        ("EM-MAIN", "hasSubMeter", "EM-F1"),
        ("EM-MAIN", "meters", "Building A"),
        ("EM-MRI", "meters", "MRI-1"),
        ("EM-MAIN", "hasLocation", "Building A"),
    } <= links
    found = {(x["text_lower"], x["text_kind"], x["item_kind"]) for x in t["lookup"]}
    assert {
        ("em-main", "name", "meter"),
        ("own-e-0042", "meter-id", "meter"),
        ("4455667788", "utility-account", "meter"),
        ("p:demo:r:em-main", "historian", "meter"),
        ("mri-1", "name", "equipment"),
    } <= found
    assert not any(a["key"] == "virtual_meter" for a in t["attribute"])  # it is a column
    cov = {(c["building_name"], c["area"]): c["status"] for c in t["coverage"]}
    assert (cov["Building A", "utilities"], cov["Building B", "utilities"]) == (
        "published",
        "not published",
    )
    a = next(b for b in pub.publish_status(db).buildings if b.name == "Building A")
    assert (a.utilities.status, a.utilities.items, a.mechanical.status) == ("current", 8, "never")


def test_a_meter_in_two_buildings_is_kept_once(m):
    t = m["store"].tables
    _go(m, "spatial", "Building A")
    _go(m, "utilities", "Building A")
    _go(m, "spatial", "Building B")
    r = _go(m, "utilities", "Building B")
    assert r.rows["meter"] == 2  # EM-B, and GM-1 because it measures Building B
    assert sorted(x["meter_name"] for x in t["meter"]).count("GM-1") == 1
    assert len([x for x in t["entity"] if x["entity_name"] == "GM-1"]) == 1
    assert len([x for x in t["meter_measures"] if x["meter_name"] == "GM-1"]) == 2
    totals = _totals(m)
    assert totals["Building B", "electricity"] == ("total", ["EM-B"])
    assert totals["Building B", "natural gas"] == ("shared", ["GM-1"])
    # the chiller's meter shows what it measures once mechanical is published
    _go(m, "mechanical", "Building A")
    measures = {(x["meter_name"], x["measured_name"]) for x in t["meter_measures"]}
    assert ("EM-CH", "CH-1") in measures
    names = sorted(x["equipment_name"] for x in t["equipment"])
    assert names == ["CH-1", "MRI-1"]  # mechanical's and utilities' equipment, each once


def test_changed_since_follows_the_meters(m):
    db = m["db"]
    _go(m, "spatial", "Building A")
    _go(m, "utilities", "Building A")
    state = lambda: next(b for b in pub.publish_status(db).buildings if b.name == "Building A")  # noqa: E731
    assert state().utilities.status == "current"
    assert ops.meter_link(db, m["plain"], "meters", m["a"], commit=True).ok
    assert (state().utilities.status, state().spatial.status) == ("changed", "current")
    assert _totals(m)["Building A", "water"] == ("none", [None])  # the store is as published
    _go(m, "utilities", "Building A")
    assert _totals(m)["Building A", "water"] == ("total", ["M-1"])
    assert ops.set_meter_identifier(db, m["gas"], "meter-id", "OWN-G-0007", commit=True).ok
    assert state().utilities.status == "changed"


def test_a_generation_meter_says_so_and_changes_no_total(m):
    db, tables = m["db"], m["store"].tables
    solar = _ok(
        ops.add_equipment(db, "EM-PV", "brick:Electrical_Meter", located_in=m["b"], commit=True)
    )
    assert ops.meter_link(db, solar, "meters", m["b"], commit=True).ok
    for area in ("spatial", "utilities"):
        _go(m, area, "Building B")
    totals = [dict(r) for r in tables["building_total"]]
    counted = {r["meter_name"]: r["counted_in_total"] for r in tables["meter_measures"]}
    assert not any(r["is_generation"] for r in tables["meter"])

    assert ops.set_meter_generation(db, solar, True, commit=True).ok
    (b,) = [b for b in pub.publish_status(db).buildings if b.name == "Building B"]
    assert b.utilities.status == "changed" and b.spatial.status == "current"
    _go(m, "utilities", "Building B")
    assert [r["meter_name"] for r in tables["meter"] if r["is_generation"]] == ["EM-PV"]

    def said(rows):  # all but the number of the publish itself
        return [{k: v for k, v in r.items() if k != "publish_no"} for r in rows]

    assert said(tables["building_total"]) == said(totals)
    assert {r["meter_name"]: r["counted_in_total"] for r in tables["meter_measures"]} == counted


def test_totals_leave_out_submeters_and_say_when_there_is_no_total():
    def meter(i, utility="electricity", parent=None, building="B"):
        return {
            "meter_id": i,
            "meter_name": i,
            "utility": utility,
            "parent_meter_id": parent,
            "building_id": building,
        }

    def measures(i, thing, kind="building", building=None):
        return {
            "meter_id": i,
            "measured_id": thing,
            "measured_kind": kind,
            "building_id": building or thing,
        }

    meters = [
        meter("TOP"),
        meter("MID", parent="TOP"),
        meter("LOW", parent="MID"),
        meter("W", "water"),
        meter("S", "steam"),
    ]
    rows = pu.totals(
        meters,
        [
            measures("TOP", "B"),
            measures("LOW", "B"),  # under TOP, two levels down: not summed again
            measures("MID", "F1", "floor", "B"),
            measures("W", "R1", "room", "B"),
        ],
        {"B": ("0042", "Bldg", 9), "C": (None, "Other", 10)},
    )
    got = {r["utility"]: (r["status"], r["meter_id"], r["publish_no"]) for r in rows}
    assert got == {
        "electricity": ("total", "TOP", 9),
        "water": ("partial", "W", 9),
        "steam": ("none", None, 9),
    }
    assert {r["building_id"] for r in rows} == {"B"} and all(r["share"] is None for r in rows)


@pytest.mark.skipif(not CLICKHOUSE_URL, reason="PLENUM_TEST_CLICKHOUSE_URL not set")
def test_utilities_against_a_real_clickhouse(m):
    """The utilities tables on a real server: made, loaded, read back."""
    from urllib.parse import urlparse

    from plenum.publish import clickhouse, design

    u = urlparse(CLICKHOUSE_URL)
    database = u.path.strip("/") or "plenum_test"
    store = clickhouse.ClickHouseStore.connect(
        u.hostname, u.port or 8123, u.username or "default", u.password or "", database
    )
    store.client.command(f"CREATE DATABASE IF NOT EXISTS `{database}`")
    for t in design.TABLES:
        store.client.command(f"DROP TABLE IF EXISTS `{database}`.`{t.name}`")
    m["store"] = store
    _go(m, "spatial", "Building A")
    _go(m, "utilities", "Building A")
    q = store.client.query
    assert q(
        f"SELECT meter_name, utility, is_virtual, parent_meter_name FROM `{database}`.meter "
        "WHERE account_number = '4455667788' ORDER BY 1"
    ).result_rows == [
        ("EM-F1", "electricity", True, "EM-MAIN"),
        ("EM-MAIN", "electricity", False, None),
    ]
    assert q(
        f"SELECT utility, status, meter_name FROM `{database}`.building_total "
        "WHERE building_name = 'Building A' ORDER BY 1"
    ).result_rows == [
        ("chilled water", "partial", "CHWM-1"),
        ("electricity", "total", "EM-MAIN"),
        ("natural gas", "shared", "GM-1"),
        ("water", "none", None),
    ]
    assert q(
        f"SELECT count() FROM `{database}`.meter_measures WHERE share IS NULL"
    ).result_rows == [(6,)]
    store.close()


# --- 0.14.3: the building meter is the total; a second meter on it is named


def _row(i, parent=None, typed=False, utility="electricity"):
    return {
        "meter_id": i,
        "meter_name": i,
        "utility": utility,
        "parent_meter_id": parent,
        "building_id": "B",
        "is_building_meter": typed,
    }


def _on(i, thing="B"):
    return {"meter_id": i, "measured_id": thing, "measured_kind": "building", "building_id": thing}


_PUBLISHED = {"B": ("0042", "Bldg", 9)}


def _summed(meters, measures):
    return [r["meter_id"] for r in pu.totals(meters, measures, _PUBLISHED)]


def test_two_meters_on_one_building_are_added_until_one_is_the_building_meter():
    """A utility company's meter and the owner's own, both set to measure the
    building, neither under the other: the case that would have read double."""
    both = [_on("UTIL"), _on("OWN")]
    assert _summed([_row("UTIL"), _row("OWN")], both) == ["OWN", "UTIL"]  # added: nothing says not
    # typed as the building meter, the owner's is the total, wherever it sits
    assert _summed([_row("UTIL"), _row("OWN", typed=True)], both) == ["OWN"]
    assert _summed([_row("UTIL"), _row("OWN", parent="UTIL", typed=True)], both) == ["OWN"]
    assert _summed([_row("UTIL", typed=True), _row("OWN", parent="UTIL")], both) == ["UTIL"]
    # one under the other with no type: the top one, as before
    assert _summed([_row("UTIL"), _row("OWN", parent="UTIL")], both) == ["UTIL"]
    # two building meters are two services: added; one under the other is not
    two = [_row("A", typed=True), _row("B2", typed=True)]
    assert _summed(two, [_on("A"), _on("B2")]) == ["A", "B2"]
    stacked = [_row("A", typed=True), _row("B2", parent="A", typed=True)]
    assert _summed(stacked, [_on("A"), _on("B2")]) == ["A"]
    # a row kept from before 0.14.3 has no is_building_meter and reads as before
    old = [{k: v for k, v in _row(i).items() if k != "is_building_meter"} for i in ("UTIL", "OWN")]
    assert _summed(old, both) == ["OWN", "UTIL"]


def test_a_meter_left_out_of_the_total_names_the_one_read_in_its_place():
    meters = [_row("UTIL"), _row("OWN", parent="UTIL", typed=True), _row("SUB", parent="OWN")]
    left = pu.not_counted(meters, [_on("UTIL"), _on("OWN"), _on("SUB", "F1")], _PUBLISHED)
    assert left == {("UTIL", "B"): ("OWN", "OWN")}
    # two added meters and a third on neither's line: it is neither's
    meters = [_row("A", typed=True), _row("B2", typed=True), _row("X"), _row("Y", parent="A")]
    left = pu.not_counted(meters, [_on(i) for i in ("A", "B2", "X", "Y")], _PUBLISHED)
    assert left == {("X", "B"): (None, None), ("Y", "B"): ("A", "A")}
    # a building whose utilities area is not published forms no total
    assert pu.not_counted(meters, [_on("A", "C"), _on("X", "C")], _PUBLISHED) == {}


def test_the_store_says_which_meter_is_counted(m):
    """Building A gets the utility company's meter above EM-MAIN, both on the
    building. EM-MAIN is typed Building Electrical Meter, so it stays the total."""
    db, t = m["db"], m["store"].tables
    util = _ok(
        ops.add_equipment(
            db, "EM-UTILITY", "brick:Electrical_Meter", located_in=m["a"], commit=True
        )
    )
    assert ops.meter_link(db, util, "hasSubMeter", m["main"], commit=True).ok
    assert ops.meter_link(db, util, "meters", m["a"], commit=True).ok
    _go(m, "spatial", "Building A")
    _go(m, "utilities", "Building A")
    assert _totals(m)["Building A", "electricity"] == ("total", ["EM-MAIN"])
    meters = {x["meter_name"]: x for x in t["meter"]}
    assert (meters["EM-MAIN"]["is_building_meter"], meters["EM-UTILITY"]["is_building_meter"]) == (
        True,
        False,
    )
    rows = {(x["meter_name"], x["measured_name"]): x for x in t["meter_measures"]}
    main, top = rows["EM-MAIN", "Building A"], rows["EM-UTILITY", "Building A"]
    assert (main["counted_in_total"], main["total_meter_name"]) == (True, None)
    assert (top["counted_in_total"], top["total_meter_name"]) == (False, "EM-MAIN")
    assert top["total_meter_id"] == m["main"]
    # a floor, a room, an equipment: no building total is formed from the row
    assert rows["EM-F1", "Floor 1"]["counted_in_total"] is None
    # Building B's utilities area is not published: GM-1's row for it says nothing
    assert rows["GM-1", "Building A"]["counted_in_total"] is True
    other = rows.get(("GM-1", "Building B"))
    assert other is None or other["counted_in_total"] is None
    # nothing here adds two meters, so the Publish page has nothing to say
    assert pub.publish_status(db).added == []
    spare = _ok(
        ops.add_equipment(
            db, "EM-SECOND", "brick:Building_Electrical_Meter", located_in=m["a"], commit=True
        )
    )
    assert ops.meter_link(db, spare, "meters", m["a"], commit=True).ok
    assert pub.publish_status(db).added == ["Building A, Electrical: EM-MAIN + EM-SECOND"]


def test_the_new_columns_make_a_published_building_read_as_changed():
    from plenum.publish import design

    assert design.AREA_VERSION["utilities"] == 2 and design.DESIGN_VERSION >= 4
    names = {c.name for c in design.BY_NAME["meter_measures"].columns}
    assert {"counted_in_total", "total_meter_id", "total_meter_name"} <= names
    assert "is_building_meter" in {c.name for c in design.BY_NAME["meter"].columns}
