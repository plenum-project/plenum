"""Equipment from a table (0.11.3): one table in, one dry run of every row,
one go. The shapes are the operator's own building — a plant feeding paired
air handlers, supply boxes with exhaust partners, and a table that names
its types the owner's way ("VAV", "RVAV")."""

import json

import anyio
import pytest

from plenum import ops
from tests.conftest import TEST_URL

BRICK = """
@prefix brick: <https://brickschema.org/schema/Brick#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix skos: <http://www.w3.org/2004/02/skos/core#> .
<https://brickschema.org/schema/1.5/Brick> a owl:Ontology ; owl:versionInfo "1.5.0" .
brick:Equipment a owl:Class ; rdfs:label "Equipment" .
brick:Point a owl:Class ; rdfs:label "Point" .
brick:Location a owl:Class ; rdfs:label "Location" .
brick:Collection a owl:Class ; rdfs:label "Collection" .
brick:Loop a owl:Class ; rdfs:label "Loop" ; rdfs:subClassOf brick:Collection .
brick:Hot_Water_Loop a owl:Class ; rdfs:label "Hot Water Loop" ; rdfs:subClassOf brick:Loop .
brick:Air_Loop a owl:Class ; rdfs:label "Air Loop" ; rdfs:subClassOf brick:Loop .
brick:Chiller_Plant a owl:Class ; rdfs:label "Chiller Plant" ; rdfs:subClassOf brick:Equipment .
brick:AHU a owl:Class ; rdfs:label "Air Handling Unit" ; rdfs:subClassOf brick:Equipment .
brick:Exhaust_Fan a owl:Class ; rdfs:label "Exhaust Fan" ; rdfs:subClassOf brick:Equipment .
brick:Variable_Air_Volume_Box a owl:Class ; rdfs:label "Variable Air Volume Box" ;
    rdfs:subClassOf brick:Equipment ;
    skos:definition "A device that regulates the volume of air delivered to a zone" .
brick:Variable_Air_Volume_Box_With_Reheat a owl:Class ;
    rdfs:label "Variable Air Volume Box With Reheat" ;
    rdfs:subClassOf brick:Variable_Air_Volume_Box ;
    skos:definition "A VAV box with a reheat coil" .
"""

RVAV = "brick:Variable_Air_Volume_Box_With_Reheat"
VAV = "brick:Variable_Air_Volume_Box"


def _id(result):
    assert result.ok and result.committed, result.problems
    return result.target.id


@pytest.fixture
def site(db, tmp_path):
    """Two buildings with the same room numbers; Building A has a plant, an
    air handler pair on one air loop, a hot water loop and an exhaust fan."""
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK, encoding="utf-8")
    ops.brick_load(db, str(ttl))
    campus = _id(ops.create(db, "Campus", "rec:Site", commit=True))
    m = {"db": db, "tmp": tmp_path}
    for b in ("Building A", "Building B"):
        bid = m[b] = _id(ops.create(db, b, "rec:Building", campus, commit=True))
        floor = _id(ops.create(db, "Floor 2", "rec:Level", bid, commit=True))
        for room in ("201", "202", "203"):
            m[f"{b}/{room}"] = _id(ops.create(db, room, "rec:Room", floor, commit=True))
        for loop, cls in (
            ("Hot Water Loop", "brick:Hot_Water_Loop"),
            ("Air Loop", "brick:Air_Loop"),
        ):
            _id(ops.add_collection(db, loop, cls, located_in=bid, commit=True))
    a = m["Building A"]
    plant = _id(ops.add_equipment(db, "Plant", "brick:Chiller_Plant", located_in=a, commit=True))
    for ahu in ("AHU-1A", "AHU-1B"):
        _id(ops.add_equipment(db, ahu, "brick:AHU", fed_by=plant, located_in=a, commit=True))
    _id(ops.add_equipment(db, "EF-1", "brick:Exhaust_Fan", located_in=a, commit=True))
    return m


def _csv(site, text, name="boxes.csv"):
    path = site["tmp"] / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def _eq(db, under="Building A"):
    return {e.name: e for e in ops.mechanical(db, under=under).equipment}


BOXES = """Name,Type,Historian Id,Fed By,Loops,Rooms,group
VAV-201,RVAV,p:x:r:201,AHU-1A;AHU-1B,Hot Water Loop;Air Loop,201;202,Boxes
VAV-203,VAV,p:x:r:203,AHU-1A;AHU-1B,Air Loop,203,Boxes
"""


def test_a_table_is_dry_run_then_built_whole(site):
    db = site["db"]
    file = _csv(site, BOXES)
    kw = {"defaults": {"located_in": "Building A"}}

    # the owner's words for the types are not classes: asked once each, not per row
    r = ops.import_equipment(db, file, **kw)
    assert not r.ok and not r.committed
    assert r.table_rows == 2 and r.ready.to_dict() == {"have": 0, "population": 2, "gap": 2}
    assert [(u.value, u.rows) for u in r.unresolved_types] == [("RVAV", 1), ("VAV", 1)]
    hint = ops.import_equipment(db, rows=[{"name": "X", "type": "VAV reheat"}]).unresolved_types
    assert (
        hint[0].candidates[0]["curie"] == RVAV
        and "reheat coil" in hint[0].candidates[0]["definition"]
    )
    assert r.columns["historian_id"] == "Historian Id" and r.columns["feeds"] == "Rooms"
    assert r.ignored_columns == ["group"]
    assert _eq(db).keys() == {"Plant", "AHU-1A", "AHU-1B", "EF-1"}

    kw["types"] = {"RVAV": RVAV, "vav": VAV}
    r = ops.import_equipment(db, file, **kw)
    assert r.ok and not r.committed, [x.problems for x in r.rows]
    assert r.ready.gap == 0 and r.created == 2 and r.historian_ids == 2
    assert r.by_type == {RVAV: 1, VAV: 1}
    assert r.links == 2 + 2 + 2 + 2 + 1 + 1  # fed by, loops, rooms for each row
    assert "VAV-201" not in _eq(db)  # a dry run writes nothing

    r = ops.import_equipment(db, file, commit=True, by="pat", **kw)
    assert r.committed
    eq = _eq(db)
    box = eq["VAV-201"]
    assert box.curie == RVAV and box.historian_id == "p:x:r:201"
    assert sorted(x.name for x in box.fed_by) == ["AHU-1A", "AHU-1B"]
    assert sorted(x.name for x in box.loops) == ["Air Loop", "Hot Water Loop"]
    assert sorted(x.name for x in box.feeds) == ["201", "202"]
    # the rooms are Building A's, though Building B has the same numbers
    assert {x.id for x in box.feeds} == {site["Building A/201"], site["Building A/202"]}
    assert box.building.name == "Building A"

    # the answers are remembered: the same table needs no `types` again, and
    # running it again makes nothing twice
    again = ops.import_equipment(db, file, defaults={"located_in": "Building A"}, commit=True)
    assert again.ok and again.created == 0 and again.unchanged == 2 and again.links == 0
    assert len(_eq(db)) == 6


def test_one_bad_row_and_nothing_is_built(site):
    db = site["db"]
    file = _csv(
        site,
        "name,type,located_in,fed_by,on,feeds,historian_id\n"
        f"VAV-201,{VAV},Building A,AHU-1A,Air Loop,201,h1\n"
        f"VAV-202,{VAV},Building A,AHU-9,Air Loop,299,h1\n"
        f"VAV-201,{VAV},Building A,,,,\n"
        f",{VAV},Building A,,,,\n"
        "VAV-205,brick:Hot_Water_Loop,Nowhere,,,,\n",
    )
    r = ops.import_equipment(db, file, commit=True)
    assert not r.committed and r.ready.to_dict() == {"have": 1, "population": 5, "gap": 4}
    rows = {x.row: x for x in ops.import_equipment(db, file, show=10).rows}
    assert rows[1].status == "created" and not rows[1].problems
    said = " | ".join(rows[2].problems)
    assert "AHU-9" in said and "299" in said and "h1 is already on VAV-201" in said
    assert "twice" in rows[3].problems[0]
    assert rows[4].problems == ["no name"]
    assert "not answered" in rows[5].problems[0] and "Nowhere" in rows[5].problems[1]
    assert r.rows[0].status == "problem"  # problem rows come first
    assert "VAV-201" not in _eq(db)
    assert (
        db.execute("select count(*) from identifier where source_system = 'historian'").fetchone()[
            0
        ]
        == 0
    )


def test_a_supply_box_and_its_exhaust_partner(site):
    """Two equipment from one row: the supply box feeds the rooms, the rooms
    feed the exhaust box, the exhaust box feeds the fan. Only the supply box
    carries the Historian ID the old record had."""
    db = site["db"]
    rows = [
        {"name": "VAV-201", "type": RVAV, "fed_by": "AHU-1A;AHU-1B", "feeds": "201;202",
         "historian_id": "p:x:r:201"},
        {"name": "SVV-203", "type": RVAV, "fed_by": "AHU-1A", "feeds": "203"},
        {"name": "FCU-9", "type": "brick:Equipment"},
    ]  # fmt: skip
    kw = {
        "rows": rows,
        "defaults": {"located_in": "Building A", "exhaust_type": VAV, "exhaust_feeds": "EF-1"},
        "exhaust_prefixes": {"VAV-": "EAV-", "SVV-": "EVV-"},
    }
    missing = ops.import_equipment(db, rows=rows, exhaust_prefixes={"VAV-": "EAV-"})
    assert "has no type" in missing.rows[0].problems[0]

    r = ops.import_equipment(db, commit=True, **kw)
    assert r.committed, [x.problems for x in r.rows]
    assert r.created == 3 and r.exhaust_created == 2 and r.by_type[VAV] == 2
    assert [x.exhaust for x in sorted(r.rows, key=lambda x: x.row)] == ["EAV-201", "EVV-203", None]
    eq = _eq(db)
    eav = eq["EAV-201"]
    assert eav.curie == VAV and eav.historian_id is None
    assert sorted(x.name for x in eav.fed_by) == ["201", "202"]
    assert [x.name for x in eav.feeds] == ["EF-1"]
    assert eq["VAV-201"].historian_id == "p:x:r:201"
    assert [x.name for x in eq["EVV-203"].fed_by] == ["203"]
    assert "EAV-9" not in eq and "FCU-9" in eq  # no prefix matched, so no partner
    chain = ops.fed_by(db, site["Building A/201"])
    assert ["VAV-201", "AHU-1A", "Plant"] in [[x.name for x in c] for c in chain.chains]


def test_rows_already_there_are_added_to_not_made_twice(site):
    db = site["db"]
    first = [{"name": "VAV-201", "type": RVAV, "located_in": "Building A"}]
    assert ops.import_equipment(db, rows=first, commit=True).created == 1
    more = [
        {"name": "VAV-201", "type": RVAV, "located_in": "Building A", "fed_by": "AHU-1A",
         "feeds": "201", "historian_id": "h-201"},
    ]  # fmt: skip
    r = ops.import_equipment(db, rows=more, commit=True)
    assert r.committed and r.created == 0 and r.updated == 1 and r.links == 2
    assert _eq(db)["VAV-201"].historian_id == "h-201"
    # a different class, or a different Historian ID, is a problem — not overwritten
    clash = [{**more[0], "type": VAV}]
    assert "already there as" in ops.import_equipment(db, rows=clash).rows[0].problems[0]
    clash = [{**more[0], "historian_id": "h-999"}]
    assert (
        "already has Historian ID h-201" in ops.import_equipment(db, rows=clash).rows[0].problems[0]
    )
    # the same name in another building is another equipment
    other = [{"name": "VAV-201", "type": RVAV, "located_in": "Building B", "feeds": "201"}]
    assert ops.import_equipment(db, rows=other, commit=True).created == 1
    assert [x.id for x in _eq(db, "Building B")["VAV-201"].feeds] == [site["Building B/201"]]


def test_parts_headers_and_the_table_itself(site):
    db = site["db"]
    # rows may name one another in any order; a header can be said to be a column
    file = _csv(
        site,
        "Asset\tWhat\tPlant\nCH-1\tbrick:Equipment\tPlant 2\nPlant 2\tChiller Plant\t\n",
        "plant.tsv",
    )
    assert "no name column" in ops.import_equipment(db, file, columns={"type": "What"}).problems[0]
    r = ops.import_equipment(
        db, file, columns={"name": "Asset", "type": "What"},
        defaults={"located_in": "Building A"}, commit=True,
    )  # fmt: skip
    assert r.committed and r.columns == {"name": "Asset", "type": "What", "part_of": "Plant"}
    assert _eq(db)["CH-1"].part_of.name == "Plant 2"
    assert _eq(db)["Plant 2"].curie == "brick:Chiller_Plant"  # a label is a class
    assert ops.import_equipment(db).problems == ["give a file, rows or a plan, one of them"]
    assert "no file" in ops.import_equipment(db, str(site["tmp"] / "none.csv")).problems[0]
    assert (
        "not one of"
        in ops.import_equipment(db, rows=[{"name": "x"}], defaults={"x": "y"}).problems[0]
    )
    bad = ops.import_equipment(db, rows=[{"name": "X", "type": "T"}], types={"T": "brick:Nope"})
    assert "mapped to 'brick:Nope'" in bad.rows[0].problems[0] and not bad.unresolved_types
    template = ops.equipment_table_template()
    assert template["csv"].splitlines()[0].split(",")[:3] == ["name", "type", "historian_id"]
    assert ops.import_equipment(
        db, _csv(site, template["csv"], "t.csv"), show=0
    ).columns.keys() == set(template["csv"].splitlines()[0].split(","))


def test_remove_an_equipment_or_a_loop_by_building(site):
    db = site["db"]
    assert "matches 2" in ops.remove_mechanical(db, "Hot Water Loop").problems[0]
    dry = ops.remove_mechanical(db, "Building B/Hot Water Loop")
    assert dry.ok and not dry.committed
    assert ops.remove_mechanical(db, "Building B/Hot Water Loop", commit=True).committed
    names = [c.name for c in ops.mechanical(db, under="Building B").collections]
    assert names == ["Air Loop"]
    gone = ops.remove_mechanical(db, "Building A/AHU-1A", commit=True)
    assert gone.committed and gone.before["links"] == 1
    assert "AHU-1A" not in _eq(db) and "Plant" in _eq(db)


def test_the_agent_builds_a_table_in_one_call(site):
    """Over the tools: a pasted table as rows, the dry run, then the build —
    and the import is under the go rule and the MCP switch like any write."""
    from mcp import Client

    from plenum.agent import Agent, AgentConfig, commit_tools
    from plenum.mcp_server import INSTRUCTIONS, build_server

    rows = [
        {"name": f"VAV-{n}", "type": "RVAV", "fed_by": "AHU-1A", "feeds": "201"} for n in range(40)
    ]
    args = {"rows": rows, "defaults": {"located_in": "Building A"}, "types": {"RVAV": RVAV}}

    async def go():
        async with Client(build_server(TEST_URL)) as c:
            tools = {t.name for t in (await c.list_tools()).tools}
            assert {"import_equipment", "equipment_table_template", "remove_equipment"} <= tools
            dry = await c.call_tool("import_equipment", args)
            plan = json.loads(dry.content[0].text)["plan"]
            go_args = {"plan": plan, "commit": True}  # the build does not carry the rows
            async with Client(build_server(TEST_URL, gate_builds=True)) as gated:
                refused = await gated.call_tool("import_equipment", go_args)
            built = await c.call_tool("import_equipment", go_args)
        return dry, built, refused

    dry, built, refused = anyio.run(go)
    dry, built = (json.loads(r.content[0].text) for r in (dry, built))
    assert dry["plan"] and any(dry["plan"] in n for n in dry["notes"])
    assert dry["ready"] == {"have": 40, "population": 40, "gap": 0} and not dry["committed"]
    assert dry["rows_shown"] == {"have": 25, "population": 40, "gap": 15}
    assert built["committed"] and built["created"] == 40
    assert len(json.dumps(built)) < 20000  # fits what the panel hands back to the model
    assert refused.is_error and "builds over MCP are turned off" in refused.content[0].text
    assert len(_eq(site["db"])) == 44

    agent = Agent(
        server=build_server(TEST_URL), client=None,
        cfg=AgentConfig(provider="anthropic", model="fake", configured=True),
    )  # fmt: skip
    names = commit_tools(anyio.run(agent.tools))
    assert {"import_equipment", "remove_equipment"} <= names
    assert "import_equipment" in INSTRUCTIONS and "one add_equipment" in INSTRUCTIONS
    assert "plan" in INSTRUCTIONS


def test_the_cli_reads_a_table(site, capsys):
    from plenum.cli import main

    file = _csv(site, BOXES)
    base = [
        "--database-url",
        TEST_URL,
        "mech",
        "import",
        file,
        "--default",
        "located_in=Building A",
    ]
    assert main(base) == 1
    said = capsys.readouterr().out
    assert "0 of 2 rows ready" in said and "type 'RVAV' (1 rows): --type 'RVAV=CLASS'" in said
    types = ["--type", f"RVAV={RVAV}", "--type", f"VAV={VAV}"]
    assert main([*base, *types]) == 0
    assert "dry run: 2 of 2 rows ready" in capsys.readouterr().out and "VAV-201" not in _eq(
        site["db"]
    )
    assert main([*base, *types, "--commit"]) == 0
    assert "built: 2 of 2 rows ready — 2 new" in capsys.readouterr().out
    assert _eq(site["db"])["VAV-203"].curie == VAV


# --- 0.11.4: a table that was shown is built by its plan id ---


def test_a_dry_run_is_built_by_its_plan_without_the_rows(site):
    db = site["db"]
    rows = [
        {"n": "VAV-201", "t": "RVAV", "ahu": "AHU-1A;AHU-1B", "rm": "201;202"},
        {"n": "VAV-203", "t": "VAV", "ahu": "AHU-1A", "rm": "203"},
    ]
    # what the dry run is missing is answered against the plan, not a second copy of the rows
    r = ops.import_equipment(db, rows=rows, defaults={"located_in": "Building A"})
    assert not r.ok and r.plan and r.plan.startswith("p-")
    assert any("no name column" in p for p in r.problems)
    plan = r.plan
    r = ops.import_equipment(
        db, plan=plan, columns={"name": "n", "type": "t", "fed_by": "ahu", "feeds": "rm"}
    )
    assert r.plan == plan and [u.value for u in r.unresolved_types] == ["RVAV", "VAV"]
    r = ops.import_equipment(db, plan=plan, types={"RVAV": RVAV, "VAV": VAV})
    assert r.ok and not r.committed and r.plan == plan
    assert r.created == 2 and r.links == 6 and any(plan in n for n in r.notes)
    assert "VAV-201" not in _eq(db)

    # a plan is built as it was shown: nothing rides in on the commit
    r = ops.import_equipment(db, plan=plan, defaults={"located_in": "Building B"}, commit=True)
    assert not r.committed and "as it was shown" in r.problems[0]
    assert "VAV-201" not in _eq(db) and "VAV-201" not in _eq(db, "Building B")

    r = ops.import_equipment(db, plan=plan, commit=True, by="sam")
    assert r.committed and r.created == 2 and r.links == 6, r.problems
    eq = _eq(db)
    assert eq["VAV-201"].curie == RVAV and {x.name for x in eq["VAV-201"].fed_by} == {
        "AHU-1A",
        "AHU-1B",
    }
    assert "VAV-201" not in _eq(db, "Building B")

    # once
    r = ops.import_equipment(db, plan=plan, commit=True)
    assert not r.committed and "already built" in r.problems[0]


def test_a_plan_that_is_old_unknown_or_beside_a_table_is_refused(site):
    db = site["db"]
    rows = [{"name": "VAV-201", "type": VAV}]
    r = ops.import_equipment(db, rows=rows, defaults={"located_in": "Building A"})
    assert r.ok and r.plan
    with db.cursor() as cur:
        cur.execute(
            "update plenum.import_plan set expires_at = now() - interval '1 minute' where id = %s",
            (r.plan,),
        )
    db.commit()
    old = ops.import_equipment(db, plan=r.plan, commit=True)
    assert not old.committed and "hours old" in old.problems[0]
    assert not ops.import_equipment(db, plan="p-nope", commit=True).committed
    both = ops.import_equipment(db, rows=rows, plan=r.plan)
    assert "one of them" in both.problems[0]
    assert "VAV-201" not in _eq(db)

    # a file's plan is the file as it was read, whatever happens to the file after
    file = _csv(site, "name,type\nVAV-202," + VAV + "\n")
    r = ops.import_equipment(db, file, defaults={"located_in": "Building A"})
    assert r.ok and r.source_ref == "boxes.csv"
    _csv(site, "name,type\nSOMETHING-ELSE," + VAV + "\n")
    r = ops.import_equipment(db, plan=r.plan, commit=True)
    assert r.committed and r.source_ref == "boxes.csv"
    assert "VAV-202" in _eq(db) and "SOMETHING-ELSE" not in _eq(db)


def test_what_is_asked_about_comes_back_with_its_type_in_words(site):
    db = site["db"]
    ops.import_equipment(
        db,
        rows=[{"name": "VAV-201", "type": VAV, "feeds": "201"}],
        defaults={"located_in": "Building A"},
        commit=True,
    )
    r = ops.fed_by(db, "Building A/VAV-201")
    assert r.target.label == "Variable Air Volume Box" and r.target.kind == "equipment"
    assert ops.fed_by(db, site["Building A/201"]).target.label
