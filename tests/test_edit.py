"""Operator edits to the tree, and what a reload does with them."""

import csv
import json
from pathlib import Path

import pytest

from plenum import ops

EX = Path(__file__).parent.parent / "examples"
BUILDINGS = (EX / "archibus-buildings-sample.csv", EX / "mappings" / "archibus-buildings.toml")


def _one(conn, sql, *params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def _by_ext(conn, ext, cols="e.name"):
    """Columns of the entity a source external id points at."""
    with conn.cursor() as cur:
        cur.execute(
            f"select {cols} from entity e join location l on l.id = e.id "
            "join identifier i on i.entity_id = e.id where i.external_id = %s",
            (ext,),
        )
        return cur.fetchone()


def _tree_names(conn):
    t = ops.tree(conn, depth=1, attributes=False)
    return {r.name: sorted(c.name for c in r.children) for r in t.roots}


@pytest.fixture
def loaded(db):
    ops.load_locations(db, *BUILDINGS, commit=True)
    return db


# --- the operations --------------------------------------------------------


def test_rename_is_dry_run_by_default_and_keeps_the_identifier(loaded):
    dry = ops.rename(loaded, "NORTH", "North Campus")
    assert (
        not dry.committed
        and dry.before == {"name": "NORTH"}
        and dry.after["name"] == "North Campus"
    )
    assert _one(loaded, "select name from entity where name = 'North Campus'") is None

    r = ops.rename(loaded, "NORTH", "North Campus", by="sam", commit=True)
    assert r.committed and r.target.curie == "rec:Site"
    name, origin = _one(loaded, "select name, name_origin from entity where id = %s", r.target.id)
    assert (name, origin) == ("North Campus", "operator")
    # the source identifier is untouched; the source's own name is remembered
    ext, src_name = _one(
        loaded, "select external_id, source_name from identifier where entity_id = %s", r.target.id
    )
    assert (ext, src_name) == ("NORTH", "NORTH")
    node = ops.tree(loaded, root="NORTH", depth=0).roots[0]
    assert node.name == "North Campus" and node.name_origin == "operator"
    assert node.sources["archibus"].name == "NORTH"
    assert [e.action for e in node.edits] == ["rename"] and node.edits[0].edited_by == "sam"


def test_rename_refuses_empty_and_noop(loaded):
    assert ops.rename(loaded, "NORTH", "   ", commit=True).problems == ["name is empty"]
    assert "already named" in ops.rename(loaded, "NORTH", "NORTH", commit=True).problems[0]
    with pytest.raises(ValueError):
        ops.rename(loaded, "no-such-place", "X", commit=True)


def test_move_building_between_sites_and_refuse_cycles(loaded):
    before = _tree_names(loaded)
    assert "Example Clinic South" in before["SOUTH"]
    r = ops.move(loaded, "2001", "NORTH", commit=True)
    assert r.committed and r.before["parent"] == "SOUTH" and r.after["parent"] == "NORTH"
    after = _tree_names(loaded)
    assert "Example Clinic South" in after["NORTH"] and after["SOUTH"] == []
    assert _one(loaded, "select parent_origin from location where id = %s", r.target.id)[0] == (
        "operator"
    )
    # under itself, or under its own descendant: refused
    assert ops.move(loaded, "NORTH", "NORTH", commit=True).problems
    assert ops.move(loaded, "NORTH", "2001", commit=True).problems
    # to the root: a building becomes site-level
    root = ops.move(loaded, "2001", None, commit=True)
    assert root.committed and root.after["parent"] is None
    assert "Example Clinic South" in _tree_names(loaded)


def test_create_site_and_child_then_remove_deletes_operator_authored(loaded):
    site = ops.create(loaded, "Harbor Campus", commit=True)
    assert site.committed and site.target.curie == "rec:Site"
    origin = _one(loaded, "select origin, name_origin from entity where id = %s", site.target.id)
    assert origin == ("operator", "operator")
    level = ops.create(loaded, "Level 3", "rec:Level", parent="Harbor Campus", commit=True)
    assert level.after["parent"] == "Harbor Campus"
    bad = ops.create(loaded, "X", "rec:NoSuchClass", commit=True)
    assert bad.problems == ["unknown brick class: rec:NoSuchClass"]
    bad = ops.create(
        loaded, "X", "rec:Room", parent="Harbor Campus", space_type="nope", commit=True
    )
    assert bad.problems == ["unknown space type: nope"]
    # an operator-created site is deleted outright, subtree with it
    gone = ops.remove(loaded, "Harbor Campus", commit=True)
    assert gone.committed and gone.after == {"deleted": True} and gone.descendants == 1
    assert (
        _one(loaded, "select count(*) from entity where name in ('Harbor Campus','Level 3')")[0]
        == 0
    )


def test_remove_source_location_hides_subtree_and_restore_brings_it_back(loaded):
    r = ops.remove(loaded, "SOUTH", commit=True)
    assert r.committed and r.after == {"origin": "operator-removed"} and r.descendants == 1
    assert "SOUTH" not in _tree_names(loaded)
    s = ops.status(loaded)
    assert s.roots == 3
    assert [x.name for x in ops.removed(loaded).removed] == ["SOUTH"]
    # a removed location does not resolve for ordinary edits, only for restore
    with pytest.raises(ValueError):
        ops.rename(loaded, "SOUTH", "X", commit=True)
    back = ops.restore(loaded, "SOUTH", commit=True)
    assert back.committed and "SOUTH" in _tree_names(loaded)
    assert ops.restore(loaded, "SOUTH", commit=True).problems == ["not removed"]


def test_ambiguous_name_asks_for_the_id(loaded):
    ops.create(loaded, "Annex", "rec:Building", parent="NORTH", commit=True)
    ops.create(loaded, "Annex", "rec:Building", parent="SOUTH", commit=True)
    with pytest.raises(ValueError, match="matches 2 locations"):
        ops.rename(loaded, "Annex", "Annex B", commit=True)


# --- reload ----------------------------------------------------------------


def _export_with(tmp_path, changes):
    """The sample export with some cells changed: changes = {(building code, column): value}."""
    rows = list(csv.reader(BUILDINGS[0].open(encoding="utf-8-sig")))
    header = rows[2]
    for row in rows[3:]:
        for (code, col), value in changes.items():
            if row[1] == code:
                row[header.index(col)] = value
    out = tmp_path / "buildings.csv"
    with out.open("w", newline="", encoding="utf-8-sig") as f:
        csv.writer(f).writerows(rows)
    return out


def test_reload_keeps_operator_name_and_proposes_source_rename(loaded, tmp_path):
    ops.rename(loaded, "1001", "Main Hospital", commit=True)
    # same export again: nothing to say
    r = ops.load_locations(loaded, *BUILDINGS, commit=True)
    assert r.disagreements == [] and r.notes == []
    assert _by_ext(loaded, "1001")[0] == "Main Hospital"
    # the source renames the building: the operator's name stays, a proposal is raised
    changed = _export_with(tmp_path, {("1001", "Building Name"): "Example Medical Center"})
    r = ops.load_locations(loaded, changed, BUILDINGS[1], commit=True)
    assert len(r.disagreements) == 1 and r.notes
    d = r.disagreements[0]
    assert (d.field, d.operator_value, d.source_value) == (
        "name",
        "Main Hospital",
        "Example Medical Center",
    )
    assert _by_ext(loaded, "1001")[0] == "Main Hospital"
    groups = ops.proposals(loaded, "archibus").groups
    assert len(groups) == 1 and groups[0].kind == "source_name"
    assert groups[0].proposed == {"name": "Example Medical Center"}
    # loading the changed export again supersedes rather than duplicates
    r = ops.load_locations(loaded, changed, BUILDINGS[1], commit=True)
    assert len(ops.proposals(loaded, "archibus").groups) == 1
    # accept: the source's name wins and the field goes back to the source
    ops.decide(loaded, "accept", group_key=groups[0].group_key, by="sam")
    name, origin = _by_ext(loaded, "1001", "e.name, e.name_origin")
    assert (name, origin) == ("Example Medical Center", "source")


def test_reload_rejected_proposal_keeps_operator_name(loaded, tmp_path):
    ops.rename(loaded, "1001", "Main Hospital", commit=True)
    changed = _export_with(tmp_path, {("1001", "Building Name"): "Example Medical Center"})
    ops.load_locations(loaded, changed, BUILDINGS[1], commit=True)
    g = ops.proposals(loaded, "archibus").groups[0]
    ops.decide(loaded, "reject", group_key=g.group_key)
    assert _by_ext(loaded, "1001")[0] == "Main Hospital"
    # and a further reload of the same changed export is quiet: the source said that last time too
    r = ops.load_locations(loaded, changed, BUILDINGS[1], commit=True)
    assert r.disagreements == []
    assert ops.proposals(loaded, "archibus").total == 0


def test_reload_keeps_operator_placement_and_proposes_source_move(loaded, tmp_path):
    ops.move(loaded, "2001", "NORTH", commit=True)
    r = ops.load_locations(loaded, *BUILDINGS, commit=True)
    assert r.disagreements == []
    assert "Example Clinic South" in _tree_names(loaded)["NORTH"]
    # the source moves the building to a new site code
    changed = _export_with(tmp_path, {("2001", "Site Code"): "EAST"})
    r = ops.load_locations(loaded, changed, BUILDINGS[1], commit=True)
    assert [d.field for d in r.disagreements] == ["parent"]
    assert "Example Clinic South" in _tree_names(loaded)["NORTH"]
    g = ops.proposals(loaded, "archibus", kind="source_parent").groups[0]
    assert g.proposed == {"parent": "EAST"}
    ops.decide(loaded, "accept", group_key=g.group_key)
    names = _tree_names(loaded)
    assert "Example Clinic South" in names["EAST"] and "Example Clinic South" not in names["NORTH"]
    assert _by_ext(loaded, "2001", "l.parent_origin")[0] == "source"


def test_reload_leaves_removed_locations_alone(loaded):
    ops.remove(loaded, "2001", commit=True)
    r = ops.load_locations(loaded, *BUILDINGS, commit=True)
    assert r.skipped_removed == 1 and r.missing == []
    assert "Example Clinic South" not in _tree_names(loaded)["SOUTH"]
    # still removed, still not "missing from source"
    assert _one(loaded, "select count(*) from missing_from_source")[0] == 0
    assert _by_ext(loaded, "2001", "e.origin")[0] == "operator-removed"


def test_results_are_json(loaded):
    r = ops.rename(loaded, "NORTH", "North Campus")
    d = json.loads(json.dumps(r.to_dict()))
    assert d["action"] == "rename" and d["committed"] is False and d["target"]["name"] == "NORTH"


# --- link: hand-made locations meet the source ------------------------------

ROOMS = (EX / "archibus-rooms-sample.csv", EX / "mappings" / "archibus-rooms.toml")


def test_link_lets_a_load_land_under_a_hand_made_building(db):
    site = ops.create(db, "North Campus", commit=True)
    bld = ops.create(db, "Main Hospital", "rec:Hospital", parent="North Campus", commit=True)
    # unlinked, the rooms export would invent a second building beside the hand-made one
    r = ops.load_locations(db, *ROOMS)
    assert r.created == 18  # 17 floors and rooms, plus a building of its own
    dry = ops.link(db, "Main Hospital", "archibus", "1001")
    assert not dry.committed and dry.after == {"source": "archibus", "external_id": "1001"}
    link = ops.link(db, "Main Hospital", "archibus", "1001", by="sam", commit=True)
    assert link.committed
    node = ops.tree(db, root="Main Hospital", depth=0).roots[0]
    assert node.identifiers == {"archibus": "1001"} and node.origin == "operator"
    assert [e.action for e in node.edits] == ["create", "link"]
    # linked: the floors and rooms land under it
    r = ops.load_locations(db, *ROOMS, commit=True)
    assert r.created == 17 and r.updated == 1 and not r.unresolved_parents  # 17 = floors + rooms
    assert _by_ext(db, "1001")[0] == "Main Hospital"  # 1001 is the hand-made one, not a new row
    assert (
        ops.tree(db, root="Main Hospital", depth=0).roots[0].curie == "rec:Hospital"
    )  # class kept
    # the hand-given name stays; the source's differing name is a proposal, not an overwrite
    assert [d.field for d in r.disagreements] == ["name"]
    t = ops.tree(db, root="Main Hospital", depth=1).roots[0]
    assert t.child_count > 0 and all(c.curie == "rec:Level" for c in t.children)
    # and a buildings export now matches it instead of making a second one
    r = ops.load_locations(db, *BUILDINGS, commit=True)
    assert _one(db, "select count(*) from entity where name in ('Main Hospital')")[0] == 1
    n = ops.tree(db, root="Main Hospital", depth=0).roots[0]
    assert n.name == "Main Hospital" and n.sources["archibus"].name  # source's name recorded
    assert n.name_origin == "operator"
    assert site.target and bld.target


def test_link_refuses_taken_and_double(loaded):
    ops.create(db := loaded, "Annex", "rec:Building", parent="NORTH", commit=True)
    r = ops.link(db, "Annex", "archibus", "1001", commit=True)
    assert "already" in r.problems[0]  # 1001 belongs to the loaded building
    assert ops.link(db, "Annex", "archibus", "9999", commit=True).committed
    r = ops.link(db, "Annex", "archibus", "9998", commit=True)
    assert "unlink it first" in r.problems[0]
    assert ops.link(db, "Annex", "archibus", "9999", commit=True).problems == ["already linked"]
    u = ops.unlink(db, "Annex", "archibus", commit=True)
    assert u.committed and u.before["external_id"] == "9999"
    assert ops.unlink(db, "Annex", "archibus", commit=True).problems


def test_owner_setting(db):
    assert ops.owner(db) == {"owner_name": None}
    ops.set_setting(db, ops.settings.OWNER_NAME, "Example Health")
    assert ops.owner(db) == {"owner_name": "Example Health"}
    ops.set_setting(db, ops.settings.OWNER_NAME, None)
    assert ops.owner(db) == {"owner_name": None}


def test_a_draft_left_open_is_not_a_decision_about_the_model(loaded, tmp_path):
    """Home counts what a source disagrees with, not what a mapping draft
    still asks about a file; a draft that will not be built is discarded,
    which teaches nothing (0.18.9)."""

    def waiting():
        return [a for a in ops.home(loaded).attention if "waiting" in a.text]

    # a draft proposed and never built: 39 such sat on Home as "decisions waiting"
    draft = ops.propose_mapping(loaded, BUILDINGS[0], "left-open", "archibus")
    assert draft.groups
    scopes = ops.pending_scopes(loaded)
    (left,) = scopes.scopes
    assert (left.scope, left.disagreements) == ("left-open", 0) and left.draft == left.pending > 0
    assert waiting() == []

    # a source that renames what the operator renamed is one
    ops.rename(loaded, "1001", "Main Hospital", commit=True)
    changed = _export_with(tmp_path, {("1001", "Building Name"): "Example Medical Center"})
    ops.load_locations(loaded, changed, BUILDINGS[1], commit=True)
    (line,) = waiting()
    assert line.count == 1 and "1 source now says something else" in line.text
    scopes = ops.pending_scopes(loaded)
    assert scopes.disagreements == 1 and scopes.draft == left.pending
    assert {x.scope for x in scopes.scopes} == {"left-open", "archibus"}

    # discarding the draft: a dry run first, nothing learned, the disagreement kept
    with loaded.cursor() as cur:
        cur.execute("select count(*), coalesce(sum(rejections), 0) from alias")
        aliases = cur.fetchone()
    loaded.rollback()
    dry = ops.discard_draft(loaded, "left-open")
    assert dry.ok and not dry.committed and dry.discarded == left.pending
    assert ops.pending_scopes(loaded).draft == left.pending
    done = ops.discard_draft(loaded, "left-open", by="sam", commit=True)
    assert done.committed and done.discarded == left.pending and done.kept == 0
    with loaded.cursor() as cur:
        cur.execute("select count(*), coalesce(sum(rejections), 0) from alias")
        assert cur.fetchone() == aliases
        cur.execute(
            "select distinct status, decided_by, note from proposal where scope = 'left-open'"
        )
        assert cur.fetchall() == [("superseded", "sam", "draft discarded")]
    loaded.rollback()
    assert [x.scope for x in ops.pending_scopes(loaded).scopes] == ["archibus"]
    assert len(waiting()) == 1
    # a source's disagreement is never a draft's to discard
    kept = ops.discard_draft(loaded, "archibus", commit=True)
    assert not kept.ok and not kept.committed and kept.kept == 1
    assert not ops.discard_draft(loaded, "no-such-scope").ok
