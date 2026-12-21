"""0.46.0: what Plenum works out of Brick is worked out again with no file.

0.45.4 kept each class's quantity, and a server whose Brick.ttl was lost could
not run `plenum brick-load --file` again. Now `plenum brick-load` with no file
works it out again from the Brick already loaded (the copy kept in the
database, else the packaged copy if it is the same release, else Brick's own
release file of that version), and `plenum migrate` does it by itself when
the stamp kept at the last load is older than `DERIVED`.
"""

import pytest

from plenum import ops
from plenum.brick import load

brickschema = pytest.importorskip("brickschema")

MADE_UP = "https://brickschema.org/schema/Brick#Made_Up_Sensor"


@pytest.fixture(scope="module")
def release_bytes():
    """The packaged Brick as a release file, and one with a class the
    packaged copy lacks (as the published 1.5.0 has Plant classes the copy in
    brickschema 0.8.0 lacked)."""
    from rdflib import RDF, RDFS, Literal, URIRef
    from rdflib.namespace import OWL

    g = brickschema.Graph(load_brick=True)
    plain = g.serialize(format="turtle").encode("utf-8")
    g.add((URIRef(MADE_UP), RDF.type, OWL.Class))
    g.add((URIRef(MADE_UP), RDFS.subClassOf, URIRef("https://brickschema.org/schema/Brick#Point")))
    g.add((URIRef(MADE_UP), RDFS.label, Literal("Made Up Sensor")))
    more = g.serialize(format="turtle").encode("utf-8")
    return {"plain": plain, "more": more}


def _forget_derived(db):
    """As a database last loaded before 0.45.4 is: no quantities, no stamp."""
    with db.cursor() as cur:
        cur.execute("update brick_class set quantity = null where brick_version <> 'owner'")
        cur.execute("delete from setting where key = %s", (load.DERIVED_SETTING,))
    db.commit()


def _quantity(db, curie):
    with db.cursor() as cur:
        cur.execute("select quantity from brick_class where curie = %s", (curie,))
        row = cur.fetchone()
    db.rollback()
    return row[0] if row else None


def _kept(db):
    with db.cursor() as cur:
        cur.execute("select version, source, sha256 from brick_release")
        row = cur.fetchone()
    db.rollback()
    return row


def test_a_load_stamps_what_it_worked_out(db, tmp_path, release_bytes):
    assert not load.needs_refresh(db)  # nothing loaded: nothing to work out
    f = tmp_path / "Brick.ttl"
    f.write_bytes(release_bytes["plain"])
    r = ops.brick_load(db, str(f))
    assert not r.refreshed and r.source == "Brick.ttl"
    assert not load.needs_refresh(db)
    assert ops.get_setting(db, load.DERIVED_SETTING) == load.DERIVED


def test_no_file_works_it_out_again_from_the_kept_copy(db, tmp_path, release_bytes):
    f = tmp_path / "Brick.ttl"
    f.write_bytes(release_bytes["more"])
    ops.brick_load(db, str(f))
    f.unlink()  # the file used months ago is gone
    kept = _kept(db)
    _forget_derived(db)
    assert _quantity(db, "brick:Air_Temperature_Sensor") is None
    assert load.needs_refresh(db)

    r = ops.brick_load(db)  # no file
    assert r.refreshed and r.brick_version == "1.5.0"
    assert "kept when it was loaded" in r.source and "Brick.ttl" in r.source
    assert _quantity(db, "brick:Air_Temperature_Sensor") == "Temperature"
    assert _kept(db) == kept  # the kept copy is the one still in use
    assert not load.needs_refresh(db)


def test_migrate_does_it_once_by_itself(db, tmp_path, release_bytes):
    f = tmp_path / "Brick.ttl"
    f.write_bytes(release_bytes["plain"])
    ops.brick_load(db, str(f))
    _forget_derived(db)

    first = ops.migrate(db)
    assert first.brick_refreshed and "Brick 1.5.0" in first.brick_refreshed
    assert first.brick_problem is None
    assert _quantity(db, "brick:Air_Temperature_Sensor") == "Temperature"
    second = ops.migrate(db)
    assert second.brick_refreshed is None and second.brick_problem is None


def test_migrate_with_no_brick_loaded_does_nothing(db):
    r = ops.migrate(db)
    assert r.brick_refreshed is None and r.brick_problem is None
    assert load.loaded_version(db) is None


def test_a_kept_copy_that_changed_is_refused(db, tmp_path, release_bytes):
    f = tmp_path / "Brick.ttl"
    f.write_bytes(release_bytes["plain"])
    ops.brick_load(db, str(f))
    with db.cursor() as cur:
        cur.execute("update brick_release set sha256 = repeat('0', 64)")
    db.commit()
    with pytest.raises(load.RefreshError, match="does not match the sha256"):
        ops.brick_load(db)
    _forget_derived(db)
    r = ops.migrate(db)  # the migrations stand; the problem is said
    assert r.brick_refreshed is None and "sha256" in r.brick_problem


def test_the_packaged_copy_serves_when_it_was_the_one_loaded(db):
    ops.brick_load(db)  # nothing loaded yet: the packaged copy
    assert _kept(db) is None
    _forget_derived(db)
    r = ops.brick_load(db)
    assert r.refreshed and "packaged" in r.source
    assert _quantity(db, "brick:Air_Temperature_Sensor") == "Temperature"
    assert _kept(db) is None


def test_a_file_not_kept_is_fetched_from_brick_s_releases(db, tmp_path, release_bytes):
    """A file loaded before 0.11.7 was not kept, and here it has a class the
    packaged copy lacks: Brick's own release file of that version is used."""
    f = tmp_path / "Brick.ttl"
    f.write_bytes(release_bytes["more"])
    ops.brick_load(db, str(f))
    with db.cursor() as cur:
        cur.execute("delete from brick_release")
    db.commit()
    _forget_derived(db)
    asked = []

    def offline(version):
        asked.append(version)
        raise OSError("no route to host")

    with pytest.raises(load.RefreshError) as exc:
        load.refresh(db, fetch=offline)
    said = str(exc.value)
    assert asked == ["1.5.0"]
    assert "without 1 of the classes loaded" in said
    assert "releases/download/v1.5.0/Brick.ttl" in said and "--file Brick.ttl" in said
    assert _quantity(db, "brick:Air_Temperature_Sensor") is None  # nothing changed

    with pytest.raises(load.RefreshError, match="not the release that was loaded"):
        load.refresh(db, fetch=lambda v: release_bytes["plain"])  # lacks the class

    stats = load.refresh(db, fetch=lambda v: release_bytes["more"])
    assert "fetched and kept" in stats.source
    assert _quantity(db, "brick:Air_Temperature_Sensor") == "Temperature"
    version, source, sha = _kept(db)
    assert version == "1.5.0" and "github.com/BrickSchema/Brick" in source and len(sha) == 64


def test_packaged_replaces_the_loaded_release_only_when_asked(db, tmp_path, release_bytes):
    f = tmp_path / "Brick.ttl"
    f.write_bytes(release_bytes["more"])
    ops.brick_load(db, str(f))
    assert ops.brick_load(db).refreshed  # no file: worked out again
    assert _kept(db) is not None
    r = ops.brick_load(db, packaged=True)
    assert not r.refreshed and "packaged" in r.source
    assert _kept(db) is None
