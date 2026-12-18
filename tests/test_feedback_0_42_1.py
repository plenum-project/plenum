"""0.42.1: fixes from a second campus building its model over MCP.

A meter linked on Mechanical is refused (it would never show there); making
zones keeps the medium on the box links; "ft²" exports as a Brick unit; a
blank room name falls back to the room number; an import onto a system says
the diagram draws loops; the ASHRAE 170 advisory is asked only of healthcare
rooms; `mech loops` names each equipment's building when a loop spans
several."""

from plenum import cli, ops
from plenum.adapters.mapped_csv import MappedCsvAdapter
from plenum.export.brick import UNIT, UNIT_IRIS
from tests.conftest import TEST_URL
from tests.test_mechanical import BRICK_LOOPS
from tests.test_zones import _eq, _loc, m  # noqa: F401  (m is a fixture)

BRICK = (
    BRICK_LOOPS
    + """
brick:Chiller a owl:Class ; rdfs:label "Chiller" ; rdfs:subClassOf brick:Equipment .
brick:Meter a owl:Class ; rdfs:label "Meter" ; rdfs:subClassOf brick:Equipment .
brick:Chilled_Water_Meter a owl:Class ; rdfs:label "Chilled Water Meter" ;
    rdfs:subClassOf brick:Meter .
"""
)


def _ok(r):
    assert r.ok, r.problems
    return r.target.id


def _brick(db, tmp_path):
    ttl = tmp_path / "Brick.ttl"
    ttl.write_text(BRICK)
    ops.brick_load(db, ttl)


def test_a_meter_is_refused_on_mechanical(db, tmp_path):
    _brick(db, tmp_path)
    b = _ok(ops.create(db, "Building A", "rec:Building", commit=True))
    meter = _ok(
        ops.add_equipment(db, "BTU-1", "brick:Chilled_Water_Meter", located_in=b, commit=True)
    )
    chiller = _ok(ops.add_equipment(db, "CH-1", "brick:Chiller", located_in=b, commit=True))
    loop = _ok(ops.add_collection(db, "CHW loop", "brick:Chilled_Water_Loop", commit=True))

    for subject, pred, obj in ((chiller, "feeds", meter), (loop, "hasPart", meter)):
        r = ops.relate(db, subject, pred, obj, commit=True)
        assert not r.ok and not r.committed
        assert "BTU-1 is a meter" in r.problems[0] and "Utilities" in r.problems[0]
    assert ops.relate(db, loop, "hasPart", chiller, commit=True).committed  # equipment still links


def test_making_zones_keeps_the_medium(m):  # noqa: F811
    db = m["db"]
    for room in ("421", "421A"):
        assert ops.set_medium(db, m["VAV-421"], m[room], "air", commit=True).committed
        assert ops.set_medium(db, m[room], m["EAV-421"], "air", commit=True).committed
    r = ops.add_zones(db, [{"supply": "VAV-421", "exhaust": "EAV-421"}], commit=True)
    assert r.committed, r.problems
    with db.cursor() as cur:
        cur.execute(
            "select s.name, o.name, r.medium is not null from relationship r "
            "join entity s on s.id = r.subject_id join entity o on o.id = r.object_id "
            "where r.predicate = 'feeds' and 'Zone 421' in (s.name, o.name) order by 1"
        )
        assert cur.fetchall() == [("VAV-421", "Zone 421", True), ("Zone 421", "EAV-421", True)]
    db.rollback()

    # and taking the zone away gives the rooms their medium back
    assert ops.remove_zone(db, "Zone 421", commit=True).committed
    with db.cursor() as cur:
        cur.execute(
            "select count(*) from relationship r join entity s on s.id = r.subject_id "
            "where r.predicate = 'feeds' and s.name = 'VAV-421' and r.medium is not null"
        )
        assert cur.fetchone()[0] == 2
    db.rollback()


def test_square_feet_written_with_a_superscript_is_a_brick_unit():
    assert UNIT_IRIS["ft²"] == UNIT["FT2"] == UNIT_IRIS["ft2"]
    assert UNIT_IRIS["m²"] == UNIT["M2"]


def test_a_blank_room_name_falls_back_to_its_number(tmp_path):
    csv = tmp_path / "rooms.csv"
    csv.write_text("Building,Floor,Room Number,Room Name\nB1,1,1131C,\nB1,1,1132,Lecture Hall\n")
    mapping = tmp_path / "rooms.toml"
    mapping.write_text(
        '[source]\nsystem = "csv"\n\n'
        '[[level]]\nid = "{Building}"\nname = "{Building}"\nclass = "rec:Building"\n\n'
        '[[level]]\nid = "{Building}-{Floor}"\nname = "Level {Floor}"\nclass = "rec:Level"\n\n'
        '[[level]]\nid = "{Building}-{Floor}-{Room Number}"\nname = "{Room Name}"\n'
        'name_fallback = "{Room Number}"\nclass = "rec:Room"\n'
    )
    names = {r.external_id: r.name for r in MappedCsvAdapter(csv, mapping).records()}
    assert names["B1-1-1131C"] == "1131C"
    assert names["B1-1-1132"] == "Lecture Hall"


def test_the_ashrae_170_advisory_is_for_healthcare_rooms(db):
    campus = _loc(db, "Campus", "rec:Site")
    hall = _loc(db, "Academic Hall", "rec:Building", campus)
    clinic = _loc(db, "Clinic", "rec:Building", campus)
    for b, n in ((hall, "101"), (hall, "102"), (clinic, "201"), (clinic, "202")):
        _loc(db, n, "rec:Room", b)

    def check():
        r = ops.completeness(db)
        return next(c for c in r.checks if c.code == "room_without_space_type")

    assert check().count.population == 0  # nothing says either building is healthcare
    assert ops.set_attribute(
        db, "Clinic", "primary_function", "Medical Office", commit=True
    ).committed
    c = check()
    assert c.count.population == 2 and c.gap == 2
    assert {s.name for s in c.samples} == {"201", "202"}


def test_an_import_onto_a_system_says_the_diagram_draws_loops(m, tmp_path):  # noqa: F811
    db = m["db"]
    _brick(db, tmp_path)
    assert ops.add_collection(db, "Plant System", "brick:System", commit=True).ok
    r = ops.import_equipment(
        db, rows=[{"name": "CH-9", "type": "brick:Equipment", "located_in": "Building A",
                   "on": "Plant System"}],
    )  # fmt: skip
    assert any("Plant System (a system, not a loop)" in n for n in r.notes), r.notes


def test_mech_loops_names_the_building_when_a_loop_spans_several(db, capsys, tmp_path):
    _brick(db, tmp_path)
    a = _loc(db, "Plant A", "rec:Building")
    b = _loc(db, "Plant B", "rec:Building")
    loop = _ok(ops.add_collection(db, "Campus CHW", "brick:Chilled_Water_Loop", commit=True))
    for where in (a, b):
        ch = _eq(db, "CH1", located_in=where)
        assert ops.relate(db, loop, "hasPart", ch, commit=True).committed
    assert cli.main(["--database-url", TEST_URL, "mech", "loops"]) == 0
    out = capsys.readouterr().out
    # 0.45.0: the building in front of the name, its code when it has one
    assert "Plant A CH1, Plant B CH1" in out
