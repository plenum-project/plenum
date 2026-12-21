"""0.22.1: virtual point templates (ops/virtual_template.py;
docs/data-integration.md, Templates)."""

from plenum import ops
from tests.test_point_data import bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)

ZAT = "Zone Air Temperature Sensor"
ZSP = "Zone Air Temperature Setpoint"
CLS = "brick:Temperature_Sensor"
EQ = "brick:Equipment_Kind"


def _kind(w):
    """The fixture's boxes are plain Equipment; give them a kind of their own
    so a template has something narrower than everything to be for."""
    db = w["db"]
    with db.cursor() as cur:
        cur.execute(
            "insert into brick_class (iri, curie, local_name, label, kind, brick_version) "
            "select 'urn:test#Box', 'test:Box', 'Box', 'Box', 'Equipment', brick_version "
            "from brick_class where curie = 'brick:Equipment'"
        )
        cur.execute(
            "insert into brick_subclass (class_iri, parent_iri) "
            "select 'urn:test#Box', iri from brick_class where curie = 'brick:Equipment'"
        )
        cur.execute(
            "update entity set brick_class = 'urn:test#Box' where id = any(%s::uuid[])",
            ([w["vav"], w["vav2"]],),
        )
    db.commit()


def _template(w, formula=f"[{ZAT}] - [{ZSP}]", **kw):
    kw.setdefault("name", "Zone error")
    kw.setdefault("for_class", "test:Box")
    kw.setdefault("brick_class", CLS)
    kw.setdefault("point_name", "Zone Temperature Error")
    kw.setdefault("unit", "°F")
    return ops.set_virtual_template(w["db"], formula=formula, by="sam", commit=True, **kw)


def _states(r):
    return {p.equipment: p.state for p in r.places}


def test_a_template_is_made_and_says_where_it_could_go(bound):  # noqa: F811
    _kind(bound)
    db = bound["db"]
    dry = ops.set_virtual_template(
        db, name="Zone error", for_class="test:Box", brick_class=CLS, formula=f"[{ZAT}] - [{ZSP}]"
    )
    assert dry.ok and not dry.committed and ops.virtual_templates(db).templates == []
    r = _template(bound)
    assert r.ok and r.committed, r.problems
    # VAV-201 has both points; VAV-202 has none, and that is listed, not an error
    assert _states(r) == {"VAV-201": "will", "VAV-202": "cannot"}
    why = next(p.why for p in r.places if p.equipment == "VAV-202")
    assert f"it has no {ZAT}" in why and f"it has no {ZSP}" in why
    # making a template makes no point
    assert ops.virtual_points(db).points == []
    (t,) = ops.virtual_templates(db).templates
    assert (t.name, t.for_label, t.point_name, t.unit, t.step_s) == (
        "Zone error", "Box", "Zone Temperature Error", "°F", None,
    )  # fmt: skip
    assert (t.made, t.could, t.cannot) == (0, 1, 1)


def test_what_a_template_refuses(bound):  # noqa: F811
    _kind(bound)
    for kw, why in [
        ({"formula": "value + 1"}, "'value' is for a check"),
        ({"formula": "3 + 4"}, "reads no point"),
        ({"formula": f"[{bound['zat']}] + 1"}, "not by id"),
        ({"for_class": "brick:Equipment"}, "pick the kind"),
        ({"for_class": "brick:Nothing"}, "unknown brick class"),
        ({"brick_class": "test:Box"}, "not a Point"),
        ({"unit": "furlongs"}, "not in the units list"),
        ({"step_s": 100000}, "between 1 second and 1 day"),
    ]:
        r = _template(bound, **kw)
        assert not r.ok and why in r.problems[0], (kw, r.problems)
    assert _template(bound).ok
    again = _template(bound, name="zone ERROR")
    assert not again.ok and "already a template" in again.problems[0]
    assert "no template" in ops.apply_virtual_template(bound["db"], "nope").problems[0]


def test_applying_makes_ordinary_virtual_points_by_class(bound):  # noqa: F811
    _kind(bound)
    db = bound["db"]
    # the formula names a class above the points' own: one such point on the box is the one
    assert _template(bound, f"[Temperature Sensor] - [{ZSP}]").ok
    dry = ops.apply_virtual_template(db, "Zone error")
    assert dry.ok and not dry.committed and dry.counts == {"will": 1, "cannot": 1}
    assert ops.virtual_points(db).points == []
    r = ops.apply_virtual_template(db, "zone error", by="sam", commit=True)
    assert r.ok and r.committed and r.counts == {"will": 1, "cannot": 1}
    (p,) = ops.virtual_points(db).points
    assert (p.name, p.owner_id, p.unit, p.template) == (
        "Zone Temperature Error", bound["vav"], "°F", "Zone error",
    )  # fmt: skip
    # fixed to the box's own points, and written with their names
    assert [i.id for i in p.inputs] == [bound["zat"], bound["zsp"]]
    assert p.formula == f"[{ZAT}] - [{ZSP}]"
    # again: it has it, and nothing is made twice (its own point is not read as an input)
    again = ops.apply_virtual_template(db, "Zone error", commit=True)
    assert again.counts == {"has": 1, "cannot": 1} and len(ops.virtual_points(db).points) == 1
    (t,) = ops.virtual_templates(db).templates
    assert (t.made, t.could, t.cannot) == (1, 0, 1)


def test_a_box_that_gains_its_points_is_offered_not_filled_in(bound):  # noqa: F811
    _kind(bound)
    db = bound["db"]
    assert _template(bound).ok
    assert ops.apply_virtual_template(db, "Zone error", commit=True).ok
    for cls, name in [("brick:Zone_Air_Temperature_Sensor", ZAT), (ZSP, ZSP)]:
        made = ops.set_virtual_point(
            db, owner=bound["vav2"], brick_class=cls.replace(" ", "_"), name=name,
            formula=f"[VAV-201: {ZAT}] + 0", commit=True,
        )  # fmt: skip
        assert made.ok, made.problems
    assert len(ops.virtual_points(db).points) == 3  # nothing was made by itself
    (t,) = ops.virtual_templates(db).templates
    assert (t.made, t.could) == (1, 1)
    only = ops.apply_virtual_template(db, "Zone error", only=[], commit=True)
    assert _states(only) == {"VAV-201": "has", "VAV-202": "cannot"}
    r = ops.apply_virtual_template(db, "Zone error", building=bound["building"], commit=True)
    assert _states(r) == {"VAV-201": "has", "VAV-202": "will"}
    assert sum(p.template == "Zone error" for p in ops.virtual_points(db).points) == 2


def test_two_points_of_a_class_or_a_taken_name_cannot(bound):  # noqa: F811
    _kind(bound)
    db = bound["db"]
    assert _template(bound, "[Temperature Sensor] * 2").ok
    assert ops.set_virtual_point(
        db, owner=bound["vav"], brick_class="brick:Mixed_Air_Temperature_Sensor",
        formula=f"[{ZAT}] + 1", commit=True,
    ).ok  # fmt: skip
    r = ops.apply_virtual_template(db, "Zone error")
    why = next(p.why for p in r.places if p.equipment == "VAV-201")
    assert "2 of its points are a Temperature Sensor" in why and "name the one" in why
    # a point's own name is read before its class
    assert ops.set_virtual_template(db, "Zone error", formula=f"[{ZAT}] * 2", commit=True).ok
    assert _states(ops.apply_virtual_template(db, "Zone error"))["VAV-201"] == "will"
    assert ops.set_virtual_template(
        db, "Zone error", point_name="Mixed Air Temperature Sensor", commit=True
    ).ok
    r = ops.apply_virtual_template(db, "Zone error", commit=True)
    why = next(p.why for p in r.places if p.equipment == "VAV-201")
    assert "already has a point named" in why


def test_changing_a_template_changes_its_points(bound):  # noqa: F811
    _kind(bound)
    db = bound["db"]
    assert _template(bound).ok
    assert ops.apply_virtual_template(db, "Zone error", by="sam", commit=True).ok
    (p,) = ops.virtual_points(db).points
    # by hand it is refused, and says where to go
    by_hand = ops.set_virtual_point(db, p.id, formula=f"[{ZAT}] * 3", commit=True)
    assert not by_hand.ok and "made by the template Zone error" in by_hand.problems[0]
    assert "nothing to change" in ops.set_virtual_template(db, "Zone error").problems
    r = ops.set_virtual_template(
        db, "Zone error", formula=f"[{ZSP}] - [{ZAT}]", point_name="Zone Error", unit="",
        step_s=900, by="kim", commit=True,
    )  # fmt: skip
    assert r.ok and r.committed and r.counts == {"changed": 1}, (r.problems, r.places)
    (p,) = ops.virtual_points(db).points
    assert (p.name, p.unit, p.step_s, p.formula) == (
        "Zone Error", None, 900, f"[{ZSP}] - [{ZAT}]",
    )  # fmt: skip
    # only the template's own name: its points are the same
    r = ops.set_virtual_template(db, "Zone error", name="Zone err", commit=True)
    assert r.ok and r.counts == {"same": 1}
    # a formula the box cannot be read on leaves its point as it was, and says so
    r = ops.set_virtual_template(db, "Zone err", formula="[Pressure Sensor] + 1", commit=True)
    assert r.ok and r.counts == {"kept": 1} and "could not follow" in r.notes[0]
    assert "it has no Pressure Sensor" in r.places[0].why
    (p,) = ops.virtual_points(db).points
    assert p.formula == f"[{ZSP}] - [{ZAT}]" and p.template == "Zone err"


def test_detach_and_remove(bound):  # noqa: F811
    _kind(bound)
    db = bound["db"]
    assert _template(bound).ok
    assert ops.apply_virtual_template(db, "Zone error", commit=True).ok
    (p,) = ops.virtual_points(db).points
    assert not ops.detach_virtual_point(db, bound["zat"]).ok
    assert ops.detach_virtual_point(db, p.id, by="sam", commit=True).committed
    (p,) = ops.virtual_points(db).points
    assert p.template is None
    assert ops.set_virtual_point(db, p.id, name="My own error", commit=True).ok
    # the template may make its point there again
    assert ops.apply_virtual_template(db, "Zone error", commit=True).counts["will"] == 1
    # removing it leaves the point, as an ordinary one
    r = ops.remove_virtual_template(db, "Zone error", commit=True)
    assert r.ok and "ordinary" in r.notes[0]
    assert [x.template for x in ops.virtual_points(db).points] == [None, None]
    assert ops.virtual_templates(db).templates == []
    # or takes them with it, unless another formula reads one
    assert _template(bound, point_name="E2").ok
    assert ops.apply_virtual_template(db, "Zone error", commit=True).counts["will"] == 1
    assert ops.set_virtual_point(
        db, owner=bound["vav"], brick_class=CLS, name="Reader", formula="[E2] + 1", commit=True
    ).ok
    r = ops.remove_virtual_template(db, "Zone error", remove_points=True, commit=True)
    assert not r.ok and "is read by the virtual point Reader" in r.problems[0]
    assert ops.remove_virtual_point(db, "Reader", commit=True).ok
    r = ops.remove_virtual_template(db, "Zone error", remove_points=True, commit=True)
    assert r.ok and r.notes == ["1 point removed"]
    assert "E2" not in {x.name for x in ops.virtual_points(db).points}


def test_check_reads_a_formula_on_the_model_and_changes_nothing(bound):  # noqa: F811
    _kind(bound)
    c = ops.check_virtual_template(bound["db"], "test:Box", f"[{ZAT}] - [{ZSP}]")
    assert c["ok"] and (c["can"], c["cannot"]) == (1, 1) and c["for_label"] == "Box"
    assert not ops.check_virtual_template(bound["db"], "test:Box", "[A] >")["ok"]
    assert ops.virtual_templates(bound["db"]).templates == []


def test_templates_over_http_need_an_operator(bound):  # noqa: F811
    from plenum.web import build_app
    from tests.conftest import TEST_URL, signed_in

    _kind(bound)
    app = build_app(TEST_URL)
    viewer, op = signed_in(app, "viewer"), signed_in(app, "operator")
    body = {
        "name": "Zone error",
        "for_class": "test:Box",
        "brick_class": CLS,
        "formula": f"[{ZAT}] - [{ZSP}]",
        "commit": True,
    }
    assert viewer.post("/api/virtual-templates", json=body).status_code == 403
    r = op.post("/api/virtual-templates", json=body).json()
    assert r["committed"], r
    tid = r["template"]["id"]
    assert viewer.get("/api/virtual-templates").json()["templates"][0]["could"] == 1
    go = {"commit": True}
    assert viewer.post(f"/api/virtual-templates/{tid}/apply", json=go).status_code == 403
    r = op.post(f"/api/virtual-templates/{tid}/apply", json=go).json()
    assert r["counts"] == {"will": 1, "cannot": 1}
    pid = next(p["point_id"] for p in r["places"] if p["state"] == "will")
    assert op.post(f"/api/virtual-points/{pid}/detach", json=go).json()["committed"]
    assert op.post(f"/api/virtual-templates/{tid}/remove", json=go).json()["committed"]
    assert op.get("/api/virtual-templates").json()["templates"] == []


def test_what_a_formula_can_name_on_a_kind_of_equipment(bound):  # noqa: F811
    """0.25.1: the template form offers the points to name, found not typed."""
    _kind(bound)
    db = bound["db"]
    r = ops.virtual_template_points(db, "test:Box")
    assert r["ok"] and r["equipment"] == 2 and r["for_label"] == "Box"
    by = {(p["what"], p["text"]): p for p in r["points"]}
    # VAV-201 has one of each; VAV-202 has no points
    assert by[("class", ZAT)]["on"] == 1 and by[("class", ZAT)]["several"] == 0
    assert by[("class", ZSP)]["on"] == 1
    # a point a template made is not offered to another formula
    assert _template(bound).ok
    assert ops.apply_virtual_template(db, "Zone error", commit=True).counts["will"] == 1
    again = ops.virtual_template_points(db, "test:Box")
    assert "Zone Temperature Error" not in {p["text"] for p in again["points"]}
    assert not ops.virtual_template_points(db, "test:Nothing")["ok"]


def test_a_point_named_with_two_spaces_is_found(bound):  # noqa: F811
    """The parser folds the spaces inside [..] (0.46.0): a point whose name
    has two in a row is still the one a template names."""
    _kind(bound)
    db = bound["db"]
    with db.cursor() as cur:
        cur.execute(
            "update entity e set name = 'Room  Temp' from point p, brick_class c "
            "where p.id = e.id and p.equipment_id = %s and c.iri = e.brick_class "
            "and c.label = %s",
            (bound["vav"], ZAT),
        )
        assert cur.rowcount == 1
    db.commit()
    r = _template(bound, formula=f"[Room Temp] - [{ZSP}]")
    assert r.ok, r.problems
    assert _states(r)["VAV-201"] == "will"
