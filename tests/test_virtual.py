"""0.21.0: virtual points, the model (ops/virtual.py;
docs/data-integration.md, Virtual points)."""

from plenum import formula, ops
from plenum.ops import publish as pub
from plenum.ops import virtual
from tests.test_point_data import (  # noqa: F401  (fixtures)
    _run,
    _samples,
    _start,
    _state,
    _topic,
    bound,
)
from tests.test_points import world  # noqa: F401  (fixture)

ZAT = "Zone Air Temperature Sensor"
ZSP = "Zone Air Temperature Setpoint"
CLS = "brick:Zone_Air_Temperature_Sensor"
ERR = "Zone Air Temperature Sensor - Zone Air Temperature Setpoint"


def _make(w, formula_text=f"[{ZAT}] - [{ZSP}]", **kw):
    kw.setdefault("brick_class", CLS)
    kw.setdefault("name", "Zone Temperature Error")
    kw.setdefault("unit", "°F")
    return ops.set_virtual_point(
        w["db"], owner=w["vav"], formula=formula_text, by="sam", commit=True, **kw
    )


def _one(w, pid):
    (p,) = ops.virtual_points(w["db"], point=pid).points
    return p


def test_a_formula_for_a_virtual_point_names_points_only():
    f = virtual.parse("([A] + [B: C]) / 2")
    assert (f.type, f.refs) == ("number", ["A", "B: C"])
    for bad, why in [
        ("value + 1", "'value' is for a check"),
        ("[A] > 3", "a value is needed"),
        ("kwh * 2", "put a point's name in [square brackets]"),
    ]:
        try:
            virtual.parse(bad)
            raise AssertionError(bad)
        except formula.FormulaError as exc:
            assert why in str(exc)
    # a check's formula is as it was
    assert formula.parse("value > 3").type == "bool"
    many = " + ".join(f"[P{i}]" for i in range(12))
    assert len(virtual.parse(many).refs) == 12
    try:
        virtual.parse(many + " + [P12]")
        raise AssertionError
    except formula.FormulaError as exc:
        assert "at most 12" in str(exc)


def test_a_long_formula_is_its_points_not_its_characters():
    """0.45.1: a sum of 12 points of meters with long names is well over the
    500 characters a check's formula may have. The limit for a virtual point
    is its points; the characters have only a high bound."""
    owner = "Submeter for the east wing tenant floors, distribution panel"
    many = " + ".join(f"[{owner} {i}: Electric Power Sensor]" for i in range(12))
    assert len(many) > 1000
    f = virtual.parse(many)
    assert len(f.refs) == 12 and virtual.parse(f.text).text == f.text
    try:
        virtual.parse("[A]" + " + 1" * 2500)
        raise AssertionError
    except formula.FormulaError as exc:
        assert "at most 10,000 characters" in str(exc)
    # a check's formula keeps its 500, on what it is written back as too
    try:
        formula.parse("value > " + " + ".join(["1"] * 200))
        raise AssertionError
    except formula.FormulaError as exc:
        assert "at most 500 characters" in str(exc)
    try:
        formula.parse("value>1" + "+1" * 245)  # 497 typed, 991 written back
        raise AssertionError
    except formula.FormulaError as exc:
        assert "at most 500 characters" in str(exc)


def test_a_virtual_point_is_a_point_with_a_formula(bound):  # noqa: F811
    db, vav = bound["db"], bound["vav"]
    dry = ops.set_virtual_point(
        db, owner=vav, brick_class=CLS, name="Error", formula=f"[{ZAT}] - [{ZSP}]"
    )
    assert dry.ok and not dry.committed and ops.virtual_points(db).points == []
    r = _make(bound)
    assert r.ok and r.committed, r.problems
    assert r.after["formula"] == f"{ZAT} - {ZSP}".replace(ZAT, f"[{ZAT}]").replace(ZSP, f"[{ZSP}]")
    p = _one(bound, r.target.id)
    assert (p.name, p.unit, p.owner_id, p.step_s) == ("Zone Temperature Error", "°F", vav, 300)
    assert [i.id for i in p.inputs] == [bound["zat"], bound["zsp"]]
    assert (p.state, p.building_id) == ("not published", bound["building"])
    # it is a point of its owner like any other, with nothing behind it on a device
    node = ops.tree(db, r.target.id).roots[0]
    assert node.kind == "point" and node.name == "Zone Temperature Error"
    rows = ops.model_points(db, bound["building"]).points
    assert {x.name for x in rows} >= {"Zone Temperature Error", ZAT, ZSP}
    assert node.point["formula"] == f"[{ZAT}] - [{ZSP}]"
    # its number is its formula: there is nothing from a device to adjust
    assert "is a virtual point" in ops.adjust_point(db, r.target.id, divide=10).problems[0]
    # every formula it has had is kept
    assert ops.set_virtual_point(
        db, r.target.id, formula=f"[{ZAT}] - [{ZSP}] + 1", step_s=900, commit=True
    ).ok
    with db.cursor() as cur:
        cur.execute(
            "select formula, step_s, to_at is null from virtual_point_formula "
            "where point_id = %s order by id",
            (r.target.id,),
        )
        kept = cur.fetchall()
    db.rollback()
    assert [(k[1], k[2]) for k in kept] == [(300, False), (900, True)]
    assert kept[1][0].endswith("+ 1")


def test_what_a_formula_cannot_be_is_said_in_words(bound):  # noqa: F811
    db, vav = bound["db"], bound["vav"]

    def no(text, **kw):
        kw.setdefault("name", "A New Point")
        r = ops.set_virtual_point(db, owner=vav, brick_class=CLS, formula=text, commit=True, **kw)
        assert not r.ok and not r.committed
        return r.problems[0]

    assert "there is no point [Supply Fan Speed]" in no("[Supply Fan Speed] * 2")
    assert "reads no point" in no("1 + 1")
    assert "a value is needed" in no(f"[{ZAT}] > 70")
    assert "not in the units list" in no(f"[{ZAT}]", unit="furlongs")
    assert "step is between" in no(f"[{ZAT}]", step_s=0)
    assert "already has a point named" in no(f"[{ZAT}]", name=ZAT)
    r = ops.set_virtual_point(db, owner=vav, formula=f"[{ZAT}]", commit=True)
    assert "already has a point named" in no(f"[{ZAT}]", name=None)
    assert "needs what it belongs to, what it is and its formula" in r.problems[0]
    # a point read from a device is not changed here
    r = ops.set_virtual_point(db, bound["zat"], formula=f"[{ZSP}]", commit=True)
    assert "is not a virtual point" in r.problems[0]
    assert "is not a virtual point" in ops.remove_virtual_point(db, bound["zat"]).problems[0]


def test_a_formula_cannot_read_itself_and_its_inputs_cannot_go(bound):  # noqa: F811
    db = bound["db"]
    a = _make(bound).target.id
    b = _make(bound, "[Zone Temperature Error] * 2", name="Twice The Error").target.id
    assert _one(bound, b).inputs[0].virtual
    r = ops.set_virtual_point(db, a, formula="[Twice The Error] / 2", commit=True)
    assert r.problems == ["it would read itself, through Twice The Error"]
    r = ops.set_virtual_point(db, a, formula="[Zone Temperature Error] + 1", commit=True)
    assert r.problems == ["a virtual point cannot read itself"]
    # what a formula reads cannot be taken away under it
    r = ops.unbind(db, bound["zat"], commit=True)
    assert not r.ok and "is read by the virtual point Zone Temperature Error" in r.problems[0]
    r = ops.remove_virtual_point(db, a, commit=True)
    assert not r.ok and "is read by the virtual point Twice The Error" in r.problems[0]
    assert ops.remove_virtual_point(db, b, by="sam", commit=True).committed
    assert ops.remove_virtual_point(db, a, by="sam", commit=True).committed
    assert ops.virtual_points(db).points == []
    assert ops.unbind(db, bound["zat"], commit=True).ok


def test_what_is_saved_is_what_the_calculation_can_read(bound, monkeypatch):  # noqa: F811
    """0.45.1: a formula is kept written out with its points' full names,
    which can be longer than what was typed (a point typed by its id, an
    owner by its meter ID). That text was never checked again, so a live
    install kept formulas the calculation then refused. It is now checked
    as it is kept."""
    db, vav2 = bound["db"], bound["vav2"]
    typed = f"[{bound['zat']}] + [{bound['zsp']}]"
    kept = f"[VAV-201: {ZAT}] + [VAV-201: {ZSP}]"
    assert len(typed) < len(kept)
    monkeypatch.setattr(virtual, "MAX_LENGTH", len(typed))
    r = ops.set_virtual_point(db, owner=vav2, brick_class=CLS, formula=typed, commit=True)
    assert not r.committed
    assert r.problems == [
        f"written out with its points' full names, a formula is at most {len(typed)} characters"
    ]
    monkeypatch.setattr(virtual, "MAX_LENGTH", len(kept))
    r = ops.set_virtual_point(db, owner=vav2, brick_class=CLS, formula=typed, commit=True)
    assert r.committed and r.after["formula"] == kept
    assert len(virtual.parse(_one(bound, r.target.id).formula).refs) == 2


def test_the_ids_decide_what_is_read_and_the_names_follow(bound):  # noqa: F811
    db = bound["db"]
    pid = _make(bound).target.id
    assert ops.set_point(db, bound["zsp"], qualifier="Occupied", commit=True).ok
    p = _one(bound, pid)
    assert p.formula == f"[{ZAT}] - [{ZSP} Occupied]"
    assert [i.id for i in p.inputs] == [bound["zat"], bound["zsp"]]
    # a point of another owner is written with its owner
    r = ops.set_virtual_point(
        db,
        owner=bound["building"],
        brick_class=CLS,
        name="Room Temperature Copy",
        formula=f"[VAV-201: {ZAT}]",
        commit=True,
    )
    assert r.ok, r.problems
    assert _one(bound, r.target.id).formula == f"[VAV-201: {ZAT}]"
    # and by its id, for the agent
    c = ops.check_virtual_formula(db, bound["vav"], f"[{bound['zat']}] * 1")
    assert c["ok"] and c["formula"] == f"[{ZAT}] * 1"
    # different units added: said, not refused
    assert ops.set_point(db, bound["zsp"], unit="°C", commit=True).ok
    c = ops.check_virtual_formula(db, bound["vav"], f"[{ZAT}] - [{ZSP} Occupied]")
    assert c["ok"] and "different units" in c["notes"][0]


def test_a_virtual_point_is_published_and_held_when_its_formula_changes(bound):  # noqa: F811
    db, store, b = bound["db"], bound["store"], bound["building"]
    _samples(db, _topic(db, bound["zat"]), [72.0, 73.0])
    _start(bound)
    pid = _make(bound).target.id
    s = _state(db, b)
    assert (s.status, s.flowing, s.waiting) == ("changed", 2, 1)
    # the stream sends device points; a virtual point has nothing to send
    assert _run(bound).rows == 2
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    row = next(r for r in store.tables["point"] if str(r["point_id"]) == pid)
    assert (row["origin"], row["formula"], row["sample_interval_s"]) == (
        "generated",
        f"[{ZAT}] - [{ZSP}]",
        60,
    )
    assert all(r.get("formula") is None for r in store.tables["point"] if str(r["point_id"]) != pid)
    assert _one(bound, pid).state == "waiting"
    s = _state(db, b)
    assert (s.status, s.waiting) == ("current", 0)
    with db.cursor() as cur:
        cur.execute(
            "update virtual_point set restart = false, calculated_through = now() "
            "where point_id = %s",
            (pid,),
        )
    db.commit()
    # renaming it or an input changes nothing about what its numbers mean
    assert ops.set_virtual_point(db, pid, name="Zone Error", commit=True).ok
    assert _state(db, b).waiting == 0
    r = ops.set_virtual_point(db, pid, formula=f"[{ZSP}] - [{ZAT}]", commit=True)
    assert "held until the building's points are published again" in r.notes[0]
    assert _one(bound, pid).state == "held" and _state(db, b).waiting == 1
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    # published as something else: its whole history is worked out again
    with db.cursor() as cur:
        cur.execute(
            "select restart, calculated_through from virtual_point where point_id = %s", (pid,)
        )
        assert cur.fetchone() == (True, None)
    db.rollback()
    # the checks do not look at it
    from plenum.ops import quality

    with db.cursor() as cur:
        assert pid not in {p.id for p in quality._points(cur, b)}
    db.rollback()
