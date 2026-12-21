"""0.21.0: a bound point's value, adjusted and converted (ops/adjust.py,
docs/data-integration.md, Scaling and unit conversion)."""

import datetime as dt

import pytest

from plenum import ops
from plenum.ops import adjust
from plenum.ops import publish as pub
from tests.test_point_data import (  # noqa: F401  (fixtures)
    T0,
    _run,
    _samples,
    _start,
    _state,
    _topic,
    bound,
)
from tests.test_points import ZSP, world  # noqa: F401  (fixture)


def _last(db, point):
    """(as the device sent it, the finished number) of the newest sample."""
    with db.cursor() as cur:
        got = adjust._latest(cur, point)
    db.rollback()
    return got


def _sent(store, point):
    return [r["val_num"] for r in store.rows("point_data") if str(r["point_id"]) == point]


def test_divide_by_ten_puts_a_register_of_tenths_right(bound):  # noqa: F811
    db, zat = bound["db"], bound["zat"]
    _samples(db, _topic(db, zat), [723])
    assert _last(db, zat) == ("723", 723.0)
    # a dry run says what the latest sample would read, and changes nothing
    dry = ops.adjust_point(db, zat, divide=10)
    assert dry.ok and not dry.committed
    assert (dry.before["reads"], dry.after["reads"]) == (723.0, 72.3)
    assert dry.after["adjustment"] == "divided by 10" and dry.after["device_sent"] == "723"
    assert _last(db, zat) == ("723", 723.0)
    r = ops.adjust_point(db, zat, divide=10, by="sam", commit=True)
    assert r.committed
    # exact: a divisor is kept as a divisor, so 723 is 72.3 and not 72.30000000000001
    assert _last(db, zat) == ("723", 72.3)
    node = ops.tree(db, zat, depth=0).roots[0]
    assert node.point["adjust"]["divide"] == 10 and node.point["adjust"]["words"] == "divided by 10"
    assert (node.point["last_value"], node.point["last_raw"]) == ("72.3", "723")


def test_multiply_divide_then_add_in_that_order(bound):  # noqa: F811
    db, zat = bound["db"], bound["zat"]
    _samples(db, _topic(db, zat), [100])
    assert ops.adjust_point(db, zat, multiply=9, divide=5, add=32, commit=True).ok
    assert _last(db, zat)[1] == 212.0
    r = ops.adjust_point(db, zat, add=-1.5, commit=True)
    assert r.after["adjustment"] == "multiplied by 9, divided by 5, minus 1.5"
    assert _last(db, zat)[1] == 178.5
    # 1, 1 and 0 take a step away; with all gone there is no adjustment
    r = ops.adjust_point(db, zat, multiply=1, divide=1, add=0, commit=True)
    assert r.ok and r.after["adjustment"] is None
    assert _last(db, zat)[1] == 100.0
    assert ops.tree(db, zat, depth=0).roots[0].point["adjust"] is None


def test_a_unit_is_converted_not_relabelled(bound):  # noqa: F811
    db, zat = bound["db"], bound["zat"]
    _samples(db, _topic(db, zat), [72])
    # set_point's unit is a label: the number does not move
    assert ops.set_point(db, zat, unit="°C", commit=True).ok
    assert _last(db, zat)[1] == 72.0
    r = ops.adjust_point(db, zat, convert_from="degrees-fahrenheit", commit=True)
    assert r.ok and r.after["adjustment"] == "°F to °C"
    assert _last(db, zat)[1] == 22.2222222222
    # the unit to keep can be given with it, and becomes the point's unit
    r = ops.adjust_point(db, zat, convert_from="°F", convert_to="K", commit=True)
    assert r.ok and r.after["unit"] == "K"
    assert _last(db, zat)[1] == 295.372222222
    # the adjustment comes first: a register of tenths of a °F, kept in °C
    assert ops.adjust_point(db, zat, divide=10, convert_to="°C", commit=True).ok
    _samples(db, _topic(db, zat), [720], start=T0 + dt.timedelta(minutes=5))
    assert _last(db, zat) == ("720", 22.2222222222)
    # "" stops converting; the unit stays what it was set to
    r = ops.adjust_point(db, zat, convert_from="", commit=True)
    assert r.ok and r.after == {**r.after, "adjustment": "divided by 10", "unit": "°C"}
    assert _last(db, zat)[1] == 72.0


@pytest.mark.parametrize(
    ("value", "frm", "to", "want"),
    [
        (1500, "W", "kW", 1.5),
        (1000, "cfm", "L/s", 471.9474432),
        (1, "psi", "kPa", 6.89475729317),
        (100, "kBTU", "kWh", 29.3071070172),
        (1800, "rpm", "Hz", 30.0),
        (50, "%", "‰", 500.0),
        (18, "Δ°F", "Δ°C", 10.0),
        (-40, "°C", "°F", -40.0),
    ],
)
def test_conversions_use_the_published_factors(bound, value, frm, to, want):  # noqa: F811
    db, zat = bound["db"], bound["zat"]
    _samples(db, _topic(db, zat), [value])
    r = ops.adjust_point(db, zat, convert_from=frm, convert_to=to, commit=True)
    assert r.ok, r.problems
    assert _last(db, zat)[1] == pytest.approx(want, rel=1e-11)
    with db.cursor() as cur:
        a, b = adjust.linear(cur, *adjust.read(cur, zat))
    db.rollback()
    assert a * value + b == pytest.approx(want, rel=1e-9, abs=1e-9)


def test_what_cannot_be_adjusted_is_refused_in_words(bound):  # noqa: F811
    db, zat = bound["db"], bound["zat"]

    def no(**kw):
        r = ops.adjust_point(db, zat, commit=True, **kw)
        assert not r.ok and not r.committed
        return r.problems[0]

    assert no(divide=0) == "divide cannot be 0"
    assert no(multiply=0) == "multiply cannot be 0"
    assert no(add=float("nan")) == "add must be a number"
    assert no(divide=1) == "nothing to change"
    assert no(convert_from="furlongs") == "'furlongs' is not in the units list"
    assert "do not measure the same thing" in no(convert_from="kW", convert_to="°C")
    # the same quantity in the list, not the same thing: volts are not amps
    assert "do not measure the same thing" in no(convert_from="V", convert_to="A")
    assert no(convert_from="°F", convert_to="°F") == "it is already in °F: nothing to convert"
    # 0.40.2: a relative humidity is a percentage under another name
    with db.cursor() as cur:
        assert adjust.convertible(cur, "%RH", "%") is None
        assert adjust.convertible(cur, "%", "%RH") is None
        assert adjust.linear(cur, adjust.Adjustment(convert_from="%RH"), "%") == (1.0, 0.0)
        # ... and air changes per hour is the unit Plenum keeps as /h
        for said in ("ACH", "ach", "air changes per hour", "AC/h"):
            cur.execute("select resolve_unit(%s)", (said,))
            assert cur.fetchone()[0] == "/h", said
    assert no(convert_from="pH", convert_to="pH") == "Plenum has no conversion for pH"
    assert "no point" in ops.adjust_point(db, "not a point", divide=10).problems[0]
    # only a number
    occ = ops.bind_points(
        db,
        bound["vav2"],
        [{"point": bound["cp"]["OCC"], "brick_class": "brick:Sensor"}],
        commit=True,
    )
    assert occ.ok, occ.problems
    r = ops.adjust_point(db, occ.points[0].id, divide=10)
    assert "only a number can be adjusted" in r.problems[0]


def test_an_adjustment_holds_the_point_until_it_is_published_again(bound):  # noqa: F811
    db, store, b = bound["db"], bound["store"], bound["building"]
    zat = _topic(db, bound["zat"])
    _samples(db, zat, [723, 724])
    _start(bound)
    assert _run(bound).rows == 2
    assert _sent(store, bound["zat"]) == [723.0, 724.0]
    r = ops.adjust_point(db, bound["zat"], divide=10, by="sam", commit=True)
    assert "held from the analytics store" in r.notes[0]
    _samples(db, zat, [725], start=T0 + dt.timedelta(minutes=10))
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 1, 1)
    assert _run(bound).rows == 0
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    assert _run(bound).rows == 1
    # what was sent before is as it was sent; from here the number is the finished one
    assert _sent(store, bound["zat"]) == [723.0, 724.0, 72.5]


def test_a_point_with_no_adjustment_reads_as_it_was_published(bound):  # noqa: F811
    """The setup hash of a point published before 0.21.0 does not move."""
    from plenum.ops.publish_points import setup_hash

    args = ("t", "b", "analog-input,1", "presentValue", "number", "°F", "bacnet", None)
    assert setup_hash(*args) == setup_hash(*args, adjustment=None)
    assert setup_hash(*args) != setup_hash(*args, adjustment=[None, 10.0, None, None])
    db, b = bound["db"], bound["building"]
    _start(bound)
    assert _state(db, b).status == "current"


# --- every point in one list (ops/point_list.py) ----------------------------------


def test_every_point_of_a_building_is_in_one_list(bound):  # noqa: F811
    db, b = bound["db"], bound["building"]
    r = ops.model_points(db, "Building A")
    assert r.ok and r.building.id == b and r.total == 2
    zat, zsp = r.points
    assert (zat.name, zat.owner, zat.owner_kind, zat.unit, zat.unit_origin) == (
        "Zone Air Temperature Sensor",
        "VAV-201",
        "equipment",
        "°F",
        "source",
    )
    assert (zat.device_name, zat.device_unit, zat.adjustment, zat.store) == (
        "ZN-T",
        "°F",
        None,
        "not published",
    )
    assert zsp.name == "Zone Air Temperature Setpoint"
    # flowing once started; held when what its number means has changed since
    _start(bound)
    assert {p.store for p in ops.model_points(db, b).points} == {"flowing"}
    assert ops.adjust_point(db, bound["zat"], divide=10, commit=True).ok
    r = ops.model_points(db)
    assert r.building is None and r.held == 1
    held = next(p for p in r.points if p.id == bound["zat"])
    assert (held.store, held.adjustment) == ("held", "divided by 10")
    # found by what the device calls it; a building that is not one is refused
    assert [p.device_name for p in ops.model_points(db, b, query="zn-t-sp").points] == ["ZN-T-SP"]
    assert ops.model_points(db, "Room 210").problems == ["Room 210 is not a building"]
    assert "matches" in ops.model_points(db, "Nowhere").problems[0]


def test_points_with_no_unit_are_found_and_given_one_together(bound):  # noqa: F811
    db, b, cp = bound["db"], bound["building"], bound["cp"]
    r = ops.bind_points(
        db,
        bound["vav2"],
        [{"point": cp["DMPR-POS"], "brick_class": "brick:Sensor"}],
        commit=True,
    )
    assert r.ok, r.problems
    dmpr = r.points[0].id
    with db.cursor() as cur:
        cur.execute(
            "update point set unit = null where id = any(%s::uuid[])", ([dmpr, bound["zsp"]],)
        )
    db.commit()
    r = ops.model_points(db, b, missing="unit")
    assert sorted(p.id for p in r.points) == sorted([dmpr, bound["zsp"]]) and r.no_unit == 2
    # checked for every point first: one refusal and none is changed
    bad = ops.set_points(db, [dmpr, bound["zsp"], "not a point"], unit="%", commit=True)
    assert not bad.ok and not bad.committed
    assert ops.model_points(db, b, missing="unit").total == 2
    dry = ops.set_points(db, [dmpr, bound["zsp"]], unit="%")
    assert dry.ok and not dry.committed and len(dry.changed) == 2
    assert ops.model_points(db, b, missing="unit").total == 2
    done = ops.set_points(db, [dmpr, bound["zsp"], bound["zat"]], unit="°F", by="sam", commit=True)
    # the temperature was °F from its device: now it is °F because a person said so
    assert done.committed and len(done.changed) == 3 and done.unchanged == 0
    assert ops.model_points(db, b, missing="unit").total == 0
    # one that already is what was asked is counted, not refused
    again = ops.set_points(db, [dmpr], unit="°F", commit=True)
    assert again.ok and again.unchanged == 1 and not again.changed
    assert ops.set_points(db, [dmpr]).problems == [
        "say what to set: a class, a unit, or that they have no unit"
    ]


def test_no_unit_lists_only_number_points_and_compact_is_short(bound):  # noqa: F811
    """0.45.0: missing='unit' listed every point with no unit, an on/off or a
    state too, which never has one; on a real building the list hardly
    narrowed and did not match the count beside it. compact=true gives each
    point its id, name, class and unit only, for MCP, REST and the CLI."""
    import json
    from types import SimpleNamespace

    from plenum import cli

    db, b = bound["db"], bound["building"]
    with db.cursor() as cur:
        cur.execute("update point set unit = null where id = %s", (bound["zsp"],))
        # the sensor turned into an on/off: no unit, and none missing
        cur.execute("update point set unit = null, kind = 'bool' where id = %s", (bound["zat"],))
    db.commit()
    r = ops.model_points(db, b, missing="unit")
    assert [p.id for p in r.points] == [bound["zsp"]] and r.total == r.no_unit == 1
    assert ops.model_points(db, b).total == 2  # both still listed without the filter

    full = ops.model_points(db, b).to_dict()["points"][0]
    small = ops.model_points(db, b, missing="unit", compact=True).to_dict()
    assert small["points"] == [
        {"id": bound["zsp"], "name": "Zone Air Temperature Setpoint", "class": ZSP, "unit": None}
    ]
    assert small["total"] == 1 and len(json.dumps(small["points"][0])) < len(json.dumps(full)) / 2

    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    c = signed_in(build_app(TEST_URL))
    got = c.get("/api/points", params={"building": b, "missing": "unit", "compact": True}).json()
    assert got["points"] == small["points"]

    import anyio
    from mcp import Client

    from plenum.mcp_server import build_server

    async def go():
        async with Client(build_server(TEST_URL)) as a:
            res = await a.call_tool("points", {"building": b, "missing": "unit", "compact": True})
            return res.structured_content

    assert anyio.run(go)["points"] == small["points"]

    args = SimpleNamespace(
        database_url=TEST_URL,
        action="list",
        building=b,
        query=None,
        no_unit=True,
        limit=500,
        compact=True,
        json=True,
    )
    import contextlib
    import io

    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.cmd_points(args) == 0
    assert json.loads(out.getvalue())["points"] == small["points"]


def test_the_help_names_only_controls_the_page_has():
    """Every control the help names is on the page under that name."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    page = re.sub(
        r"\s+",
        " ",
        "".join(
            (root / "ui/src" / f).read_text()
            for f in (
                "pages/DataIntegration.tsx",
                "PointDetail.tsx",
                "PointHistory.tsx",
                "pages/VirtualPoints.tsx",
                "VirtualTemplates.tsx",
                "NamePoints.tsx",
                "pages/ConnectionsPane.tsx",
                "pages/DataSources.tsx",  # Sync sources (0.30.0)
                "SyncSources.tsx",
                "PastData.tsx",  # Bring in past data (0.41.0)
                "MqttSources.tsx",  # MQTT sources (0.31.0)
                "MqttBroker.tsx",  # Plenum's broker (0.32.0)
                "HaystackSources.tsx",  # Haystack sources (0.34.0)
                "SyncTree.tsx",  # a sync source's tree on Bind (0.30.1)
                "BuildingScope.tsx",
                "App.tsx",
                "NeedsAttention.tsx",  # on the Points tab (0.45.3)
            )
        ),
    )
    named = set(re.findall(r"\*\*([^*]+)\*\*", ops.help("integration").text))
    not_controls = {"Remembered names.", "Qualifier.", "to", "Add point"}  # "Add {n} points"
    # Needs attention (0.45.4): buttons with a count in them
    not_controls |= {
        "Match N ticked",
        "Change all N like this",
        "Match all N like this",
        "Set all N like this",
        "Leave all N like this",
    }
    for name in sorted(named - not_controls):
        assert name in page, f"the help names {name!r}, which the page does not have"
    assert {"Bind", "Points", "Devices", "Adjust value…", "Divide by", "Convert from"} <= named
    assert {"Set class", "Set unit", "No unit", "Store", "Remove", "Unbind"} <= named
    assert {"Needs attention", "Match", "Unmatch", "Matched", "Check again"} <= named
    assert {"Wrong type", "Setpoint not matched", "Change", "Leave it", "It has none"} <= named
    assert {"Pick another", "Match every suggested one", "Left as it is", "Ask again"} <= named
    assert {"Correct them…", "Correct samples", "Starting from", "Undo"} <= named
    assert {"New virtual point", "Draw it", "Make virtual point", "Review…"} <= named
    assert {"Belongs to", "What it is", "One value every", "Suggested totals"} <= named
    # Mechanical shows points and sends a person here to change them
    mech = ops.help("mechanical").text
    assert "Change it on Data integration" in mech and "**Devices**" not in mech
