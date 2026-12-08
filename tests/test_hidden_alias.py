"""Hidden buildings and a building's other names (0.13.1)."""

from pathlib import Path

import pytest

from plenum import ops

EX = Path(__file__).parent.parent / "examples"
BUILDINGS = (EX / "archibus-buildings-sample.csv", EX / "mappings" / "archibus-buildings.toml")


def _one(conn, sql, *params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
    conn.rollback()
    return row


def _names(conn, **kw):
    t = ops.tree(conn, depth=1, attributes=False, **kw)
    return {r.name: sorted(c.name for c in r.children) for r in t.roots}


@pytest.fixture
def loaded(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    return db


# --- hide and show ---------------------------------------------------------


def test_hide_is_dry_run_by_default(loaded):
    dry = ops.set_hidden(loaded, "Example Parking Structure")
    assert not dry.committed and dry.before == {"hidden": False} and dry.after == {"hidden": True}
    assert "Example Parking Structure" in _names(loaded)["NORTH"]


def test_a_hidden_building_is_out_of_the_tree_but_still_in_the_model(loaded):
    r = ops.set_hidden(loaded, "Example Parking Structure", by="sam", commit=True)
    assert r.committed and r.action == "hide" and r.target.curie == "rec:Building"
    assert _names(loaded)["NORTH"] == ["Example Medical Building"]
    # asked for, it is there, and says so
    with_hidden = ops.tree(loaded, root="NORTH", depth=1, attributes=False, hidden=True).roots[0]
    parking = next(c for c in with_hidden.children if c.name == "Example Parking Structure")
    assert parking.hidden and parking.hidden_set
    assert not with_hidden.hidden and with_hidden.hidden_children == 1
    # the site counts what is in view; nothing was removed
    shown = ops.tree(loaded, root="NORTH", depth=0, attributes=False).roots[0]
    assert shown.child_count == 1 and shown.hidden_children == 1
    assert _one(loaded, "select origin from entity where name = 'Example Parking Structure'") == (
        "source",
    )
    assert ops.removed(loaded).removed == []
    # the edit is on the record
    action, by = _one(
        loaded,
        "select action, edited_by from operator_edit where entity_id = %s order by id desc",
        r.target.id,
    )
    assert (action, by) == ("hide", "sam")


def test_naming_a_hidden_building_still_finds_it(loaded):
    ops.set_hidden(loaded, "Example Parking Structure", commit=True)
    t = ops.tree(loaded, root="Example Parking Structure", depth=0, attributes=False)
    assert [n.name for n in t.roots] == ["Example Parking Structure"] and t.roots[0].hidden
    # and it can still be edited by name
    assert ops.rename(loaded, "Example Parking Structure", "North Garage").ok


def test_a_site_follows_its_buildings(loaded):
    assert "SOUTH" in _names(loaded)
    ops.set_hidden(loaded, "Example Clinic South", commit=True)
    assert "SOUTH" not in _names(loaded)  # its only building is hidden
    assert "SOUTH" in _names(loaded, hidden=True)
    listed = ops.hidden(loaded)
    assert [s.name for s in listed.hidden] == ["Example Clinic South"]
    assert [s.name for s in listed.sites] == ["SOUTH"]
    # one of two hidden: the site stays
    ops.set_hidden(loaded, "Example Parking Structure", commit=True)
    assert "NORTH" in _names(loaded)
    # showing the building brings the site back
    r = ops.set_hidden(loaded, "Example Clinic South", hidden=False, commit=True)
    assert r.action == "show" and "SOUTH" in _names(loaded)
    assert ops.hidden(loaded).sites == []


def test_a_new_site_with_no_building_is_not_hidden(loaded):
    ops.create(loaded, "West Campus", "rec:Site", commit=True)
    assert "West Campus" in _names(loaded)


def test_only_a_building_is_hidden(loaded):
    r = ops.set_hidden(loaded, "NORTH", commit=True)
    assert not r.committed and "only a building" in r.problems[0]
    assert not ops.set_hidden(loaded, "Example Clinic South", hidden=False).ok  # not hidden
    ops.set_hidden(loaded, "Example Clinic South", commit=True)
    assert ops.set_hidden(loaded, "Example Clinic South").problems == ["already hidden"]


def test_what_is_under_a_hidden_building_is_hidden_with_it(loaded):
    ops.create(loaded, "Level 1", "rec:Level", parent="Example Clinic South", commit=True)
    ops.set_hidden(loaded, "Example Clinic South", commit=True)
    level = ops.tree(loaded, root="Level 1", depth=0, attributes=False).roots[0]
    assert level.hidden and not level.hidden_set


def test_a_load_can_hide_the_buildings_it_makes(db):
    # one building is there already, shown
    ops.create(db, "NORTH", "rec:Site", commit=True)
    ops.link(db, "NORTH", "archibus", "NORTH", commit=True)
    ops.create(db, "Example Medical Building", "rec:Building", parent="NORTH", commit=True)
    ops.link(db, "Example Medical Building", "archibus", "1001", commit=True)

    dry = ops.load_locations(db, *BUILDINGS, hidden=True)
    assert not dry.committed and dry.hidden >= 3
    assert _one(db, "select count(*) from location where hidden") == (0,)

    r = ops.load_locations(db, *BUILDINGS, hidden=True, commit=True)
    assert r.committed and r.hidden == dry.hidden
    assert any("hidden" in n for n in r.notes)
    # the building that was there keeps its setting; its site stays with it
    assert _names(db) == {"NORTH": ["Example Medical Building"]}
    everything = _names(db, hidden=True)
    assert "Example Parking Structure" in everything["NORTH"] and "SOUTH" in everything
    # a second load makes nothing, so hides nothing
    assert ops.load_locations(db, *BUILDINGS, hidden=True, commit=True).hidden == 0
    # and without the option a load leaves buildings shown
    assert _one(db, "select count(*) from location where hidden") == (r.hidden,)


def test_a_plain_load_hides_nothing(loaded):
    assert _one(loaded, "select count(*) from location where hidden") == (0,)


# --- a building's other names ----------------------------------------------


def test_alias_is_added_matched_and_removed(loaded):
    dry = ops.add_alias(loaded, "Example Medical Building", "EMB")
    assert not dry.committed and dry.after == {"aliases": ["EMB"]}

    r = ops.add_alias(loaded, "Example Medical Building", "  EMB ", by="sam", commit=True)
    assert r.committed and r.after == {"aliases": ["EMB"]}
    ops.add_alias(loaded, "1001", "Block 9", commit=True)  # by its source code
    node = ops.tree(loaded, root="Example Medical Building", depth=0).roots[0]
    assert node.aliases == ["EMB", "Block 9"] and node.name == "Example Medical Building"

    # an alias finds the building wherever a name is taken, in any case
    assert ops.tree(loaded, root="emb", depth=0, attributes=False).roots[0].id == node.id
    assert ops.set_hidden(loaded, "block 9").target.id == node.id
    assert ops.create(loaded, "Level 1", "rec:Level", parent="EMB").ok

    gone = ops.remove_alias(loaded, "Example Medical Building", "emb", commit=True)
    assert gone.committed and gone.after == {"aliases": ["Block 9"]}
    assert ops.tree(loaded, root="EMB", depth=0, attributes=False).roots == []
    assert _one(
        loaded,
        "select array_agg(action order by id) from operator_edit where entity_id = %s",
        node.id,
    ) == (["add_alias", "add_alias", "remove_alias"],)


def test_alias_refusals(loaded):
    ops.add_alias(loaded, "Example Medical Building", "EMB", commit=True)
    again = ops.add_alias(loaded, "Example Medical Building", "emb", commit=True)
    assert not again.committed and "already has the alias" in again.problems[0]
    same = ops.add_alias(loaded, "Example Medical Building", "example medical building")
    assert "is its name already" in same.problems[0]
    assert ops.add_alias(loaded, "Example Medical Building", "   ").problems == ["alias is empty"]
    site = ops.add_alias(loaded, "NORTH", "North Campus", commit=True)
    assert not site.committed
    assert "only a building, an equipment or a meter takes an alias" in site.problems[0]
    assert ops.remove_alias(loaded, "Example Medical Building", "nope").problems == [
        "no alias 'nope'"
    ]


def test_an_alias_two_buildings_share_is_said_and_then_refused_not_guessed(loaded):
    ops.add_alias(loaded, "Example Medical Building", "Annex", commit=True)
    r = ops.add_alias(loaded, "Example Parking Structure", "Annex", commit=True)
    assert r.committed and "Example Medical Building" in r.notes[0]
    with pytest.raises(ValueError, match="matches 2"):
        ops.set_hidden(loaded, "Annex")
    loaded.rollback()


def test_alias_goes_with_the_building_and_into_the_brick_export(loaded):
    from rdflib import SKOS, Literal

    from plenum.export.brick import export_graph

    ops.add_alias(loaded, "Example Medical Building", "EMB", commit=True)
    g = export_graph(loaded, "https://example.org/site")
    assert (None, SKOS.altLabel, Literal("EMB")) in g
    loaded.rollback()
    # hidden is a screen setting: it is not in the graph
    ops.set_hidden(loaded, "Example Medical Building", commit=True)
    assert "hidden" not in export_graph(loaded, "https://example.org/site").serialize(
        format="turtle"
    )
    loaded.rollback()
    ops.remove(loaded, "Example Medical Building", commit=True)
    assert _one(loaded, "select count(*) from alt_name") == (1,)  # kept with the kept entity


# --- the routes and the tools ----------------------------------------------


def test_routes(loaded):
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    client = signed_in(build_app(TEST_URL))
    edit = {"action": "hide", "target": "Example Parking Structure", "commit": True}
    assert client.post("/api/edit", json=edit).json()["committed"]
    north = client.get("/api/tree", params={"root": "NORTH", "depth": 1}).json()["roots"][0]
    assert [c["name"] for c in north["children"]] == ["Example Medical Building"]
    assert north["hidden_children"] == 1
    north = client.get("/api/tree", params={"root": "NORTH", "depth": 1, "hidden": True}).json()[
        "roots"
    ][0]
    assert {c["name"]: c["hidden"] for c in north["children"]} == {
        "Example Medical Building": False,
        "Example Parking Structure": True,
    }
    assert [h["name"] for h in client.get("/api/hidden").json()["hidden"]] == [
        "Example Parking Structure"
    ]
    assert client.post("/api/edit", json={**edit, "action": "show"}).json()["committed"]

    add = {"action": "add_alias", "target": "1001", "alias": "EMB", "commit": True}
    assert client.post("/api/edit", json=add).json()["after"] == {"aliases": ["EMB"]}
    assert client.get("/api/tree", params={"root": "EMB", "depth": 0}).json()["roots"][0][
        "aliases"
    ] == ["EMB"]
    off = client.post("/api/edit", json={**add, "action": "remove_alias"}).json()
    assert off["committed"] and off["after"] == {"aliases": []}

    # a viewer reads and cannot change
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.get("/api/hidden").status_code == 200
    assert viewer.post("/api/edit", json=edit).status_code == 403


def test_the_tree_has_help_that_says_what_hidden_means(db):
    listed = ops.help()
    assert ("spatial", "Spatial") in [(t.topic, t.title) for t in listed.topics]
    text = ops.help("spatial").text
    assert "Show hidden" in text and "Alias" in text and "published like any other" in text


def test_the_tools_are_there_and_gated_like_any_build(loaded):
    import json

    import anyio

    from plenum.mcp_server import build_server
    from tests.conftest import TEST_URL

    async def call(name, args):
        from mcp import Client

        async with Client(build_server(TEST_URL, gate_builds=True)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            return await c.call_tool(name, args), tools

    def payload(result):
        return result.structured_content or json.loads(result.content[0].text)

    hide = {"target": "Example Parking Structure"}
    r, tools = anyio.run(lambda: call("set_hidden", hide))
    assert {"set_hidden", "hidden_locations", "add_alias", "remove_alias"} <= set(tools)
    assert tools["hidden_locations"].annotations.read_only_hint
    assert not tools["set_hidden"].annotations.read_only_hint
    assert not r.is_error and payload(r)["after"] == {"hidden": True}  # the dry run is shown
    r, _ = anyio.run(lambda: call("set_hidden", {**hide, "commit": True}))
    assert r.is_error and "builds over MCP are turned off" in r.content[0].text
    r, _ = anyio.run(lambda: call("add_alias", {**hide, "alias": "Garage", "commit": True}))
    assert r.is_error

    ops.set_mcp_builds(loaded, True)
    r, _ = anyio.run(lambda: call("set_hidden", {**hide, "commit": True}))
    assert payload(r)["committed"]
    r, _ = anyio.run(lambda: call("add_alias", {**hide, "alias": "Garage", "commit": True}))
    assert payload(r)["after"] == {"aliases": ["Garage"]}
    r, _ = anyio.run(lambda: call("tree", {"root": "NORTH", "depth": 1, "attributes": False}))
    north = payload(r)["roots"][0]
    assert [c["name"] for c in north["children"]] == ["Example Medical Building"]
    assert north["hidden_children"] == 1
    r, _ = anyio.run(lambda: call("tree", {"root": "garage", "depth": 0}))
    assert payload(r)["roots"][0]["hidden"]  # named, it is found
    r, _ = anyio.run(lambda: call("hidden_locations", {}))
    assert [h["name"] for h in payload(r)["hidden"]] == ["Example Parking Structure"]
