"""The HTTP API is a front on ops: same results, dry-run default, errors as 400."""

from importlib import resources
from pathlib import Path

from plenum import ops
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in

EX = Path(__file__).parent.parent / "examples"
BUILDINGS = (
    str(EX / "archibus-buildings-sample.csv"),
    str(EX / "mappings/archibus-buildings.toml"),
)
ROOMS = (str(EX / "archibus-rooms-sample.csv"), str(EX / "mappings/archibus-rooms.toml"))


def test_read_routes(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    ops.load_locations(db, *ROOMS, commit=True)
    c = signed_in(build_app(TEST_URL))
    assert c.get("/api/status").json()["roots"] == 4
    t = c.get("/api/tree", params={"root": "NORTH", "depth": 1}).json()
    assert t["roots"][0]["identifiers"]["archibus"] == "NORTH"
    comp = c.get("/api/completeness", params={"site": "NORTH"}).json()
    assert comp["passes"] is True and comp["checks"][0]["count"]["population"] > 0
    assert c.get("/api/completeness", params={"site": "NOPE"}).status_code == 400
    assert c.get("/api/tree", params={"root": "NOPE"}).status_code == 400
    assert {x["code"] for x in c.get("/api/checks").json()} >= {"room_without_level"}
    assert len(c.get("/api/load-runs").json()["runs"]) == 2
    assert "exam_room" in {s["code"] for s in c.get("/api/vocabulary").json()["space_types"]}


def test_onboarding_flow_over_http(db):
    c = signed_in(build_app(TEST_URL))
    insp = c.get("/api/inspect", params={"file": ROOMS[0]}).json()
    assert insp["skip_rows"] == 2 and insp["presets"][0]["name"] == "archibus-rooms"
    body = {"file": ROOMS[0], "scope": "web", "source_system": "archibus"}
    p = c.post("/api/propose-mapping", json=body).json()
    assert p["columns"]["gap"] == 3
    for col in p["unclassified_columns"]:
        r = c.post(
            "/api/propose",
            json={
                "scope": "web",
                "kind": "column_role",
                "subject": {"column": col["name"]},
                "proposed": {"role": "attribute"},
            },
        )
        assert r.status_code == 200
    assert c.get("/api/scopes").json()["scopes"][0]["scope"] == "web"
    for g in c.get("/api/proposals/web").json()["groups"]:
        dec = "reject" if g["kind"] == "mapping_preset" else "accept"
        d = c.post(
            "/api/decide", json={"decision": dec, "group_key": g["group_key"], "scope": "web"}
        )
        assert d.json()["decided"] >= 1
    build = {"scope": "web", "name": "web-rooms", "source_system": "archibus", "file": ROOMS[0]}
    dry = c.post("/api/build-mapping", json=build).json()
    assert dry["saved"] is False and dry["problems"] == []
    wet = c.post("/api/build-mapping", json={**build, "commit": True}).json()
    assert wet["saved"] is True
    ops.load_locations(db, *BUILDINGS, commit=True)
    load = c.post("/api/load-locations", json={"file": ROOMS[0], "mapping": "web-rooms"}).json()
    # 16 new levels and rooms; the 2 existing buildings are *updated*, because the
    # builder placed "Academic or Clinical" (constant within a building) on them
    assert load["committed"] is False and load["created"] == 16
    assert load["updated"] + load["unchanged"] == 2
    bad = c.post("/api/load-locations", json={"file": "/no/such.csv"})
    assert bad.status_code == 400 and "FileNotFoundError" in bad.json()["detail"]


def test_spa_served_when_built(db):
    c = signed_in(build_app(TEST_URL))
    if (resources.files("plenum") / "ui_dist").is_dir():
        r = c.get("/tree")
        assert r.status_code == 200 and '<div id="root">' in r.text
    else:
        assert c.get("/").json()["ui"].startswith("not built")


def test_upload_then_inspect(db, tmp_path, monkeypatch):
    monkeypatch.setenv("PLENUM_UPLOAD_DIR", str(tmp_path / "up"))
    c = signed_in(build_app(TEST_URL))
    assert c.get("/api/uploads").json()["files"] == []
    with open(ROOMS[0], "rb") as fh:
        r = c.post("/api/upload", files={"file": ("my rooms (v2).csv", fh, "text/csv")})
    assert r.status_code == 200
    up = r.json()
    assert up["name"] == "my_rooms_v2_.csv" and up["path"].startswith(str(tmp_path / "up"))
    with open(ROOMS[0], "rb") as fh:
        again = c.post("/api/upload", files={"file": ("my rooms (v2).csv", fh, "text/csv")}).json()
    assert again["name"] == "my_rooms_v2_-2.csv"  # never overwrites
    names = [f["name"] for f in c.get("/api/uploads").json()["files"]]
    assert set(names) == {"my_rooms_v2_.csv", "my_rooms_v2_-2.csv"}
    insp = c.get("/api/inspect", params={"file": up["path"]}).json()
    assert insp["rows"] == 15 and insp["presets"][0]["name"] == "archibus-rooms"


def test_edit_routes(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    c = signed_in(build_app(TEST_URL))
    dry = c.post("/api/edit", json={"action": "rename", "target": "NORTH", "name": "North"}).json()
    assert dry["committed"] is False and dry["after"] == {"name": "North"}
    wet = c.post(
        "/api/edit", json={"action": "rename", "target": "NORTH", "name": "North", "commit": True}
    ).json()
    assert wet["committed"] is True
    node = c.get("/api/tree", params={"root": "NORTH", "depth": 0}).json()["roots"][0]
    assert node["name"] == "North" and node["name_origin"] == "operator"
    assert node["sources"]["archibus"]["name"] == "NORTH" and node["edits"][0]["action"] == "rename"
    assert node["edits"][0]["edited_by"] == "test-admin"  # the signed-in user, not "screen" (0.5.6)
    r = c.post("/api/edit", json={"action": "remove", "target": "SOUTH", "commit": True}).json()
    assert r["after"] == {"origin": "operator-removed"}
    assert [x["name"] for x in c.get("/api/removed").json()["removed"]] == ["SOUTH"]
    assert (
        c.post("/api/edit", json={"action": "rename", "target": "NOPE", "name": "x"}).status_code
        == 400
    )
    assert c.post("/api/edit", json={"action": "explode", "target": "NORTH"}).status_code == 400


def test_connections_routes(db):
    from plenum.connectors.base import DiscoveredPoint

    c = signed_in(build_app(TEST_URL))
    r = c.post("/api/nodes", json={"code": "n1", "label": "Node 1", "host": "192.0.2.5"}).json()
    assert r["committed"] and r["after"]["source"] == "volttron:n1"
    assert c.get("/api/nodes").json()["nodes"][0]["code"] == "n1"
    export = str(EX / "bacnet-device-table-sample.csv")
    dry = c.post(
        "/api/connections/import", json={"node": "n1", "file": export, "prefix": "c/b"}
    ).json()
    assert dry["created"] == 7 and not dry["committed"]
    wet = c.post(
        "/api/connections/import",
        json={"node": "n1", "file": export, "prefix": "c/b", "commit": True},
    ).json()
    assert wet["committed"]
    conns = c.get("/api/connections", params={"node": "n1"}).json()["connections"]
    assert len(conns) == 7
    vav = next(x for x in conns if x["label"] == "VAV_201")
    vfd = next(x for x in conns if x["label"] == "AH_1_SF_VFD")
    assert vfd["route_unknown"]
    fixed = c.put(
        f"/api/connections/{vfd['id']}",
        json={"address": "bacnet://192.0.2.41/201101?dnet=2010&dadr=03"},
    ).json()
    assert fixed["after"]["address"] == "bacnet://192.0.2.41/201101?dnet=2010&dadr=03"
    assert (
        c.put(f"/api/connections/{vav['id']}", json={"group": "TU"}).json()["after"]["group"]
        == "TU"
    )
    prof = c.post(
        "/api/tuning", json={"kind": "bacnet", "name": "30 s", "interval_s": 30, "use_cov": True}
    ).json()
    assert prof["committed"]
    assert c.get("/api/tuning", params={"kind": "bacnet"}).json()["profiles"][0]["name"] == "30 s"
    tuned = c.put(f"/api/connections/{vav['id']}", json={"tuning": "30 s"}).json()
    assert tuned["after"]["tuning_id"] == prof["id"]
    bulk = c.post(
        "/api/tuning/assign", json={"connections": [vav["id"]], "profile": "1 min"}
    ).json()
    assert bulk["after"]["assigned"] == 1
    # a learn stored by ops (no device here), then shown and bound over HTTP
    ops.learn(
        db,
        "VAV_201",
        [DiscoveredPoint("analogInput,1", "1", "ZN-T", "number", "degF")],
        commit=True,
    )
    pts = c.get(f"/api/connections/{vav['id']}/points").json()["points"]
    assert pts[0]["name"] == "ZN-T" and pts[0]["bound_to"] is None
    site = c.post("/api/edit", json={"action": "create", "name": "S", "commit": True}).json()
    eq = c.post(
        "/api/edit",
        json={
            "action": "create_equipment",
            "name": "VAV-201",
            "location": site["target"]["id"],
            "connection": "VAV_201",
            "commit": True,
        },
    ).json()
    assert eq["committed"] and eq["target"]["curie"] == "brick:Equipment"
    b = c.post(
        "/api/edit",
        json={
            "action": "bind",
            "point": pts[0]["id"],
            "target": eq["target"]["id"],
            "commit": True,
        },
    ).json()
    assert b["committed"] and b["points"][0]["external_id"] == "c/b/VAV_201/ZN-T"
    # the tree shows the equipment under the site and the point under the equipment
    t = c.get("/api/tree", params={"root": site["target"]["id"], "depth": 2}).json()["roots"][0]
    assert t["child_count"] == 1 and t["children"][0]["kind"] == "equipment"
    assert t["children"][0]["connection"]["label"] == "VAV_201"
    pt = t["children"][0]["children"][0]
    assert pt["kind"] == "point" and pt["point"]["topic"] == "c/b/VAV_201/ZN-T"
    u = c.post("/api/edit", json={"action": "unbind", "point": pt["id"], "commit": True}).json()
    assert u["committed"]
    cfg = c.post("/api/nodes/n1/export-config", json={}).json()
    assert cfg["node"] == "n1" and "push.sh" in cfg["script"]
    gone = c.delete(f"/api/connections/{vfd['id']}").json()
    assert gone["committed"] and gone["before"]["label"] == "AH_1_SF_VFD"
    assert all(x["label"] != "AH_1_SF_VFD" for x in c.get("/api/connections").json()["connections"])


def test_ping_route_is_an_operators_and_writes_nothing(db):
    app = build_app(TEST_URL)
    c = signed_in(app, "operator")
    r = c.post("/api/connections/ping", json={"connections": ["no-such-device"]}).json()
    assert r["requested"] == 1 and r["failed"] == 1 and not r["results"][0]["ok"]
    assert c.post("/api/connections/ping", json={"connections": []}).json()["problems"]
    viewer = signed_in(app, "viewer")
    assert viewer.post("/api/connections/ping", json={"connections": ["x"]}).status_code == 403


def test_modbus_routes_and_roles(db):
    app = build_app(TEST_URL)
    c = signed_in(app, "operator")
    assert ops.register_node(db, "n1", commit=True).ok
    r = ops.add_connection(db, "n1", "modbus", "MTR", "127.0.0.1:1/1", "c/b/MTR", commit=True)
    body = {"name": "Volts", "table": "holding_register", "address": 100, "data_type": "float"}
    made = c.post(f"/api/connections/{r.id}/modbus/points", json=body).json()
    assert made["committed"] and made["after"]["register"] == "Volts"
    pts = c.get(f"/api/connections/{r.id}/modbus/points").json()["points"]
    assert pts[0]["name"] == "Volts" and pts[0]["value"] is None  # not live
    read = c.post(f"/api/connections/{r.id}/modbus/read", json={**body, "timeout_s": 0.5}).json()
    assert read["problems"]  # nothing listens on port 1; said, not raised
    viewer = signed_in(app, "viewer")
    assert viewer.get(f"/api/connections/{r.id}/modbus/points").status_code == 200
    assert viewer.post(f"/api/connections/{r.id}/modbus/read", json=body).status_code == 403
    assert viewer.post(f"/api/connections/{r.id}/modbus/points", json=body).status_code == 403
    gone = c.delete(f"/api/connections/{r.id}/modbus/points/{made['id']}").json()
    assert gone["committed"]
