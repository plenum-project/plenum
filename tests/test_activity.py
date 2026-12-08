"""0.26.0: Activity (docs/activity.md). The database keeps who changed what,
whichever way the change was made; Plenum's own work is not kept; the setup
and sign-ins are an admin's to read; no table is left undecided."""

from __future__ import annotations

import datetime as dt
import sys
from pathlib import Path

from plenum import cli, ops
from plenum.db import acting, connect
from plenum.ops import activity as act
from plenum.web import build_app, required_role

sys.path.insert(0, str(Path(__file__).parent))
from conftest import TEST_URL, signed_in  # noqa: E402

EX = Path(__file__).resolve().parents[1] / "examples"


def _load(conn):
    r = ops.load_locations(conn, EX / "locations.csv", commit=True)
    assert r.to_dict()


def _rows(db):
    with db.cursor() as cur:
        cur.execute("select actor, via, tbl, kind, op, n, labels from activity order by id")
        rows = cur.fetchall()
    db.rollback()
    return rows


def test_plenums_own_work_is_not_kept(db):
    _load(db)  # a connection that says nothing about who it is for
    assert _rows(db) == []


def test_a_change_is_kept_under_who_made_it_and_how(db):
    with acting("dana", "web"):
        conn = connect(TEST_URL)
    _load(conn)
    conn.close()
    rows = _rows(db)
    assert {(r[0], r[1]) for r in rows} == {("dana", "web")}
    spaces = [r for r in rows if r[2] == "entity" and r[3] == "location" and r[4] == "I"]
    assert len(spaces) == 1 and spaces[0][5] == 9 and len(spaces[0][6]) == 5
    got = act.activity(db, admin=False)
    assert len(got.entries) == 1  # one load is one entry, however many statements it took
    entry = got.entries[0]
    assert (entry.who, entry.via) == ("dana", "the web app")
    line = next(ln for ln in entry.lines if ln.area == "Spaces")
    assert line.text.startswith("9 added: ") and line.text.endswith(" and 4 more")
    assert got.people == ["dana"] and got.kept_since is not None


def test_a_statement_that_changes_nothing_is_not_a_change(db):
    _load(db)
    with acting("dana", "web"):
        conn = connect(TEST_URL)
    with conn.cursor() as cur:
        cur.execute("update entity set name = name")
    conn.commit()
    assert _rows(db) == []
    with conn.cursor() as cur:
        cur.execute("update entity set name = name || '!' where kind = 'location'")
    conn.commit()
    conn.close()
    (row,) = _rows(db)
    assert row[2:6] == ("entity", "location", "U", 9)


def test_through_the_web_app_the_signed_in_user_is_who(db):
    _load(db)
    client = signed_in(build_app(TEST_URL), role="operator", username="olu")
    edit = {"action": "rename", "target": "Sterile Processing", "name": "Garage", "commit": True}
    assert client.post("/api/edit", json=edit).json()["committed"]
    got = client.get("/api/activity").json()
    assert [(e["who"], e["via"]) for e in got["entries"]] == [("olu", "the web app")]
    assert got["entries"][0]["lines"] == [{"area": "Spaces", "text": "1 changed: Garage"}]
    # narrowed by person, area and name
    assert client.get("/api/activity", params={"who": "nobody"}).json()["entries"] == []
    assert (
        len(client.get("/api/activity", params={"area": "Spaces", "q": "garag"}).json()["entries"])
        == 1
    )
    assert client.get("/api/activity", params={"area": "Users"}).status_code == 400
    assert required_role("GET", "/api/activity") == "viewer"


def test_the_setup_and_sign_ins_are_shown_to_an_admin_only(db):
    admin = signed_in(build_app(TEST_URL), role="admin", username="ada")
    word = "a-long-" + "word-1"
    r = admin.post("/api/users", json={"username": "vi", "password": word, "role": "viewer"})
    assert r.status_code == 200, r.text
    seen = admin.get("/api/activity").json()
    areas = {ln["area"] for e in seen["entries"] for ln in e["lines"]}
    assert areas == {"Users"} and {"Users", "Sign-in"} <= set(seen["areas"])
    signed = admin.get("/api/activity", params={"area": "Sign-in"}).json()["entries"]
    assert [e["lines"][0]["text"].split(",")[0] for e in signed] == ["signed in"]
    users = next(ln for e in seen["entries"] for ln in e["lines"] if ln["area"] == "Users")
    assert users["text"] == "1 added: vi"
    assert word not in admin.get("/api/activity").text
    from fastapi.testclient import TestClient

    viewer = TestClient(build_app(TEST_URL))
    assert (
        viewer.post("/api/auth/login", json={"username": "vi", "password": word}).status_code == 200
    )
    got = viewer.get("/api/activity").json()
    assert got["entries"] == [] and "Users" not in got["areas"] and "Sign-in" not in got["areas"]


def test_the_command_line_and_an_assistant_are_told_apart(db, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_cli_actor", lambda: "cli:sam")
    assert cli.main(["--database-url", TEST_URL, "load-locations", str(EX / "locations.csv")]) == 0
    with acting("dana", "assistant"):
        conn = connect(TEST_URL)
    ops.rename(conn, "Sterile Processing", "Garage", commit=True)
    conn.close()
    got = act.activity(db, admin=True)
    assert [(e.who, e.via) for e in got.entries] == [
        ("dana", "an AI assistant"),
        ("sam", "the command line"),
    ]
    capsys.readouterr()
    assert cli.main(["--database-url", TEST_URL, "activity", "--who", "sam"]) == 0
    out = capsys.readouterr().out
    assert "sam" in out and "the command line" in out and "dana" not in out


def test_pages_go_back_in_time_and_old_rows_are_dropped(db):
    with acting("dana", "web"):
        conn = connect(TEST_URL)
    _load(conn)
    for i in range(3):
        ops.rename(
            conn, "Sterile Processing" if i == 0 else f"Garage {i - 1}", f"Garage {i}", commit=True
        )
    conn.close()
    first = act.activity(db, limit=2)
    assert len(first.entries) == 2 and first.older
    second = act.activity(db, before=first.older, limit=2)
    assert len(second.entries) == 2 and second.older is None
    assert first.entries[-1].at > second.entries[0].at
    assert act.prune(db, now=dt.datetime.now(dt.UTC) + dt.timedelta(days=act.KEEP_DAYS + 1)) > 0
    assert act.activity(db).entries == []


def test_every_table_is_either_kept_or_named_as_not_kept(db):
    """A table added by a later migration must be put in one list or the
    other: `KEPT_TABLES` (and given its triggers in that migration) or
    `NOT_KEPT`, with the reason."""
    with db.cursor() as cur:
        cur.execute(
            "select table_name from information_schema.tables "
            "where table_schema = 'plenum' and table_type = 'BASE TABLE'"
        )
        tables = {r[0] for r in cur.fetchall()}
        cur.execute(
            "select c.relname, count(*) from pg_trigger t join pg_class c on c.oid = t.tgrelid "
            "join pg_namespace n on n.oid = c.relnamespace "
            "where n.nspname = 'plenum' and t.tgname like 'activity_%' group by 1"
        )
        triggered = dict(cur.fetchall())
    db.rollback()
    assert not (act.KEPT_TABLES & set(act.NOT_KEPT))
    undecided = tables - act.KEPT_TABLES - set(act.NOT_KEPT)
    assert not undecided, f"decide whether Activity keeps: {sorted(undecided)}"
    assert set(triggered) == set(act.KEPT_TABLES) and set(triggered.values()) == {3}
    for tbl in act.KEPT_TABLES - {"entity"}:
        assert act.area_of(tbl, "") or tbl == "collection", tbl


def test_a_label_is_a_name_and_never_a_secret(db):
    with db.cursor() as cur:
        cur.execute(
            "select activity_label(%s::jsonb)",
            ('{"username": "ada", "password_hash": "$argon2id$x", "secret_ct": "abc"}',),
        )
        assert cur.fetchone()[0] == "ada"
        cur.execute(
            "select activity_label(%s::jsonb)", ('{"password_hash": "$argon2id$x", "value": "v"}',)
        )
        assert cur.fetchone()[0] is None
    db.rollback()


def test_many_one_row_statements_in_one_change_are_counted_once_each(db):
    _load(db)
    with db.cursor() as cur:
        cur.execute("select id from entity where kind = 'location' order by name")
        ids = [r[0] for r in cur.fetchall()]
    db.rollback()
    with acting("dana", "cli"):
        conn = connect(TEST_URL)
    with conn.cursor() as cur:
        for i in ids:  # one row a statement, as a big load does it
            cur.execute("update entity set name = name || '?' where id = %s", (i,))
    conn.commit()
    conn.close()
    (row,) = _rows(db)
    assert row[2:6] == ("entity", "location", "U", len(ids)) and len(row[6]) == 5
    with acting("dana", "cli"):
        conn = connect(TEST_URL)
    with conn.cursor() as cur:
        for n in range(12):  # past five names only the count moves
            cur.execute(
                "insert into unit_alias (key, symbol, origin) "
                "select %s, symbol, 'operator' from unit limit 1",
                (f"zz-{n}",),
            )
    conn.commit()
    conn.close()
    row = _rows(db)[-1]
    assert row[2:6] == ("unit_alias", "", "I", 12) and len(row[6]) == 5


def test_help_names_only_what_the_page_has():
    import re

    root = Path(__file__).resolve().parents[1]
    page = "".join(
        (root / f).read_text()
        for f in ("ui/src/pages/Activity.tsx", "ui/src/App.tsx", "src/plenum/ops/activity.py")
    )
    page = re.sub(r"\s+", " ", page)
    doc = ops.help("activity")
    assert doc.title == "Activity"
    for name in set(re.findall(r"\*\*([^*]+)\*\*", doc.text)):
        assert name in page, f"help mentions {name!r}; the Activity page has no such thing"
    assert f"{act.KEEP_DAYS} days" in doc.text
