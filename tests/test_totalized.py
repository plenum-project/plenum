"""0.49.1: a point says whether it is a running total (ops/totalized.py): its
own mark, or the default by class and source. Published on `point`, and what
the data quality checks take for a counter."""

from pathlib import Path

import pytest

from plenum import cli, ops
from plenum.ops import publish as pub
from plenum.ops import quality, quality_rules, totalized
from plenum.ops.quality_rules import Rule
from plenum.publish import design
from tests.test_point_data import _start, _state, bound  # noqa: F401  (fixture)
from tests.test_points import world  # noqa: F401  (fixture)

KWH = "brick:Test_Electric_Energy_Sensor"


@pytest.fixture
def energy(bound):  # noqa: F811
    """The bound building, its zone temperature point now an energy point: a
    class under Energy Sensor."""
    db = bound["db"]
    with db.cursor() as cur:
        for curie, kind in (("brick:Energy_Sensor", "Point"), (KWH, "Point")):
            name = curie.split(":")[1]
            cur.execute(
                "insert into brick_class (iri, curie, local_name, label, kind, brick_version) "
                "values (%s, %s, %s, %s, %s, 'test') on conflict (iri) do nothing",
                (f"urn:test#{name}", curie, name, name.replace("_", " "), kind),
            )
        cur.execute(
            "insert into brick_subclass (class_iri, parent_iri) "
            "select c.iri, p.iri from brick_class c, brick_class p "
            "where c.curie = %s and p.curie = 'brick:Energy_Sensor'",
            (KWH,),
        )
    db.commit()
    r = ops.set_point(db, bound["zat"], brick_class=KWH, unit="kWh", by="sam", commit=True)
    assert r.committed, r.problems
    return bound


def _row(w, point):
    r = ops.model_points(w["db"], w["building"])
    return next((p.totalized, p.totalized_from) for p in r.points if p.id == point)


def _sync(db):
    with db.cursor() as cur:
        cur.execute("update connection set kind = 'sync' where label = 'VAV_201'")
    db.commit()


def _checked(w, point):
    with w["db"].cursor() as cur:
        (p,) = quality._points(cur, w["building"], only=point)
    w["db"].rollback()
    return p.counter


def test_the_default_is_by_kind_source_and_class():
    d = totalized.by_default
    assert d("number", "device", True)
    assert not d("number", "device", False)
    assert not d("bool", "device", True)
    # no device of ours sends it: unknown, not false; any other class is just not one
    assert [d("number", o, True) for o in ("sync", "historian", "generated")] == [None] * 3
    assert d("number", "sync", False) is False and d("bool", "sync", True) is False
    for mark in (True, False):  # somebody's word decides, whatever the rule says
        assert totalized.effective(mark, "number", "sync", False) is mark
        assert totalized.effective(mark, "number", "device", True) is mark
    assert not totalized.effective(True, "bool", "device", True)  # only a number can be one
    assert totalized.origin(True, None) == "generated"
    assert totalized.origin(False, "sync") == "sync"
    assert totalized.origin(False, "bacnet") == "device"


def test_a_device_read_energy_point_is_one_and_a_synced_one_is_undecided(energy):
    db, zat, zsp = energy["db"], energy["zat"], energy["zsp"]
    assert _row(energy, zat) == (True, "default")  # its class is under Energy Sensor
    assert _row(energy, zsp) == (False, "default")
    node = ops.tree(db, zat, depth=0).roots[0].point
    assert (node["totalized"], node["totalized_from"]) == (True, "default")
    _sync(db)
    assert _row(energy, zat) == (None, "default")
    assert _row(energy, zsp) == (False, "default")
    assert ops.tree(db, zat, depth=0).roots[0].point["totalized"] is None
    # said not to be one, it is false; taken back, it is undecided again
    r = ops.set_point(db, zat, totalized=False, commit=True)
    assert r.committed and r.before == {"totalized": None}
    assert _row(energy, zat) == (False, "point")
    r = ops.set_point(db, zat, totalized="default", commit=True)
    assert r.after == {"totalized": None, "totalized_from": "default"}


def test_a_virtual_energy_point_is_undecided_until_marked(energy):
    db = energy["db"]
    r = ops.set_virtual_point(
        db, formula="[Test Electric Energy Sensor] * 2", owner=energy["vav"], brick_class=KWH,
        name="Twice", unit="kWh", step_s=60, by="sam", commit=True,
    )  # fmt: skip
    assert r.ok, r.problems
    points = ops.model_points(db, energy["building"]).points
    (v,) = [p for p in points if p.name.endswith("Twice")]
    assert (v.totalized, v.totalized_from) == (None, "default")
    assert ops.set_point(db, v.id, totalized=True, commit=True).ok
    assert _row(energy, v.id) == (True, "point")


def test_a_mark_is_set_taken_back_and_kept_in_the_log(energy):
    db, zat = energy["db"], energy["zat"]
    dry = ops.set_point(db, zat, totalized=False)
    assert dry.ok and not dry.committed
    assert dry.before == {"totalized": True}
    assert dry.after == {"totalized": False, "totalized_from": "point"}
    assert _row(energy, zat) == (True, "default")
    assert ops.set_point(db, zat, totalized=False, by="sam", commit=True).committed
    assert _row(energy, zat) == (False, "point")
    # said again it is nothing to change; said as the default would, it is still the point's
    assert ops.set_point(db, zat, totalized=False).problems == ["nothing to change"]
    assert ops.set_point(db, zat, totalized=True, commit=True).ok
    assert _row(energy, zat) == (True, "point")
    back = ops.set_point(db, zat, totalized="default", commit=True)
    assert back.after == {"totalized": True, "totalized_from": "default"}
    assert _row(energy, zat) == (True, "default")
    with db.cursor() as cur:
        cur.execute("select totalized from point where id = %s", (zat,))
        assert cur.fetchone() == (None,)
        cur.execute(
            "select count(*) from operator_edit where action = 'set_totalized' and entity_id = %s",
            (zat,),
        )
        assert cur.fetchone() == (3,)
    db.rollback()


def test_what_cannot_be_marked_is_refused(energy):
    db, zat = energy["db"], energy["zat"]
    assert "true, false or 'default'" in ops.set_point(db, zat, totalized="maybe").problems[0]
    with db.cursor() as cur:
        cur.execute("update point set kind = 'bool' where id = %s", (energy["zsp"],))
    db.commit()
    r = ops.set_points(db, [zat, energy["zsp"]], totalized=False, commit=True)
    assert not r.ok and "not a number point" in r.problems[0]
    assert _row(energy, zat) == (True, "default")  # one refused: none changed


def test_several_at_once_and_from_the_shell(energy, capsys, monkeypatch):
    db, both = energy["db"], [energy["zat"], energy["zsp"]]
    r = ops.set_points(db, both, totalized=True, commit=True)
    assert r.committed and len(r.changed) == 2
    assert {_row(energy, p) for p in both} == {(True, "point")}

    class _Same:
        def __enter__(self):
            return db

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(cli, "connect", lambda *a, **kw: _Same())
    assert cli.main(["points", "set", *both, "--not-totalized", "--commit"]) == 0
    assert {_row(energy, p) for p in both} == {(False, "point")}
    assert cli.main(["points", "set", *both, "--totalized-default", "--commit"]) == 0
    assert _row(energy, both[0]) == (True, "default")
    assert cli.main(["points", "list", energy["building"]]) == 0
    assert "running total" in capsys.readouterr().out


def test_the_mark_is_published_and_holds_no_samples(energy):
    db, store, zat = energy["db"], energy["store"], energy["zat"]
    _start(energy)
    rows = {str(r["point_id"]): r for r in store.tables["point"]}
    assert rows[zat]["totalized"] is True and rows[energy["zsp"]]["totalized"] is False
    assert ops.set_point(db, zat, totalized=False, commit=True).ok
    # the building reads as changed, and its samples go on: nothing is held
    assert _state(db, energy["building"]).status == "changed"
    listed = ops.model_points(db, energy["building"])
    assert listed.held == 0 and {p.store for p in listed.points} == {"flowing"}
    assert pub.publish(db, "points", energy["building"], commit=True, store=store).ok
    rows = {str(r["point_id"]): r for r in store.tables["point"]}
    assert rows[zat]["totalized"] is False
    assert _state(db, energy["building"]).status == "current"


def test_an_undecided_point_is_published_as_null(energy):
    db, store, zat = energy["db"], energy["store"], energy["zat"]
    _sync(db)
    _start(energy)
    (row,) = [r for r in store.tables["point"] if str(r["point_id"]) == zat]
    assert row["totalized"] is None
    assert ops.set_point(db, zat, totalized=False, commit=True).ok
    assert _state(db, energy["building"]).status == "changed"  # null and false differ
    assert pub.publish(db, "points", energy["building"], commit=True, store=store).ok
    (row,) = [r for r in store.tables["point"] if str(r["point_id"]) == zat]
    assert row["totalized"] is False


def test_the_column_tells_a_reader_what_to_do():
    (c,) = [c for c in design.POINT.columns if c.name == "totalized"]
    assert c.type == "bool" and c.nullable
    assert "last value minus the first" in c.description and "undecided" in c.description


def test_the_counter_check_follows_the_mark(energy):
    db, zat, zsp = energy["db"], energy["zat"], energy["zsp"]
    _start(energy)
    assert _checked(energy, zat) and not _checked(energy, zsp)
    # at once: the mark is read from the point, not from what was published
    assert ops.set_point(db, zat, totalized=False, commit=True).ok
    assert ops.set_point(db, zsp, totalized=True, commit=True).ok
    assert not _checked(energy, zat) and _checked(energy, zsp)


def test_a_synced_energy_point_is_checked_once_it_is_marked(energy):
    db, zat = energy["db"], energy["zat"]
    _sync(db)
    _start(energy)
    assert not _checked(energy, zat)
    assert ops.set_point(db, zat, totalized=True, commit=True).ok
    assert _checked(energy, zat)


def test_a_rule_still_turns_the_check_off(energy):
    db, zat = energy["db"], energy["zat"]
    _start(energy)
    assert ops.set_point(db, zat, totalized=True, commit=True).ok
    assert quality_rules.set_quality_rule(db, "counter", KWH, off=True, commit=True).ok
    assert not _checked(energy, zat)
    assert _row(energy, zat) == (True, "point")  # the check is off; what the point is stays

    def settled(mark, off):
        rule = Rule("r", "counter", "kind", "", "", value_kind="number", off=off)
        p = quality._Point("x", totalized=mark)
        quality._apply_defaults(p, {}, [rule])
        return p.counter

    # on, for points nobody marked; it does not overrule one said not to be one
    assert settled(None, False) and settled(True, False) and not settled(False, False)
    assert not settled(None, True) and not settled(True, True)


def test_the_help_and_the_page_name_the_same_controls():
    root = Path(__file__).resolve().parents[1]
    page = (root / "ui/src/PointDetail.tsx").read_text()
    said = (root / "src/plenum/help/integration.md").read_text()
    assert "<h3>Totalized</h3>" in page and "Use the default" in page and "Not decided yet" in page
    assert "**Totalized**" in said and "**Use the default**" in said
    assert "Not decided yet" in said and "**Not a running total**" in said
    assert "**Totalized**" in (root / "src/plenum/help/quality.md").read_text()
