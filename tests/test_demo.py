"""0.28.0: `plenum demo` (docs/demo.md). A made-up building for a new install:
a dry run until told, built through the ordinary operations, and never put
into a Plenum that already holds a model."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from plenum import cli, ops
from plenum.ops import demo as demo_ops

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TEST_URL  # noqa: E402

pytest.importorskip("brickschema")


def _counts(db):
    with db.cursor() as cur:
        cur.execute("select kind, count(*) from entity group by kind")
        got = dict(cur.fetchall())
        cur.execute("select count(*) from connection")
        got["device"] = cur.fetchone()[0]
    db.rollback()
    return got


def test_a_dry_run_says_what_it_would_build_and_builds_nothing(db):
    d = demo_ops.demo(db)
    assert d.ok and not d.committed and len(d.made) >= 5
    assert _counts(db) == {"device": 0}


def test_it_builds_a_whole_small_building(db):
    d = demo_ops.demo(db, commit=True)
    assert d.ok and d.committed, d.problems
    got = _counts(db)
    assert got["equipment"] == 6 and got["point"] == 30 and got["device"] == 5
    assert got["collection"] == 1
    # every point is bound to its equipment, and every box has its zone
    with db.cursor() as cur:
        cur.execute("select count(*) from connection_point")
        assert cur.fetchone()[0] == 30
    db.rollback()
    m = ops.mechanical(db)
    assert len([e for e in m.equipment if e.name.startswith("VAV-")]) == 4
    assert ops.wiki(db, demo_ops.BUILDING).text.startswith(f"# {demo_ops.BUILDING}")
    # only addresses set aside for documentation, and nothing that names a real place
    with db.cursor() as cur:
        cur.execute("select address from connection")
        assert all(a.startswith("bacnet://192.0.2.") for (a,) in cur.fetchall())
    db.rollback()


def test_it_is_refused_where_a_model_already_is(db, capsys):
    assert demo_ops.demo(db, commit=True).committed
    before = _counts(db)
    again = demo_ops.demo(db, commit=True)
    assert not again.ok and "already holds a model" in again.problems[0]
    assert _counts(db) == before
    assert cli.main(["--database-url", TEST_URL, "demo", "--commit"]) == 1
    assert "already holds a model" in capsys.readouterr().err


def test_one_real_space_is_enough_to_refuse_it(db):
    assert ops.create(db, "Campus", "rec:Site", commit=True).ok
    d = demo_ops.demo(db, commit=True)
    assert not d.ok and _counts(db).get("equipment") is None
