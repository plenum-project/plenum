from plenum.db import migrate


def test_migrate_is_idempotent(db):
    assert migrate(db) == []  # fixture already applied everything


def test_seeds_present(db):
    with db.cursor() as cur:
        cur.execute("select count(*) from brick_class where kind = 'Location' and not deprecated")
        assert cur.fetchone()[0] >= 25
        cur.execute("select count(*) from brick_class where deprecated")
        assert cur.fetchone()[0] >= 15  # the 0001 brick:Location seed
        cur.execute("select count(*) from space_type where standard = 'ASHRAE 170'")
        assert cur.fetchone()[0] >= 10
        cur.execute("select code from source_system order by code")
        assert [r[0] for r in cur.fetchall()] == [
            "csv",
            "historian",
            "manual",
            "meter-id",
            "operator",
            "s223",  # 0.39.0: a link read or worked out from an ASHRAE 223 file
            "utility-account",
        ]


def test_resolve_brick_class(db):
    with db.cursor() as cur:
        cur.execute("select resolve_brick_class('rec:Room')")
        assert cur.fetchone()[0] == "https://w3id.org/rec#Room"
        cur.execute("select resolve_brick_class('Room')")  # bare name -> current class
        assert cur.fetchone()[0] == "https://w3id.org/rec#Room"
        cur.execute("select resolve_brick_class('brick:Room')")  # deprecated, but explicit
        assert cur.fetchone()[0] == "https://brickschema.org/schema/Brick#Room"
        cur.execute("select resolve_brick_class('Floor')")  # deprecated only -> no match
        assert cur.fetchone()[0] is None
        cur.execute("select resolve_brick_class('NoSuchThing')")
        assert cur.fetchone()[0] is None


def test_attribute_current_prefers_confidence_then_recency(db):
    with db.cursor() as cur:
        cur.execute(
            "insert into entity (kind, brick_class, name) values "
            "('location', 'https://w3id.org/rec#Room', 'R1') returning id"
        )
        eid = cur.fetchone()[0]
        cur.execute("insert into location (id) values (%s)", (eid,))
        cur.execute(
            "insert into attribute (entity_id, key, value, source_system, confidence, observed_at)"
            " values (%s, 'height', '9', 'manual', 0.5, now() - interval '1 day'),"
            "        (%s, 'height', '10', 'csv', 0.9, now() - interval '2 day')",
            (eid, eid),
        )
        cur.execute("select value, source_system from attribute_current where key = 'height'")
        value, source = cur.fetchone()
        assert value == 10 and source == "csv"
