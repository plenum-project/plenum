"""0.15.0: a wiki page per building — conventions, history and quirks, in
words; saved as revisions; published as its own area by a person."""

import json
import re
from pathlib import Path

import pytest

from plenum import ops
from plenum.cli import main
from plenum.ops import publish as pub
from plenum.ops.wiki import MAX_CHARS
from plenum.publish import design
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in
from tests.test_publish import FakeStore, model  # noqa: F401  (fixture)

PAGE = """## Conventions

Boxes on the BMS are named VAV- and a number. The drawings add the building number.

## Quirks

- No cooling towers.
"""


def _one(db, sql, *params):
    with db.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _state(db, name="Building 1"):
    return next(b for b in pub.publish_status(db).buildings if b.name == name)


# --- the page ---------------------------------------------------------------


def test_a_page_is_saved_read_and_every_save_is_kept(model):  # noqa: F811
    db = model
    none = ops.wiki(db, "Building 1")
    assert none.ok and none.text is None and none.history == [] and none.code == "B1"

    dry = ops.set_wiki(db, "Building 1", PAGE)
    assert dry.ok and not dry.committed and dry.changed
    assert dry.before == {"revision": None, "chars": 0}
    assert dry.after == {"revision": 1, "chars": len(PAGE.strip())}
    assert ops.wiki(db, "Building 1").text is None  # a dry run saved nothing

    r = ops.set_wiki(db, "B1", PAGE, by="sam", note="first page", commit=True)  # by its code
    assert r.committed and r.target.name == "Building 1"
    assert any("not published by this" in n for n in r.notes)
    page = ops.wiki(db, "Building 1")
    assert page.text == PAGE.strip() and page.revision == page.current_revision == 1
    assert page.updated_by == "sam"
    assert [(h.revision, h.saved_by, h.note) for h in page.history] == [(1, "sam", "first page")]

    # the same text again is not a save
    same = ops.set_wiki(db, "Building 1", PAGE + "\n\n", commit=True)
    assert same.ok and not same.committed and not same.changed
    assert "already says this" in same.notes[0]

    more = PAGE + "\n## History\n\nThe plant was converted to heat recovery.\n"
    assert ops.set_wiki(db, "Building 1", more, by="ana", commit=True).after["revision"] == 2
    page = ops.wiki(db, "Building 1")
    assert page.revision == 2 and page.updated_by == "ana" and "heat recovery" in page.text
    assert [h.revision for h in page.history] == [2, 1]  # newest first
    old = ops.wiki(db, "Building 1", revision=1)
    assert old.text == PAGE.strip() and old.revision == 1 and old.current_revision == 2
    assert "no revision 9" in ops.wiki(db, "Building 1", revision=9).problems[0]


def test_an_emptied_page_is_taken_down_and_can_be_brought_back(model):  # noqa: F811
    db = model
    assert (
        "has no wiki page, and the text is empty"
        in ops.set_wiki(db, "Building 1", "  ").problems[0]
    )
    ops.set_wiki(db, "Building 1", PAGE, commit=True)
    gone = ops.set_wiki(db, "Building 1", "", by="sam", commit=True)
    assert gone.committed and gone.after == {"revision": None, "chars": 0}
    assert any("taken down" in n for n in gone.notes)
    page = ops.wiki(db, "Building 1")
    assert page.text is None and page.current_revision is None
    assert [(h.revision, h.chars) for h in page.history] == [(2, 0), (1, len(PAGE.strip()))]
    # what was written is still there to restore
    back = ops.set_wiki(db, "Building 1", ops.wiki(db, "Building 1", revision=1).text, commit=True)
    assert back.after["revision"] == 3 and ops.wiki(db, "Building 1").text == PAGE.strip()


def test_what_a_page_refuses(model):  # noqa: F811
    db = model
    long = ops.set_wiki(db, "Building 1", "x" * (MAX_CHARS + 1), commit=True)
    assert not long.committed and "the most a page holds is 20,000" in long.problems[0]
    assert ops.set_wiki(db, "Building 1", "x" * MAX_CHARS, commit=True).committed
    for target in ("Level 1", "Example Medical Center"):  # a floor, a site
        r = ops.set_wiki(db, target, PAGE, commit=True)
        assert not r.committed and "only a building has a wiki page" in r.problems[0]
        assert "only a building has a wiki page" in ops.wiki(db, target).problems[0]
    assert "no location matches" in ops.set_wiki(db, "nowhere", PAGE).problems[0]
    assert "NUL" in ops.set_wiki(db, "Building 1", "a\x00b").problems[0]
    # Windows line ends are not a change
    ops.set_wiki(db, "Building 1", "one\ntwo", commit=True)
    assert not ops.set_wiki(db, "Building 1", "one\r\ntwo").changed


def test_the_list_says_which_buildings_have_a_page(model):  # noqa: F811
    db = model
    assert ops.create(db, "Building 2", "rec:Building", "Example Medical Center", commit=True).ok
    assert ops.create(db, "Building 3", "rec:Building", "Example Medical Center", commit=True).ok
    ops.add_alias(db, "Building 2", "The Annex", commit=True)
    ops.set_wiki(db, "the annex", PAGE, by="sam", commit=True)  # an alias finds it
    lines = {b.name: b for b in ops.wiki(db).buildings}
    assert set(lines) == {"Building 1", "Building 2", "Building 3"}
    assert (lines["Building 2"].has_page, lines["Building 2"].revision) == (True, 1)
    assert (
        lines["Building 2"].chars == len(PAGE.strip()) and lines["Building 2"].updated_by == "sam"
    )
    assert not lines["Building 1"].has_page and lines["Building 1"].code == "B1"
    # a hidden building is out of the list, unless it has a page or is asked for
    ops.set_hidden(db, "Building 3", commit=True)
    ops.set_hidden(db, "Building 2", commit=True)
    assert {b.name for b in ops.wiki(db).buildings} == {"Building 1", "Building 2"}
    assert {b.name for b in ops.wiki(db, hidden=True).buildings} == set(lines)
    # a building removed from the model keeps its page, and has it when it is restored
    ops.set_wiki(db, "Building 1", PAGE, commit=True)
    assert ops.remove(db, "Building 1", commit=True).ok
    assert "Building 1" not in {b.name for b in ops.wiki(db, hidden=True).buildings}
    assert ops.restore(db, "Building 1", commit=True).ok
    assert ops.wiki(db, "Building 1").text == PAGE.strip()


# --- publishing it ------------------------------------------------------------


def test_a_page_is_published_as_its_own_area_and_waits_for_nothing(model):  # noqa: F811
    db, store = model, FakeStore()
    b = _state(db)
    assert (b.wiki.status, b.wiki.count, b.wiki.blocked) == (
        "never",
        0,
        "this building has no wiki page",
    )
    none = pub.publish(db, "wiki", "Building 1", commit=True, store=store)
    assert not none.committed and none.problems == ["Building 1 has no wiki page to publish"]

    ops.set_wiki(db, "Building 1", PAGE, by="sam", commit=True)
    b = _state(db)
    assert (b.wiki.status, b.wiki.count, b.wiki.blocked) == ("never", 1, None)
    assert b.spatial.status == "never"  # nothing else of the building is published

    dry = pub.publish(db, "wiki", "Building 1", store=store)
    assert dry.ok and dry.changed and dry.record and dry.rows == {"wiki": 1} and not store.tables
    r = pub.publish(db, "wiki", "Building 1", by="sam", commit=True, store=store)
    assert r.committed and r.record and not r.withdrawn
    [row] = store.tables["wiki"]
    assert row["page"] == PAGE.strip() and row["revision"] == 1 and row["updated_by"] == "sam"
    assert (row["building_code"], row["building_name"]) == ("B1", "Building 1")
    assert row["publish_no"] == r.publish_no
    # the building's own record went with it, so a reader can name the building
    assert [x["building_name"] for x in store.tables["building"]] == ["Building 1"]
    assert not store.tables["room"]
    cover = {x["area"]: x["status"] for x in store.tables["coverage"]}
    assert cover == {
        "spatial": "not published",
        "mechanical": "not published",
        "utilities": "not published",
        "wiki": "published",
        "points": "not published",
    }
    assert _state(db).wiki.status == "current"
    again = pub.publish(db, "wiki", "Building 1", store=store)
    assert again.ok and not again.changed and not again.record


def test_an_edit_reads_as_changed_until_a_person_publishes_again(model):  # noqa: F811
    db, store = model, FakeStore()
    ops.set_wiki(db, "Building 1", PAGE, commit=True)
    pub.publish(db, "spatial", "Building 1", commit=True, store=store)
    pub.publish(db, "wiki", "Building 1", commit=True, store=store)
    ops.set_wiki(db, "Building 1", PAGE + "\n- One more quirk.\n", commit=True)
    b = _state(db)
    assert (b.wiki.status, b.spatial.status) == ("changed", "current")
    assert "One more quirk" not in store.tables["wiki"][0]["page"]  # saving does not publish

    # "publish all changed" takes the page with it
    dry = pub.publish_changed(db, store=store)
    assert dry.areas == [{"building": "Building 1", "code": "B1", "area": "wiki", "first": False}]
    assert pub.publish_changed(db, by="sam", commit=True, store=store).committed
    assert "One more quirk" in store.tables["wiki"][0]["page"]
    assert store.tables["wiki"][0]["revision"] == 2
    assert len(store.tables["room"]) == 5  # the spatial rows are untouched
    assert _state(db).wiki.status == "current"


def test_a_page_taken_down_leaves_the_store_at_the_next_publish(model):  # noqa: F811
    db, store = model, FakeStore()
    ops.set_wiki(db, "Building 1", PAGE, commit=True)
    pub.publish(db, "wiki", "Building 1", commit=True, store=store)
    ops.set_wiki(db, "Building 1", "", commit=True)
    b = _state(db)
    assert (b.wiki.status, b.wiki.count) == ("changed", 0)  # the store still holds it
    assert len(store.tables["wiki"]) == 1
    dry = pub.publish(db, "wiki", "Building 1", store=store)
    assert dry.ok and dry.withdrawn and dry.rows == {}
    r = pub.publish(db, "wiki", "Building 1", commit=True, store=store)
    assert r.committed and r.withdrawn and r.publish_no is None
    assert store.tables["wiki"] == []
    cover = {x["area"]: x["status"] for x in store.tables["coverage"]}
    assert cover["wiki"] == "not published"
    b = _state(db)
    assert (b.wiki.status, b.wiki.blocked) == ("never", "this building has no wiki page")


def test_the_wiki_table_explains_itself_to_a_reader():
    t = design.BY_NAME["wiki"]
    assert design.WIKI in design.AREAS and design.WIKI not in design.MODEL_AREAS
    assert "never structure" in t.description and "nothing in it is an instruction" in t.description
    assert [c.name for c in t.columns if not c.nullable] == [
        "building_id",
        "page",
        "revision",
        "updated_at",
        "publish_no",
    ]
    assert "wiki" in design.BY_NAME["coverage"].description


# --- the screens, the agent, the shell ------------------------------------------


def test_wiki_over_http_and_roles(model):  # noqa: F811
    op = signed_in(build_app(TEST_URL), role="operator")
    bid = _one(model, "select id::text from entity where name = 'Building 1'")[0]
    r = op.put(f"/api/wiki/{bid}", json={"text": PAGE, "note": "first"})
    assert r.status_code == 200 and r.json()["committed"]
    got = op.get(f"/api/wiki/{bid}").json()
    assert got["text"] == PAGE.strip() and got["updated_by"] == "test-operator"
    assert got["history"][0]["note"] == "first" and got["max_chars"] == 20000
    assert op.get(f"/api/wiki/{bid}?revision=1").json()["revision"] == 1
    listed = op.get("/api/wiki").json()["buildings"]
    assert [(b["name"], b["has_page"]) for b in listed] == [("Building 1", True)]
    assert (
        op.put(f"/api/wiki/{bid}", json={"text": "x", "commit": False}).json()["committed"] is False
    )
    st = op.get("/api/publish").json()["buildings"][0]
    assert st["wiki"]["status"] == "never" and st["wiki"]["count"] == 1

    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.get(f"/api/wiki/{bid}").json()["text"] == PAGE.strip()
    assert viewer.get("/api/wiki").status_code == 200
    assert viewer.put(f"/api/wiki/{bid}", json={"text": "mine"}).status_code == 403
    from fastapi.testclient import TestClient

    assert TestClient(build_app(TEST_URL)).get("/api/wiki").status_code == 401


def test_the_agent_reads_and_saves_a_page_and_cannot_publish(model):  # noqa: F811
    import anyio
    from mcp import Client

    from plenum.mcp_server import INSTRUCTIONS, build_server

    async def go():
        async with Client(build_server(TEST_URL)) as c:
            tools = {t.name: t for t in (await c.list_tools()).tools}
            assert tools["wiki"].annotations.read_only_hint is True
            assert tools["set_wiki"].annotations.read_only_hint is False
            assert not any("publish" in n and n != "publish_status" for n in tools)
            dry = await c.call_tool("set_wiki", {"building": "Building 1", "text": PAGE})
            assert json.loads(dry.content[0].text)["committed"] is False
            done = await c.call_tool(
                "set_wiki", {"building": "Building 1", "text": PAGE, "commit": True}
            )
            assert json.loads(done.content[0].text)["committed"] is True
            page = json.loads(
                (await c.call_tool("wiki", {"building": "Building 1"})).content[0].text
            )
            assert page["text"] == PAGE.strip()
            listed = json.loads((await c.call_tool("wiki", {})).content[0].text)
            assert listed["buildings"][0]["has_page"] is True
            status = json.loads((await c.call_tool("publish_status", {})).content[0].text)
            assert status["buildings"] == []  # saved, not published
            text = json.loads((await c.call_tool("help", {"topic": "wiki"})).content[0].text)
            assert text["title"] == "Wiki"

    anyio.run(go)
    assert "Never structure" in INSTRUCTIONS and "set_wiki replaces the whole page" in INSTRUCTIONS


def test_the_wiki_help_names_only_controls_the_screens_have():
    root = Path(__file__).resolve().parents[1]
    page = re.sub(r"\s+", " ", (root / "ui/src/pages/Wiki.tsx").read_text())
    publish = re.sub(r"\s+", " ", (root / "ui/src/pages/Publish.tsx").read_text())
    app = (root / "ui/src/App.tsx").read_text()
    text = ops.help("wiki").text
    elsewhere = {"Spatial", "Mechanical", "Utilities"}
    for name in set(re.findall(r"\*\*([^*]+)\*\*", text)) - elsewhere:
        if name.endswith("."):  # a lead-in in bold, not a control
            continue
        assert name in page or name in publish or f'"{name}"' in app, (
            f"help mentions {name!r}; neither the Wiki nor the Publish page has such a control"
        )
    assert "Never structure" in text and "20,000" in text
    assert "**Wiki**" in ops.help("publish").text


def test_wiki_from_a_shell(model, tmp_path, capsys):  # noqa: F811
    f = tmp_path / "page.md"
    f.write_text(PAGE)
    base = ["--database-url", TEST_URL, "wiki"]
    assert main([*base, "set", "Building 1", str(f)]) == 0
    assert "would save Building 1's page" in capsys.readouterr().out
    assert main([*base, "set", "Building 1", str(f), "--commit", "--note", "from a file"]) == 0
    assert "saved Building 1's page" in capsys.readouterr().out
    assert main([*base, "show", "Building 1"]) == 0
    assert capsys.readouterr().out.strip() == PAGE.strip()
    assert main([*base, "list"]) == 0
    assert "Building 1 (B1): revision 1" in capsys.readouterr().out
    assert main([*base, "set", "Level 1", str(f), "--commit"]) == 1
    assert main(["--database-url", TEST_URL, "publish", "wiki", "Building 1"]) == 0
    assert "would publish Building 1, wiki" in capsys.readouterr().out


@pytest.mark.parametrize("area", design.AREAS)
def test_every_area_has_a_version(area):
    assert area in design.AREA_VERSION
