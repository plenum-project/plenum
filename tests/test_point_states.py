"""0.41.1: a point's row carries the names of its states.

A device that was learned gave the text of each state of a multi-state
point, and the two texts of a binary one. The published `point` row says
them in `states`, keyed by the value a sample carries, so a reader of the
store can say "Unoccupied" where the sample says 2."""

# ruff: noqa: F811 - the fixtures are imported, then named as arguments
import json

from plenum import ops
from plenum.ops import publish_points
from plenum.publish import design
from tests.test_point_data import _start, bound  # noqa: F401  (fixtures)
from tests.test_points import world  # noqa: F401  (fixture)

SENSOR = "brick:Sensor"


def test_state_names_are_keyed_by_the_value_a_sample_carries():
    states = publish_points.states
    assert json.loads(states("enum", ["Off", "Heat", "Cool"])) == {
        "1": "Off",
        "2": "Heat",
        "3": "Cool",
    }
    assert json.loads(states("bool", ["Unocc", "Occ"])) == {"false": "Unocc", "true": "Occ"}
    # a state the device gave no name is left out, and the rest keep their numbers
    assert json.loads(states("enum", ["Off", "", None, " Cool "])) == {"1": "Off", "4": "Cool"}
    # nothing known, or not a point with states: no value at all
    assert states("enum", None) is None
    assert states("enum", []) is None
    assert states("enum", ["", " "]) is None
    assert states("number", ["a", "b"]) is None
    assert states("bool", "Off/On") is None


def test_the_point_table_has_a_states_column_that_may_be_empty():
    col = {c.name: c for c in design.POINT.columns}["states"]
    assert col.type == "text" and col.nullable
    assert design.POINT.column_names.index("states") == design.POINT.column_names.index("unit") + 1


def test_a_published_point_says_its_state_names(bound):
    db, store = bound["db"], bound["store"]
    r = ops.bind_points(
        db,
        bound["vav"],
        [
            {"point": bound["cp"]["OCC"], "brick_class": SENSOR, "qualifier": "Occupancy"},
            {"point": bound["cp"]["MODE"], "brick_class": SENSOR, "qualifier": "Mode"},
        ],
        commit=True,
    )
    assert r.ok, r.problems
    occ, mode = (p.id for p in r.points)
    with db.cursor() as cur:
        cur.execute("select name, enum_labels from connection_point where name in ('OCC', 'MODE')")
        learned = dict(cur.fetchall())
    _start(bound)
    rows = {x["point_id"]: x for x in store.tables["point"]}
    assert json.loads(rows[occ]["states"]) == dict(
        zip(["false", "true"], learned["OCC"], strict=True)
    )
    assert json.loads(rows[mode]["states"]) == {
        str(i + 1): name for i, name in enumerate(learned["MODE"])
    }
    # a number point has no states, and its row is as it was before there were any
    assert all("states" not in x for x in rows.values() if x["kind"] == "number")
