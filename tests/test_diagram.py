"""0.10.0: a box moved on a diagram stays where it was put."""

from plenum import ops
from plenum.web import build_app
from tests.conftest import TEST_URL, signed_in

VIEW = "mechanical/all/all"


def test_a_picture_keeps_where_its_boxes_were_put(db):
    assert ops.diagram_positions(db, VIEW).positions == {}  # never arranged: generated
    saved = ops.save_diagram_positions(
        db, VIEW, {"eq-1": [10, 20.5], "block:eq-1": [-4, 0]}, by="sam", commit=True
    )
    assert saved.ok and saved.committed
    assert ops.diagram_positions(db, VIEW).positions == {
        "eq-1": [10.0, 20.5],
        "block:eq-1": [-4.0, 0.0],
    }
    # each picture has its own: the same equipment sits differently in a loop's
    assert ops.diagram_positions(db, "mechanical/all/loop-1").positions == {}
    # saving replaces the whole picture, and saving nothing resets it
    ops.save_diagram_positions(db, VIEW, {"eq-2": [1, 2]}, commit=True)
    assert list(ops.diagram_positions(db, VIEW).positions) == ["eq-2"]
    ops.save_diagram_positions(db, VIEW, {}, commit=True)
    assert ops.diagram_positions(db, VIEW).positions == {}
    # a dry run saves nothing
    assert not ops.save_diagram_positions(db, VIEW, {"eq-1": [1, 1]}).committed
    assert ops.diagram_positions(db, VIEW).positions == {}


def test_what_is_not_a_place_is_refused_and_nothing_is_saved(db):
    ops.save_diagram_positions(db, VIEW, {"eq-1": [1, 2]}, commit=True)
    for bad in (
        {"eq-1": [1]},
        {"eq-1": [1, 2, 3]},
        {"eq-1": ["1", 2]},
        {"eq-1": [float("nan"), 2]},
        {"eq-1": [float("inf"), 2]},
        {"": [1, 2]},
        {"x" * 201: [1, 2]},
    ):
        r = ops.save_diagram_positions(db, VIEW, bad, commit=True)
        assert r.problems and not r.committed, bad
    assert ops.save_diagram_positions(db, "", {"eq-1": [1, 2]}, commit=True).problems
    assert ops.save_diagram_positions(db, "v" * 201, {}, commit=True).problems
    too_many = {f"n{i}": [0, 0] for i in range(5001)}
    assert ops.save_diagram_positions(db, VIEW, too_many, commit=True).problems
    assert ops.diagram_positions(db, VIEW).positions == {"eq-1": [1.0, 2.0]}  # untouched


def test_positions_over_http_reading_is_a_viewers_moving_is_an_operators(db):
    op = signed_in(build_app(TEST_URL))
    r = op.put("/api/diagram/positions", json={"view": VIEW, "positions": {"eq-1": [3, 4]}})
    assert r.status_code == 200 and r.json()["committed"]
    viewer = signed_in(build_app(TEST_URL), role="viewer")
    assert viewer.get("/api/diagram/positions", params={"view": VIEW}).json()["positions"] == {
        "eq-1": [3.0, 4.0]
    }
    refused = viewer.put("/api/diagram/positions", json={"view": VIEW, "positions": {}})
    assert refused.status_code == 403
    anonymous = __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        build_app(TEST_URL)
    )
    assert anonymous.get("/api/diagram/positions", params={"view": VIEW}).status_code == 401
    # a place that is not two numbers never reaches the table
    bad = op.put("/api/diagram/positions", json={"view": VIEW, "positions": {"eq-1": ["a", 1]}})
    assert bad.status_code == 422
