"""0.18.3: a point of a loop or a system.

The duct pressure two exhaust fans hold together is neither fan's. It goes on
the loop, and Brick 1.5 says so as `Loop rec:includes Point` (isPointOf is
kept for equipment, locations and spaces; `hasPart` on a loop is warned about).
"""

from __future__ import annotations

import pytest
from rdflib import Namespace

from plenum import ops
from plenum.export.brick import export_graph
from tests.test_points import BRICK_POINTS, ZAT, ZSP, world  # noqa: F401 - the fixture

LOOPS = """
brick:Collection a owl:Class ; rdfs:label "Collection" .
brick:Loop a owl:Class ; rdfs:label "Loop" ; rdfs:subClassOf brick:Collection .
brick:Air_Loop a owl:Class ; rdfs:label "Air Loop" ; rdfs:subClassOf brick:Loop .
"""
BRICK = Namespace("https://brickschema.org/schema/Brick#")
REC = Namespace("https://w3id.org/rec#")


@pytest.fixture
def loop(world, tmp_path):  # noqa: F811
    db = world["db"]
    ttl = tmp_path / "BrickLoops.ttl"
    ttl.write_text(BRICK_POINTS + LOOPS)
    ops.brick_load(db, ttl)
    r = ops.add_collection(
        db, "Exhaust Air System 1", "brick:Air_Loop", located_in=world["building"], commit=True
    )
    assert r.ok, r.problems
    return {**world, "loop": r.target.id}


def _points_of(db, loop_id):
    with db.cursor() as cur:
        cur.execute(
            "select e.name, p.equipment_id, p.location_id from point p "
            "join entity e on e.id = p.id where p.collection_id = %s order by e.name",
            (loop_id,),
        )
        rows = cur.fetchall()
    db.rollback()
    return rows


def test_a_point_goes_on_a_loop_by_name(loop):
    db, cp = loop["db"], loop["cp"]
    r = ops.bind_points(
        db,
        "Building A/Exhaust Air System 1",
        [{"point": cp["ZN-T"], "brick_class": ZAT}],
        commit=True,
    )
    assert r.ok and r.committed, r.problems
    assert r.target.name == "Exhaust Air System 1"
    # the loop's, and nothing else's
    assert _points_of(db, loop["loop"]) == [("Zone Air Temperature Sensor", None, None)]
    # the loop opens to list it, and the point names the loop as its owner
    node = ops.tree(db, root=loop["loop"], depth=1, attributes=False).roots[0]
    assert [c.name for c in node.children] == ["Zone Air Temperature Sensor"]
    assert node.children[0].point["owner"] == "Exhaust Air System 1"
    listed = [p for p in ops.mechanical(db, points=True).points if p.owner == loop["loop"]]
    assert [(p.name, p.owner_kind) for p in listed] == [
        ("Zone Air Temperature Sensor", "collection")
    ]


def test_a_table_row_can_name_a_loop(loop):
    db = loop["db"]
    rows = [
        {"device": "VAV_201", "object": "AI1", "target": "Exhaust Air System 1",
         "brick_class": ZAT},
        {"device": "VAV_201", "object": "AV-2", "target": "VAV-201", "brick_class": ZSP},
    ]  # fmt: skip
    dry = ops.bind_table(db, rows=rows, under="Building A")
    assert dry.ok and dry.ready == 2, [t.problem for t in dry.rows]
    assert ops.bind_table(db, plan=dry.plan, commit=True).committed
    assert [r[0] for r in _points_of(db, loop["loop"])] == ["Zone Air Temperature Sensor"]
    # run again: the loop's row is found as already there, not bound twice
    again = ops.bind_table(db, rows=rows, under="Building A")
    assert again.already == 2 and again.ready == 0


def test_two_of_one_class_on_a_loop_need_a_qualifier(loop):
    db, cp = loop["db"], loop["cp"]
    one = [{"point": cp["ZN-T"], "brick_class": ZAT}]
    assert ops.bind_points(db, loop["loop"], one, commit=True).ok
    clash = ops.bind_points(db, loop["loop"], [{"point": cp["ZN-T-SP"], "brick_class": ZAT}])
    assert not clash.ok and "already has a Zone Air Temperature Sensor" in clash.problems[0]


def test_brick_says_the_loop_includes_the_point(loop):
    db, cp = loop["db"], loop["cp"]
    assert ops.bind_points(
        db, loop["loop"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True
    ).ok
    assert ops.bind_points(
        db, loop["vav"], [{"point": cp["ZN-T-SP"], "brick_class": ZSP}], commit=True
    ).ok
    g = export_graph(db, "urn:test#")
    mine = lambda pred: [  # noqa: E731
        str(o) for s, o in g.subject_objects(pred) if str(s).endswith(loop["loop"])
    ]
    parts = mine(REC.includes)
    # 0.18.3 said hasPart; Brick 1.5 warns about hasPart on a loop
    assert mine(BRICK.hasPart) == []
    points = [(str(s), str(o)) for s, o in g.subject_objects(BRICK.hasPoint)]
    assert len(parts) == 1
    # the equipment's point is still a point of it; the loop's is never `hasPoint`
    assert len(points) == 1 and points[0][0].endswith(loop["vav"])


def test_a_loop_taken_out_takes_its_points_with_it(loop):
    db, cp = loop["db"], loop["cp"]
    assert ops.bind_points(
        db, loop["loop"], [{"point": cp["ZN-T"], "brick_class": ZAT}], commit=True
    ).ok
    r = ops.remove_mechanical(db, "Building A/Exhaust Air System 1", commit=True)
    assert r.ok and r.descendants == 1
    with db.cursor() as cur:
        cur.execute("select count(*) from entity where kind = 'point'")
        assert cur.fetchone()[0] == 0
    db.rollback()
    # the learned point is free to be bound again
    assert not {p.name: p.bound_to for p in ops.learned_points(db, "VAV_201").points}["ZN-T"]
