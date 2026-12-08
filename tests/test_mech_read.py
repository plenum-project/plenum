"""Light reads of the mechanical model for an agent (0.11.6): the loops and
systems, equipment by name or class, one equipment in full, and the whole
model only while it is small enough to read."""

import json

from plenum import ops
from plenum.ops import mech_read
from tests.test_mechanical import _eq, building, chain, plant  # noqa: F401  (fixtures)


def test_collections_lists_loops_and_systems_without_members(plant):  # noqa: F811
    res = ops.collections(plant["db"]).to_dict()
    by = {c["name"]: c for c in res["collections"]}
    assert by["HW loop"]["kind"] == "loop"
    assert by["HW loop"]["part_of"] == "Hot water"
    assert by["HW loop"]["members"] == 4  # a count, not the list: plant, two AHUs, the VAV
    assert by["Hot water"]["kind"] == "system" and by["Hot water"]["loops"] == ["HW loop"]
    assert by["HW loop"]["building"] == "Building A"


def test_find_equipment_by_name_and_class_a_line_each(chain):  # noqa: F811
    db = chain["db"]
    res = ops.find_equipment(db, text="vav").to_dict()
    names = [e["name"] for e in res["equipment"]]
    assert names == sorted(names, key=str.lower) and all("VAV" in n for n in names)
    assert res["total"] == len(names)
    line = res["equipment"][0]
    assert isinstance(line["feeds_spaces"], int) and isinstance(line["fed_by"], int)
    # by class, curie or words of the label; paged
    by_cls = ops.find_equipment(db, cls="brick:Equipment", text="plant").to_dict()
    assert [e["name"] for e in by_cls["equipment"]] == ["Boiler Plant", "Chiller Plant"]
    assert ops.find_equipment(db, cls="brick:AHU").to_dict()["total"] == 0
    page = ops.find_equipment(db, text="vav", limit=1, offset=1).to_dict()
    assert page["total"] == res["total"] and [e["name"] for e in page["equipment"]] == names[1:2]
    assert ops.find_equipment(db, text="no such thing").to_dict()["total"] == 0


def test_equipment_in_full_by_name(chain):  # noqa: F811
    db = chain["db"]
    res = ops.equipment_detail(db, "AHU-1").to_dict()
    [ahu] = res["equipment"]
    assert set(ahu["fed_by"]) == {"Boiler Plant", "Chiller Plant"}
    assert "VAV-201" in ahu["feeds"]
    assert ops.equipment_detail(db, "nothing").to_dict()["equipment"] == []


def test_the_whole_model_only_while_it_is_small(chain):  # noqa: F811
    db = chain["db"]
    small = ops.mechanical_for_agent(db)
    assert "too_big" not in small
    assert "VAV-201" in {e["name"] for e in small["equipment"]}
    # links by name only: much smaller than the screen's form
    assert len(json.dumps(small)) * 2 < len(json.dumps(ops.mechanical(db).to_dict()))
    for n in range(30):
        _eq(db, f"VAV-9{n:02d}", fed_by=chain["ahu1"])
    big = mech_read.for_agent(db, limit=2_000)
    assert big["too_big"] is True and "equipment" in big and isinstance(big["equipment"], int)
    assert "find_equipment" in big["note"]
    assert len(json.dumps(big)) < 10_000


def test_a_built_out_building_stays_readable(chain):  # noqa: F811
    """A Lakeside-sized building (430 boxes, each with a room): the summary
    and each lookup stay small enough for an agent to read."""
    db = chain["db"]
    ahu = chain["ahu1"]
    for n in range(215):
        v = _eq(db, f"VAV-{1000 + n}", fed_by=ahu)
        e = _eq(db, f"EAV-{1000 + n}")
        assert ops.relate(db, v, "feeds", chain["Room 210"], commit=True).ok
        assert ops.relate(db, chain["Room 210"], "feeds", e, commit=True).ok
    whole = ops.mechanical_for_agent(db)
    assert whole["too_big"] is True
    assert len(json.dumps(whole)) < mech_read.MCP_LIMIT // 10
    found = ops.find_equipment(db, text="VAV-1").to_dict()
    assert found["total"] == 215 and len(found["equipment"]) == mech_read.FIND_LIMIT
    assert len(json.dumps(found)) < mech_read.MCP_LIMIT // 4
    assert len(json.dumps(ops.collections(db).to_dict())) < 5_000
