"""Mechanical against the full Brick release: the classes an operator
picks from are Brick's. Its own module: the release is loaded once and the
per-test `db` fixture would drop it."""

from plenum import ops


def _eq(db, name, **kw):
    r = ops.add_equipment(db, name, commit=True, **kw)
    assert r.ok, r.problems
    return r.target.id


def test_brick_supplies_the_classes(ontology_db):
    """With Brick loaded, an equipment's class is picked from Brick's list by
    a few letters, and shown in words. (The Plant classes are in the
    published 1.5.0 but not in every packaged copy — see
    test_brick_load_takes_a_release_file — so this uses classes both have.)"""
    db = ontology_db
    found = ops.brick_classes(db, q="cool tow")
    assert found.loaded
    assert [(c.curie, c.label) for c in found.classes][:1] == [
        ("brick:Cooling_Tower", "Cooling Tower")
    ]
    assert ops.brick_classes(db, q="chiller").classes[0].curie == "brick:Chiller"
    # 0.11.2: each class carries Brick's own definition, so near-twins are told
    # apart by what they mean, not by how the names read
    chiller = ops.brick_classes(db, q="chiller").classes[0]
    assert chiller.definition and "\n" not in chiller.definition
    assert ops.brick_classes(db, q="chiller").to_dict()["classes"][0]["definition"]
    heat_pumps = {c.label: c.definition for c in ops.brick_classes(db, q="heat pump").classes}
    if "Packaged Air Source Heat Pump" in heat_pumps:
        assert "air" in heat_pumps["Packaged Air Source Heat Pump"].lower()
        assert "water" in heat_pumps["Packaged Water Source Heat Pump"].lower()
    assert ops.brick_classes(db, kind="Point", q="zone air temperature sensor").classes
    assert len(ops.brick_classes(db, limit=500).classes) > 300

    plant = _eq(db, "CHP")
    _eq(db, "CH-1", brick_class="brick:Centrifugal_Chiller", part_of=plant)
    _eq(db, "CT-1", brick_class="brick:Cooling_Tower", part_of=plant)
    ahu = _eq(db, "AHU-1", brick_class="brick:AHU", fed_by=plant)
    eq = {e.name: e for e in ops.mechanical(db).equipment}
    assert [(p.name, p.label) for p in eq["CHP"].parts] == [
        ("CH-1", "Centrifugal Chiller"),
        ("CT-1", "Cooling Tower"),
    ]
    r = ops.set_equipment(db, ahu, brick_class="brick:Air_Handling_Unit", commit=True)
    assert r.ok and r.after == {"class": "brick:Air_Handling_Unit"}
    assert not ops.set_equipment(db, ahu, brick_class="brick:Air_Handling_Unit").ok
