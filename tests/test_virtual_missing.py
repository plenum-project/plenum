"""0.45.2: what a virtual point does at a step where an input has no reading
(ops/virtual.py `missing`, ops/virtual_calc.py). 'carry' is what every point
did before: an input's latest reading counts while it is inside its limit.
'gap' is for a quantity used in an interval: a step has a value only when
every input has a reading of its own inside it."""

import pytest

from plenum import ops
from plenum.ops import publish as pub
from plenum.ops import publish_points, virtual, virtual_calc
from plenum.ops import virtual_template as vt
from tests.test_history import hist  # noqa: F401  (fixture)
from tests.test_point_data import _samples, _topic, bound  # noqa: F401  (fixture)
from tests.test_points import BRICK_POINTS, world  # noqa: F401  (fixture)
from tests.test_quality import (  # noqa: F401  (fixtures)
    _at,
    _go,
    _series,
    _wiggle,
    needs_store,
    real,
)
from tests.test_virtual_calc import ZAT, ZSP, _calc, _late, _make, _rows, _state

ENERGY = """
brick:Energy_Sensor a owl:Class ; rdfs:label "Energy Sensor" ; rdfs:subClassOf brick:Sensor .
brick:Active_Energy_Sensor a owl:Class ; rdfs:label "Active Energy Sensor" ;
    rdfs:subClassOf brick:Energy_Sensor .
brick:Usage_Sensor a owl:Class ; rdfs:label "Usage Sensor" ; rdfs:subClassOf brick:Sensor .
brick:Water_Usage_Sensor a owl:Class ; rdfs:label "Water Usage Sensor" ;
    rdfs:subClassOf brick:Usage_Sensor .
brick:Power_Sensor a owl:Class ; rdfs:label "Power Sensor" ; rdfs:subClassOf brick:Sensor .
"""


@pytest.fixture
def usage(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK_POINTS + ENERGY)
    ops.brick_load(db, ttl)
    return db


def _iri(db, curie):
    with db.cursor() as cur:
        cur.execute("select iri from brick_class where curie = %s", (curie,))
        return cur.fetchone()[0]


def test_usage_and_energy_classes_suggest_a_gap(usage):
    db = usage
    with db.cursor() as cur:
        said = {
            c: virtual.suggest_missing(cur, _iri(db, c))
            for c in (
                "brick:Active_Energy_Sensor",
                "brick:Energy_Sensor",
                "brick:Water_Usage_Sensor",
                "brick:Power_Sensor",
                "brick:Zone_Air_Temperature_Sensor",
            )
        }
        assert virtual.suggest_missing(cur, None) == "carry"
    db.rollback()
    assert said == {
        "brick:Active_Energy_Sensor": "gap",
        "brick:Energy_Sensor": "gap",
        "brick:Water_Usage_Sensor": "gap",
        "brick:Power_Sensor": "carry",  # a level, not a quantity used
        "brick:Zone_Air_Temperature_Sensor": "carry",
    }


def test_a_point_published_before_keeps_its_setup_hash():
    """An upgrade holds no point: 'carry' is left out of what is hashed."""
    before = {"formula": "[a] + [b]", "inputs": ["x", "y"], "step_s": 300}
    assert virtual.setup("[a] + [b]", ["x", "y"], 300) == before
    assert virtual.setup("[a] + [b]", ["x", "y"], 300, "carry") == before
    gap = virtual.setup("[a] + [b]", ["x", "y"], 300, "gap")
    assert publish_points.setup_hash(None, None, None, None, "number", None, "virtual", gap, None)
    assert gap != before


def test_the_setting_is_kept_listed_and_refused_when_wrong(bound):  # noqa: F811
    db = bound["db"]
    pid = _make(bound)
    assert _state(bound, pid).missing == "carry"  # its class is a level
    r = ops.set_virtual_point(db, pid, missing="sometimes", commit=True)
    assert not r.ok and "carry" in r.problems[0]
    # the setting alone: the formula is not sent again
    r = ops.set_virtual_point(db, pid, missing="gap", by="sam", commit=True)
    assert r.ok, r.problems
    assert r.before == {"missing": "carry"} and r.after == {"missing": "gap"}
    assert _state(bound, pid).missing == "gap"
    assert ops.set_virtual_point(db, pid, missing="gap", commit=True).problems == [
        "nothing to change"
    ]
    # the check reads the point's own setting when not told
    c = ops.check_virtual_formula(db, bound["vav"], f"[{ZAT}] - [{ZSP}]", 60, pid)
    assert c["ok"] and c["missing"] == "gap" and c["suggested_missing"] == "carry"


@needs_store
def test_a_gap_is_left_where_an_input_has_no_reading_of_its_own(real):  # noqa: F811
    db, zat = real["db"], real["zat"]
    values = _wiggle(1800)
    _series(db, zat, values, skip=range(600, 610))
    _series(db, real["zsp"], [72.0] * 1800)
    carry = _make(real)
    gap = _make(real, name="Zone Temperature Error Gap", missing="gap")
    _go(real)
    _calc(real)
    # carried: the last reading holds for three steps
    assert len(_rows(real, carry)) == 1793
    rows = _rows(real, gap)
    # left empty: no step from 600 to 609, and every value its own minute's
    assert [t for t, *_ in rows] == [_at(i) for i in range(1800) if not 600 <= i < 610]
    assert [v for _, v, _, _ in rows] == pytest.approx(
        [v - 72.0 for i, v in enumerate(values) if not 600 <= i < 610]
    )


@needs_store
def test_a_late_reading_fills_the_gap_it_left(real):  # noqa: F811
    db, zat, zsp = real["db"], real["zat"], real["zsp"]
    values = _wiggle(1800)
    # one input stops at minute 600; the other goes on
    _series(db, zat, values[:600])
    _series(db, zsp, [72.0] * 1800)
    gap = _make(real, name="Zone Temperature Error Gap", missing="gap")
    _go(real)
    _calc(real)
    assert [t for t, *_ in _rows(real, gap)] == [_at(i) for i in range(600)]  # nothing carried
    # the input's readings arrive late: the gap is worked out again and filled
    sent = _late(real, zat, values[600:], 600)
    assert sent.late == 1
    _calc(real)
    rows = _rows(real, gap)
    assert [t for t, *_ in rows] == [_at(i) for i in range(1800)]  # each once
    assert [v for _, v, _, _ in rows] == pytest.approx([v - 72.0 for v in values])


@needs_store
def test_changing_the_setting_holds_the_point_then_works_it_out_again(real):  # noqa: F811
    db, store, b, zat = real["db"], real["store"], real["building"], real["zat"]
    values = _wiggle(600)
    _series(db, zat, values, skip=range(300, 305))
    _series(db, real["zsp"], [72.0] * 600)
    pid = _make(real)
    _go(real, 600)
    _calc(real)
    assert len(_rows(real, pid)) == 598  # 300 to 302 carried
    assert ops.set_virtual_point(db, pid, missing="gap", commit=True).ok
    assert _state(real, pid).state == "held"
    assert pub.publish(db, "points", b, by="sam", commit=True, store=store).committed
    assert _state(real, pid).state == "waiting"
    _calc(real)
    assert [t for t, *_ in _rows(real, pid)] == [_at(i) for i in range(600) if not 300 <= i < 305]


@needs_store
def test_the_drawing_follows_the_setting(real):  # noqa: F811
    db, zat = real["db"], real["zat"]
    values = _wiggle(600)
    _series(db, zat, values, skip=range(300, 305))
    _series(db, real["zsp"], [72.0] * 600)
    _go(real, 600)
    text = f"[{ZAT}] - [{ZSP}]"
    end = _at(599)
    kw = {"start": _at(0), "end": end, "store": real["store"]}
    carried = virtual_calc.preview(db, real["vav"], text, 60, **kw)
    gapped = virtual_calc.preview(db, real["vav"], text, 60, missing="gap", **kw)
    assert carried["missing"] == "carry" and gapped["missing"] == "gap"
    assert carried["samples"] - gapped["samples"] == 3


def test_a_gap_warns_of_inputs_read_more_or_less_often_than_the_step(bound, monkeypatch):  # noqa: F811
    db = bound["db"]
    spacing = {bound["zat"]: 60, bound["zsp"]: 3600}
    monkeypatch.setattr(virtual, "_spacing", lambda _cur, _ids: spacing)
    with db.cursor() as cur:
        inputs = virtual._inputs(cur, [bound["zat"], bound["zsp"]])
        notes = virtual.gap_notes(cur, inputs, 300)
    db.rollback()
    assert notes == [
        f"{inputs[0].name} has a reading about every minute, more often than the step of "
        "5 minutes: only its last reading in each step counts, not their sum",
        f"{inputs[1].name} has a reading about every hour, less often than the step of "
        "5 minutes: the steps between its readings are left empty",
    ]


def test_many_points_switch_at_once_usage_only_and_a_dry_run_first(usage, tmp_path):
    db = usage
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    building = ops.create(db, "Building A", "rec:Building", site, commit=True).target.id
    meter = ops.add_equipment(db, "Meter A", located_in=building, commit=True).target.id
    with db.cursor() as cur:  # two plain points to read; no device is needed for this
        cur.execute("select iri from brick_class where curie = 'brick:Active_Energy_Sensor'")
        energy = cur.fetchone()[0]
        made = []
        for name in ("Energy A", "Energy B"):
            cur.execute(
                "insert into entity (kind, brick_class, name, origin) "
                "values ('point', %s, %s, 'operator') returning id::text",
                (energy, name),
            )
            made.append(cur.fetchone()[0])
            cur.execute(
                "insert into point (id, equipment_id, kind, unit, topic) "
                "values (%s, %s, 'number', 'kWh', %s)",
                (made[-1], meter, f"t/{name}"),
            )
    db.commit()

    def one(cls, name, missing=None):
        r = ops.set_virtual_point(
            db, owner=meter, brick_class=cls, name=name, formula="[Energy A] + [Energy B]",
            step_s=3600, missing=missing, commit=True,
        )  # fmt: skip
        assert r.ok, r.problems
        return r.target.id, r.after["missing"]

    # a new usage point takes 'gap' by its class; one written before 0.45.2 is 'carry'
    assert one("brick:Energy_Sensor", "Total New")[1] == "gap"
    old, said = one("brick:Energy_Sensor", "Total Old", missing="carry")
    level = one("brick:Power_Sensor", "Power Total")[0]
    dry = ops.set_virtual_missing(db, "gap")
    assert [p["name"] for p in dry.points] == ["Total Old"] and not dry.committed
    assert _missing(db, old) == "carry"
    done = ops.set_virtual_missing(db, "gap", building, by="sam", commit=True)
    assert done.committed and [p["id"] for p in done.points] == [old]
    assert (_missing(db, old), _missing(db, level)) == ("gap", "carry")
    # every class, when asked
    every = ops.set_virtual_missing(db, "gap", usage=False)
    assert [p["id"] for p in every.points] == [level]
    assert not ops.set_virtual_missing(db, "never").ok


def test_an_owner_named_with_two_spaces_is_not_skipped(usage):
    """Found on a real install (0.46.0): a usage total reading another
    meter's points, whose name has two spaces in a row, was skipped by
    `plenum virtual missing gap`. The formula parser folds the spaces inside
    [..], and then the name no longer matched. Switching `missing` keeps the
    inputs as they are, by id; and a [..] name matches whatever its spaces."""
    db = usage
    site = ops.create(db, "Campus", "rec:Site", commit=True).target.id
    building = ops.create(db, "Building A", "rec:Building", site, commit=True).target.id
    sub = ops.add_equipment(db, "Meter  A", located_in=building, commit=True).target.id
    total = ops.add_equipment(db, "Main Meter", located_in=building, commit=True).target.id
    with db.cursor() as cur:
        cur.execute("select iri from brick_class where curie = 'brick:Active_Energy_Sensor'")
        energy = cur.fetchone()[0]
        made = []
        for name in ("Energy  A", "Energy B"):
            cur.execute(
                "insert into entity (kind, brick_class, name, origin) "
                "values ('point', %s, %s, 'operator') returning id::text",
                (energy, name),
            )
            made.append(cur.fetchone()[0])
            cur.execute(
                "insert into point (id, equipment_id, kind, unit, topic) "
                "values (%s, %s, 'number', 'kWh', %s)",
                (made[-1], sub, f"t/{name}"),
            )
    db.commit()
    # written by id, as Add a point does
    r = ops.set_virtual_point(
        db, owner=total, brick_class="brick:Energy_Sensor", name="Usage Total",
        formula=f"[{made[0]}] + [{made[1]}]", step_s=3600, missing="carry", commit=True,
    )  # fmt: skip
    assert r.ok, r.problems
    pid = r.target.id
    # the names as kept, two spaces and all, resolve again
    again = ops.set_virtual_point(db, pid, formula=r.after["formula"], step_s=1800, commit=True)
    assert again.ok, again.problems
    # typed with one space, they are found too
    typed = ops.set_virtual_point(
        db, pid, formula="[Meter A: Energy A] + [Meter A: Energy B]", step_s=3600, commit=True
    )
    assert typed.ok, typed.problems

    m = ops.set_virtual_missing(db, "gap", building, commit=True)
    assert m.skipped == [] and [p["id"] for p in m.points] == [pid], m.skipped
    assert _missing(db, pid) == "gap"
    with db.cursor() as cur:
        cur.execute("select inputs::text[] from virtual_point where point_id = %s", (pid,))
        assert cur.fetchone()[0] == made
    db.rollback()
    # names changed since so that they no longer read back (both inputs now
    # write the same): switching it back keeps the inputs by id all the same
    with db.cursor() as cur:
        cur.execute("update entity set name = 'Energy A' where id = any(%s::uuid[])", (made,))
    db.commit()
    assert not ops.set_virtual_point(db, pid, step_s=900).ok  # a new draft cannot
    back = ops.set_virtual_point(db, pid, missing="carry", commit=True)
    assert back.ok and _missing(db, pid) == "carry", back.problems
    with db.cursor() as cur:
        cur.execute("select inputs::text[] from virtual_point where point_id = %s", (pid,))
        assert cur.fetchone()[0] == made
    db.rollback()


def _missing(db, pid):
    with db.cursor() as cur:
        cur.execute("select missing from virtual_point where point_id = %s", (pid,))
        got = cur.fetchone()[0]
    db.rollback()
    return got


def test_a_template_carries_the_setting_to_every_point_it_makes(bound):  # noqa: F811
    from tests.test_virtual_template import _kind, _template

    _kind(bound)
    db = bound["db"]
    r = _template(bound, missing="gap")
    assert r.ok and r.template.missing == "gap", r.problems
    made = ops.apply_virtual_template(db, "Zone error", by="sam", commit=True)
    assert made.ok and made.committed
    (p,) = ops.virtual_points(db).points
    assert p.missing == "gap" and p.template == "Zone error"
    # changed on the template, it changes on every point the template made
    changed = ops.set_virtual_template(db, "Zone error", missing="carry", commit=True)
    assert changed.ok and [x.state for x in changed.places if x.point_id] == ["changed"]
    assert ops.virtual_points(db).points[0].missing == "carry"
    # and a point a template made is left out of a change of many: set it on the template
    m = ops.set_virtual_missing(db, "gap", usage=False)
    assert m.points == [] and "template Zone error" in m.skipped[0]["why"]
    assert vt.templates(db).templates[0].missing == "carry"


@needs_store
def test_past_data_copied_in_is_worked_out_by_the_points_that_read_it(hist):  # noqa: F811
    """A copy from the landing table adds samples before the points' own: a
    virtual point reading them works that month out again (0.45.2)."""
    import datetime as dt

    from tests.test_history import ZAT as H_ZAT
    from tests.test_history import ZSP as H_ZSP
    from tests.test_history import _copy, _load

    pid = _make(hist, name="Zone Temperature Error Gap", missing="gap")
    assert pub.publish(
        hist["db"], "points", hist["building"], by="sam", commit=True, store=hist["store"]
    ).committed
    _calc(hist)
    own = [t for t, *_ in _rows(hist, pid)]
    assert len(own) == 10
    rows = [(H_ZAT, f"2026-11-30T00:0{m}:00Z", 74, "") for m in range(5)]
    rows += [(H_ZSP, f"2026-11-30T00:0{m}:00Z", 72, "") for m in range(4)]  # one short
    _load(hist, rows)
    assert _copy(hist).ok
    _calc(hist)
    got = _rows(hist, pid)
    past = [dt.datetime(2026, 11, 30, 0, m) for m in range(4)]
    assert [t for t, *_ in got] == past + own  # 00:04 has one input only: a gap
    assert [v for _, v, _, _ in got[:4]] == pytest.approx([2.0] * 4)
